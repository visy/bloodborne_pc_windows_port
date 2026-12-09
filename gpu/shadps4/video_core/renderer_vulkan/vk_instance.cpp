// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <cstdio>
#include <boost/container/static_vector.hpp>
#include <fmt/format.h>
#include <fmt/ranges.h>

#include "common/assert.h"
#include "common/debug.h"
#include "common/types.h"
#include "imgui/renderer/imgui_core.h"
#include "sdl_window.h"
#include "video_core/renderer_vulkan/liverpool_to_vk.h"
#include "boot_marks.h"
#include "bbport_settings.h"
#include "bbport_toggles.h"
#include "video_core/renderer_vulkan/vk_dlss.h"
#include "video_core/renderer_vulkan/vk_antilag.h"
#include "video_core/renderer_vulkan/vk_reflex.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_platform.h"

#include <vk_mem_alloc.h>

#include <atomic>

namespace Vulkan {

void NoteOverBudget(const char* what) {
    static std::atomic<bool> image_noted{false}, buffer_noted{false};
    auto& noted = what[0] == 'i' ? image_noted : buffer_noted;
    if (!noted.exchange(true)) {
        std::printf("GPU: video memory full: %s memory allocated past the driver's budget (the driver "
                    "may keep it in system memory: slower, but the game goes on). A lower output "
                    "resolution or upscaler preset needs less.\n",
                    what);
        std::fflush(stdout);
    }
}

namespace {

/// bbport BB_VRAM_LIMIT_MB=N (tests): the driver's VRAM budget taken as at most N MiB, at startup
/// and while the game runs, so the texture collector and VRAM copies behave as on a smaller card
/// (a 6 GB GTX 1660 Ti reports ~5600). Allocations themselves are not limited.
u64 VramLimit() {
    static const u64 limit = [] {
        const char* env = std::getenv("BB_VRAM_LIMIT_MB");
        const u64 mib = env && *env ? std::strtoull(env, nullptr, 10) : 0;
        if (mib != 0) {
            std::printf("GPU: VRAM budget limited to %llu MiB (BB_VRAM_LIMIT_MB)\n",
                        (unsigned long long)mib);
        }
        return mib << 20;
    }();
    return limit;
}

std::vector<vk::PhysicalDevice> EnumeratePhysicalDevices(vk::UniqueInstance& instance) {
    auto [devices_result, devices] = instance->enumeratePhysicalDevices();
    ASSERT_MSG(devices_result == vk::Result::eSuccess, "Failed to enumerate physical devices: {}",
               vk::to_string(devices_result));
    return std::move(devices);
}

std::vector<std::string> GetSupportedExtensions(vk::PhysicalDevice physical) {
    const auto [extensions_result, extensions] = physical.enumerateDeviceExtensionProperties();
    if (extensions_result != vk::Result::eSuccess) {
        LOG_ERROR(Render_Vulkan, "Could not query supported extensions: {}",
                  vk::to_string(extensions_result));
        return {};
    }
    std::vector<std::string> supported_extensions;
    supported_extensions.reserve(extensions.size());
    for (const auto& extension : extensions) {
        supported_extensions.emplace_back(extension.extensionName.data());
    }
    return supported_extensions;
}

vk::FormatProperties3 GetFormatProperties(vk::PhysicalDevice physical, vk::Format format) {
    vk::FormatProperties3 properties3{};
    vk::FormatProperties2 properties2 = {
        .pNext = &properties3,
    };
    physical.getFormatProperties2(format, &properties2);
    return properties3;
}

std::unordered_map<vk::Format, vk::FormatProperties3> GetFormatProperties(
    vk::PhysicalDevice physical) {
    std::unordered_map<vk::Format, vk::FormatProperties3> format_properties;
    for (const auto& format_info : LiverpoolToVK::SurfaceFormats()) {
        const auto format = format_info.vk_format;
        if (!format_properties.contains(format)) {
            format_properties.emplace(format, GetFormatProperties(physical, format));
        }
    }
    for (const auto& format_info : LiverpoolToVK::DepthFormats()) {
        const auto format = format_info.vk_format;
        if (!format_properties.contains(format)) {
            format_properties.emplace(format, GetFormatProperties(physical, format));
        }
    }
    // Other miscellaneous formats, e.g. for color buffers, swizzles, or compatibility
    static constexpr std::array misc_formats = {
        vk::Format::eA2R10G10B10UnormPack32,
        vk::Format::eB8G8R8A8Unorm,
        vk::Format::eB8G8R8A8Srgb,
        vk::Format::eD24UnormS8Uint,
    };
    for (const auto& format : misc_formats) {
        if (!format_properties.contains(format)) {
            format_properties.emplace(format, GetFormatProperties(physical, format));
        }
    }
    return format_properties;
}

std::string GetReadableVersion(u32 version) {
    return fmt::format("{}.{}.{}", VK_VERSION_MAJOR(version), VK_VERSION_MINOR(version),
                       VK_VERSION_PATCH(version));
}

} // Anonymous namespace

Instance::Instance(bool enable_validation, bool enable_crash_diagnostic)
    : instance{CreateInstance(Frontend::WindowSystemType::Headless, enable_validation,
                              enable_crash_diagnostic)},
      physical_devices{EnumeratePhysicalDevices(instance)} {}

Instance::Instance(Frontend::WindowSDL& window, s32 physical_device_index,
                   bool enable_validation /*= false*/, bool enable_crash_diagnostic /*= false*/)
    : Instance(window.GetWindowInfo(), physical_device_index, enable_validation, enable_crash_diagnostic) {}

Instance::Instance(s32 index, bool validation)
    : Instance(Frontend::WindowSystemInfo{}, index, validation, false) {}

Instance::Instance(const Frontend::WindowSystemInfo& window_info, s32 physical_device_index,
                   bool enable_validation, bool enable_crash_diagnostic)
    : instance{CreateInstance(window_info.type, enable_validation, enable_crash_diagnostic)},
      physical_devices{EnumeratePhysicalDevices(instance)} {
    bb_boot_mark("Vulkan instance ready");
    if (enable_validation) {
        debug_callback = CreateDebugCallback(*instance);
    }
    const std::size_t num_physical_devices = static_cast<u16>(physical_devices.size());
    ASSERT_MSG(num_physical_devices > 0, "No physical devices found");
    LOG_INFO(Render_Vulkan, "Found {} physical devices", num_physical_devices);

    if (physical_device_index < 0) {
        std::vector<
            std::tuple<size_t, vk::PhysicalDeviceProperties2, vk::PhysicalDeviceMemoryProperties>>
            properties2{};
        for (auto const& physical : physical_devices) {
            properties2.emplace_back(properties2.size(), physical.getProperties2(),
                                     physical.getMemoryProperties());
        }
        std::sort(properties2.begin(), properties2.end(), [](const auto& left, const auto& right) {
            const vk::PhysicalDeviceProperties& left_prop = std::get<1>(left).properties;
            const vk::PhysicalDeviceProperties& right_prop = std::get<1>(right).properties;
            const bool left_supports_api = left_prop.apiVersion >= TargetVulkanApiVersion;
            const bool right_supports_api = right_prop.apiVersion >= TargetVulkanApiVersion;
            if (left_supports_api != right_supports_api) {
                return left_supports_api;
            }

            const bool left_is_discrete =
                left_prop.deviceType == vk::PhysicalDeviceType::eDiscreteGpu;
            const bool right_is_discrete =
                right_prop.deviceType == vk::PhysicalDeviceType::eDiscreteGpu;
            if (left_is_discrete != right_is_discrete) {
                return left_is_discrete;
            }

            // Software renderers advertise system memory as device local, so they
            // would win the memory comparison below against real hardware.
            const bool left_is_cpu = left_prop.deviceType == vk::PhysicalDeviceType::eCpu;
            const bool right_is_cpu = right_prop.deviceType == vk::PhysicalDeviceType::eCpu;
            if (left_is_cpu != right_is_cpu) {
                return right_is_cpu;
            }

            constexpr auto get_mem = [](const vk::PhysicalDeviceMemoryProperties& mem) -> size_t {
                size_t max = 0;
                for (u32 i = 0; i < mem.memoryHeapCount; i++) {
                    const vk::MemoryHeap& heap = mem.memoryHeaps[i];
                    if (heap.flags & vk::MemoryHeapFlagBits::eDeviceLocal && heap.size > max) {
                        max = heap.size;
                    }
                }
                return max;
            };
            size_t left_mem_size = get_mem(std::get<2>(left));
            size_t right_mem_size = get_mem(std::get<2>(right));
            return left_mem_size > right_mem_size;
        });
        physical_device = physical_devices[std::get<0>(properties2[0])];
    } else {
        ASSERT_MSG(physical_device_index < num_physical_devices,
                   "Invalid physical device index {} provided when only {} devices exist",
                   physical_device_index, num_physical_devices);

        physical_device = physical_devices[physical_device_index];
    }

    available_extensions = GetSupportedExtensions(physical_device);
    format_properties = GetFormatProperties(physical_device);
    properties = physical_device.getProperties();
    memory_properties = physical_device.getMemoryProperties();
    CollectDeviceParameters();
    ASSERT_MSG(properties.apiVersion >= TargetVulkanApiVersion,
               "Vulkan {}.{} is required, but only {}.{} is supported by device!",
               VK_VERSION_MAJOR(TargetVulkanApiVersion), VK_VERSION_MINOR(TargetVulkanApiVersion),
               VK_VERSION_MAJOR(properties.apiVersion), VK_VERSION_MINOR(properties.apiVersion));

    bb_boot_mark("Vulkan device create");
    CreateDevice();
    bb_boot_mark("Vulkan device ready");
    CollectPhysicalMemoryInfo();
    CollectImageFormatInfo();
    CollectToolingInfo();
    bb_boot_mark("Vulkan formats checked");
}

Instance::~Instance() {
    if (reflex_supported) {
        Reflex::Shutdown();
    }
    AntiLag::Shutdown();
    ImGui::Core::Shutdown(GetDevice());
    vmaDestroyAllocator(allocator);
}

std::string Instance::GetDriverVersionName() {
    // Extracted from
    // https://github.com/SaschaWillems/vulkan.gpuinfo.org/blob/5dddea46ea1120b0df14eef8f15ff8e318e35462/functions.php#L308-L314
    const u32 version = properties.driverVersion;
    if (driver_id == vk::DriverId::eNvidiaProprietary) {
        const u32 major = (version >> 22) & 0x3ff;
        const u32 minor = (version >> 14) & 0x0ff;
        const u32 secondary = (version >> 6) & 0x0ff;
        const u32 tertiary = version & 0x003f;
        return fmt::format("{}.{}.{}.{}", major, minor, secondary, tertiary);
    }
    if (driver_id == vk::DriverId::eIntelProprietaryWindows) {
        const u32 major = version >> 14;
        const u32 minor = version & 0x3fff;
        return fmt::format("{}.{}", major, minor);
    }
    return GetReadableVersion(version);
}

bool Instance::CreateDevice() {
    const vk::StructureChain feature_chain = physical_device.getFeatures2<
        vk::PhysicalDeviceFeatures2, vk::PhysicalDeviceVulkan11Features,
        vk::PhysicalDeviceVulkan12Features, vk::PhysicalDeviceVulkan13Features,
        vk::PhysicalDeviceRobustness2FeaturesEXT,
        vk::PhysicalDeviceExtendedDynamicState3FeaturesEXT,
        vk::PhysicalDevicePrimitiveTopologyListRestartFeaturesEXT,
        vk::PhysicalDeviceShaderAtomicFloat2FeaturesEXT,
        vk::PhysicalDeviceWorkgroupMemoryExplicitLayoutFeaturesKHR,
        vk::PhysicalDeviceImage2DViewOf3DFeaturesEXT, vk::PhysicalDeviceShaderClockFeaturesKHR,
        vk::PhysicalDeviceComputeShaderDerivativesFeaturesKHR,
        vk::PhysicalDeviceShaderMixedFloatDotProductFeaturesVALVE,
        vk::PhysicalDeviceCooperativeMatrixFeaturesKHR, vk::PhysicalDeviceShaderFloat8FeaturesEXT,
        vk::PhysicalDeviceGraphicsPipelineLibraryFeaturesEXT,
        vk::PhysicalDeviceFaultFeaturesEXT,
        vk::PhysicalDeviceFragmentShadingRateFeaturesKHR>();
    features = feature_chain.get().features;

    const vk::StructureChain properties_chain = physical_device.getProperties2<
        vk::PhysicalDeviceProperties2, vk::PhysicalDeviceVulkan11Properties,
        vk::PhysicalDeviceVulkan12Properties, vk::PhysicalDeviceVulkan13Properties,
        vk::PhysicalDevicePushDescriptorPropertiesKHR>();
    vk11_props = properties_chain.get<vk::PhysicalDeviceVulkan11Properties>();
    vk12_props = properties_chain.get<vk::PhysicalDeviceVulkan12Properties>();
    vk13_props = properties_chain.get<vk::PhysicalDeviceVulkan13Properties>();
    push_descriptor_props = properties_chain.get<vk::PhysicalDevicePushDescriptorPropertiesKHR>();
    LOG_INFO(Render_Vulkan, "Physical device subgroup size {}", vk11_props.subgroupSize);

    if (available_extensions.empty()) {
        LOG_CRITICAL(Render_Vulkan, "No extensions supported by device.");
        return false;
    }

    boost::container::static_vector<const char*, 64> enabled_extensions;
    const auto add_extension = [&](std::string_view extension) -> bool {
        const auto result =
            std::find_if(available_extensions.begin(), available_extensions.end(),
                         [&](const std::string& name) { return name == extension; });

        if (result != available_extensions.end()) {
            LOG_INFO(Render_Vulkan, "Enabling extension: {}", extension);
            enabled_extensions.push_back(extension.data());
            return true;
        }

        LOG_WARNING(Render_Vulkan, "Extension {} unavailable.", extension);
        return false;
    };

    // Required
    ASSERT_MSG(add_extension(VK_KHR_SWAPCHAIN_EXTENSION_NAME),
               "Required Vulkan extension unavailable: {}", VK_KHR_SWAPCHAIN_EXTENSION_NAME);
    ASSERT_MSG(add_extension(VK_KHR_PUSH_DESCRIPTOR_EXTENSION_NAME),
               "Required Vulkan extension unavailable: {}", VK_KHR_PUSH_DESCRIPTOR_EXTENSION_NAME);
    ASSERT_MSG(add_extension(VK_EXT_VERTEX_ATTRIBUTE_DIVISOR_EXTENSION_NAME),
               "Required Vulkan extension unavailable: {}",
               VK_EXT_VERTEX_ATTRIBUTE_DIVISOR_EXTENSION_NAME);
    ASSERT_MSG(add_extension(VK_EXT_ROBUSTNESS_2_EXTENSION_NAME),
               "Required Vulkan extension unavailable: {}", VK_EXT_ROBUSTNESS_2_EXTENSION_NAME);

    const auto robustness2_features = feature_chain.get<vk::PhysicalDeviceRobustness2FeaturesEXT>();
    ASSERT_MSG(robustness2_features.robustBufferAccess2,
               "Required Vulkan feature unavailable: robustBufferAccess2");
    ASSERT_MSG(robustness2_features.robustImageAccess2,
               "Required Vulkan feature unavailable: robustImageAccess2");
    ASSERT_MSG(robustness2_features.nullDescriptor,
               "Required Vulkan feature unavailable: nullDescriptor");

    // Optional
    maintenance_5 = add_extension(VK_KHR_MAINTENANCE_5_EXTENSION_NAME);
    maintenance_6 = add_extension(VK_KHR_MAINTENANCE_6_EXTENSION_NAME);
    maintenance_8 = add_extension(VK_KHR_MAINTENANCE_8_EXTENSION_NAME);
    // bbport: GPU breadcrumbs (vk_breadcrumbs.h).
    buffer_marker = add_extension(VK_AMD_BUFFER_MARKER_EXTENSION_NAME);
    // bbport: at device lost, the faulting address and the vendor's fault codes (vk_breadcrumbs).
    if (feature_chain.get<vk::PhysicalDeviceFaultFeaturesEXT>().deviceFault) {
        device_fault = add_extension(VK_EXT_DEVICE_FAULT_EXTENSION_NAME);
    }
    attachment_feedback_loop = add_extension(VK_EXT_ATTACHMENT_FEEDBACK_LOOP_LAYOUT_EXTENSION_NAME);
    if (attachment_feedback_loop) {
        attachment_feedback_loop =
            add_extension(VK_EXT_ATTACHMENT_FEEDBACK_LOOP_DYNAMIC_STATE_EXTENSION_NAME);
        if (!attachment_feedback_loop) {
            // We want both extensions so remove the first if the second isn't available
            enabled_extensions.pop_back();
        }
    }
    // bbport: VK_EXT_graphics_pipeline_library (BB_GPL / gpl in bbport.ini, read at start):
    // pipelines linked from per-stage libraries. Fast linking is required, else monolithic.
    if (BbSettings::Get().startup_gpl) {
        const auto listed = [&](std::string_view name) {
            return std::ranges::any_of(available_extensions,
                                       [&](const std::string& e) { return e == name; });
        };
        const bool feature =
            feature_chain.get<vk::PhysicalDeviceGraphicsPipelineLibraryFeaturesEXT>()
                .graphicsPipelineLibrary;
        if (listed(VK_KHR_PIPELINE_LIBRARY_EXTENSION_NAME) &&
            listed(VK_EXT_GRAPHICS_PIPELINE_LIBRARY_EXTENSION_NAME) && feature) {
            const auto gpl_props =
                physical_device
                    .getProperties2<vk::PhysicalDeviceProperties2,
                                    vk::PhysicalDeviceGraphicsPipelineLibraryPropertiesEXT>()
                    .get<vk::PhysicalDeviceGraphicsPipelineLibraryPropertiesEXT>();
            gpl_fast_linking = gpl_props.graphicsPipelineLibraryFastLinking;
            if (gpl_fast_linking) {
                graphics_pipeline_library = add_extension(VK_KHR_PIPELINE_LIBRARY_EXTENSION_NAME) &&
                                            add_extension(VK_EXT_GRAPHICS_PIPELINE_LIBRARY_EXTENSION_NAME);
                std::printf("Pipelines: graphics pipeline libraries on (fast linking)\n");
            } else {
                std::printf("Pipelines: BB_GPL requested, but the driver has no fast linking of "
                            "graphics pipeline libraries: monolithic pipelines\n");
            }
        } else {
            std::printf("Pipelines: BB_GPL requested, but VK_EXT_graphics_pipeline_library is "
                        "unavailable: monolithic pipelines\n");
        }
    }
    depth_range_unrestricted = add_extension(VK_EXT_DEPTH_RANGE_UNRESTRICTED_EXTENSION_NAME);
    dynamic_state_3 = add_extension(VK_EXT_EXTENDED_DYNAMIC_STATE_3_EXTENSION_NAME);
    if (dynamic_state_3) {
        dynamic_state_3_features =
            feature_chain.get<vk::PhysicalDeviceExtendedDynamicState3FeaturesEXT>();
        LOG_INFO(Render_Vulkan, "- extendedDynamicState3ColorWriteMask: {}",
                 dynamic_state_3_features.extendedDynamicState3ColorWriteMask);
    }
    custom_border_color = add_extension(VK_EXT_CUSTOM_BORDER_COLOR_EXTENSION_NAME);
    depth_clip_control = add_extension(VK_EXT_DEPTH_CLIP_CONTROL_EXTENSION_NAME);
    depth_clip_enable = add_extension(VK_EXT_DEPTH_CLIP_ENABLE_EXTENSION_NAME);
    vertex_input_dynamic_state = add_extension(VK_EXT_VERTEX_INPUT_DYNAMIC_STATE_EXTENSION_NAME);
    list_restart = add_extension(VK_EXT_PRIMITIVE_TOPOLOGY_LIST_RESTART_EXTENSION_NAME);
    if (list_restart) {
        list_restart_features =
            feature_chain.get<vk::PhysicalDevicePrimitiveTopologyListRestartFeaturesEXT>();
        LOG_INFO(Render_Vulkan, "- primitiveTopologyListRestart: {}",
                 list_restart_features.primitiveTopologyListRestart);
        LOG_INFO(Render_Vulkan, "- primitiveTopologyPatchListRestart: {}",
                 list_restart_features.primitiveTopologyPatchListRestart);
    }
    amd_shader_explicit_vertex_parameter =
        add_extension(VK_AMD_SHADER_EXPLICIT_VERTEX_PARAMETER_EXTENSION_NAME);
    if (!amd_shader_explicit_vertex_parameter) {
        fragment_shader_barycentric =
            add_extension(VK_KHR_FRAGMENT_SHADER_BARYCENTRIC_EXTENSION_NAME);
    }
    provoking_vertex = add_extension(VK_EXT_PROVOKING_VERTEX_EXTENSION_NAME);
    shader_stencil_export = add_extension(VK_EXT_SHADER_STENCIL_EXPORT_EXTENSION_NAME);
    image_load_store_lod = add_extension(VK_AMD_SHADER_IMAGE_LOAD_STORE_LOD_EXTENSION_NAME);
    amd_gcn_shader = add_extension(VK_AMD_GCN_SHADER_EXTENSION_NAME);
    amd_shader_trinary_minmax = add_extension(VK_AMD_SHADER_TRINARY_MINMAX_EXTENSION_NAME);
    nv_framebuffer_mixed_samples = add_extension(VK_NV_FRAMEBUFFER_MIXED_SAMPLES_EXTENSION_NAME);
    amd_mixed_attachment_samples = add_extension(VK_AMD_MIXED_ATTACHMENT_SAMPLES_EXTENSION_NAME);
    shader_atomic_float = add_extension(VK_EXT_SHADER_ATOMIC_FLOAT_EXTENSION_NAME);
    shader_atomic_float2 = add_extension(VK_EXT_SHADER_ATOMIC_FLOAT_2_EXTENSION_NAME);
    if (shader_atomic_float2) {
        shader_atomic_float2_features =
            feature_chain.get<vk::PhysicalDeviceShaderAtomicFloat2FeaturesEXT>();
        LOG_INFO(Render_Vulkan, "- shaderBufferFloat32AtomicMinMax: {}",
                 shader_atomic_float2_features.shaderBufferFloat32AtomicMinMax);
        LOG_INFO(Render_Vulkan, "- shaderImageFloat32AtomicMinMax: {}",
                 shader_atomic_float2_features.shaderImageFloat32AtomicMinMax);
    }
    workgroup_memory_explicit_layout =
        add_extension(VK_KHR_WORKGROUP_MEMORY_EXPLICIT_LAYOUT_EXTENSION_NAME);
    if (workgroup_memory_explicit_layout) {
        workgroup_memory_explicit_layout_features =
            feature_chain.get<vk::PhysicalDeviceWorkgroupMemoryExplicitLayoutFeaturesKHR>();
        LOG_INFO(Render_Vulkan, "- workgroupMemoryExplicitLayout: {}",
                 workgroup_memory_explicit_layout_features.workgroupMemoryExplicitLayout);
        LOG_INFO(Render_Vulkan, "- workgroupMemoryExplicitLayoutScalarBlockLayout: {}",
                 workgroup_memory_explicit_layout_features
                     .workgroupMemoryExplicitLayoutScalarBlockLayout);
        LOG_INFO(
            Render_Vulkan, "- workgroupMemoryExplicitLayout16BitAccess: {}",
            workgroup_memory_explicit_layout_features.workgroupMemoryExplicitLayout16BitAccess);
    }
    image_2d_view_of_3d = add_extension(VK_EXT_IMAGE_2D_VIEW_OF_3D_EXTENSION_NAME);
    if (image_2d_view_of_3d) {
        image_2d_view_of_3d_features =
            feature_chain.get<vk::PhysicalDeviceImage2DViewOf3DFeaturesEXT>();
        LOG_INFO(Render_Vulkan, "- image2DViewOf3D: {}",
                 image_2d_view_of_3d_features.image2DViewOf3D);
        LOG_INFO(Render_Vulkan, "- sampler2DViewOf3D: {}",
                 image_2d_view_of_3d_features.sampler2DViewOf3D);
    }
    image_view_min_lod = add_extension(VK_EXT_IMAGE_VIEW_MIN_LOD_EXTENSION_NAME);
    supports_memory_budget = add_extension(VK_EXT_MEMORY_BUDGET_EXTENSION_NAME);
    // bbport: the HDR output's mastering metadata (bbport_hdr.h); optional.
    hdr_metadata = add_extension(VK_EXT_HDR_METADATA_EXTENSION_NAME);
    // bbport: guest direct memory allocated here and mapped by the runtime (BbGuestMemory).
#ifdef _WIN32
    // bbport (Windows): dma-buf export is Linux-only (the runtime maps the fd); no export here.
    guest_memory_export = false;
#else
    guest_memory_export = add_extension(VK_KHR_EXTERNAL_MEMORY_FD_EXTENSION_NAME) &&
                          add_extension(VK_EXT_EXTERNAL_MEMORY_DMA_BUF_EXTENSION_NAME);
#endif
    // bbport: or host memory imported into Vulkan (drivers whose dma-buf does not fit, NVIDIA).
    host_memory_import = add_extension(VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME);
    // bbport: FSR 4 v07 INT8 (vk_temporal_upscaler): quad derivatives in compute shaders.
    compute_shader_derivatives = add_extension(VK_KHR_COMPUTE_SHADER_DERIVATIVES_EXTENSION_NAME);
    // bbport: FSR 4.1.1 passes (dot2 of halves accumulated in float, as vkd3d-proton translates them).
    mixed_float_dot_product =
        feature_chain.get<vk::PhysicalDeviceShaderMixedFloatDotProductFeaturesVALVE>()
            .shaderMixedFloatDotProductFloat16AccFloat32 &&
        add_extension(VK_VALVE_SHADER_MIXED_FLOAT_DOT_PRODUCT_EXTENSION_NAME);
    // bbport: FSR 4.1.1's FP8 variant (RDNA4): FP8 cooperative matrices. Cooperative matrices
    // alone (FP16) run it emulated, for testing (BB_FSR411_VARIANT=fp8emu).
    cooperative_matrix =
        feature_chain.get<vk::PhysicalDeviceCooperativeMatrixFeaturesKHR>().cooperativeMatrix &&
        add_extension(VK_KHR_COOPERATIVE_MATRIX_EXTENSION_NAME);
    shader_float8 =
        cooperative_matrix &&
        feature_chain.get<vk::PhysicalDeviceShaderFloat8FeaturesEXT>().shaderFloat8CooperativeMatrix &&
        add_extension(VK_EXT_SHADER_FLOAT8_EXTENSION_NAME);
    if (compute_shader_derivatives) {
        compute_shader_derivatives_features =
            feature_chain.get<vk::PhysicalDeviceComputeShaderDerivativesFeaturesKHR>();
    }
    // bbport: pipeline shading rates, only when the reflection pass asks for one
    // (vk_graphics_pipeline.cpp ReflectionShadingRate); otherwise the extension stays off.
    if (ReflectionShadingRateWanted()) {
        pipeline_shading_rate =
            feature_chain.get<vk::PhysicalDeviceFragmentShadingRateFeaturesKHR>()
                .pipelineFragmentShadingRate &&
            add_extension(VK_KHR_FRAGMENT_SHADING_RATE_EXTENSION_NAME);
        LOG_INFO(Render_Vulkan, "Reflection shading rate: {}",
                 pipeline_shading_rate ? "available" : "not supported by this GPU");
    }
    shader_clock = add_extension(VK_KHR_SHADER_CLOCK_EXTENSION_NAME);
    if (shader_clock) {
        shader_clock_features = feature_chain.get<vk::PhysicalDeviceShaderClockFeaturesKHR>();
        LOG_INFO(Render_Vulkan, "- shaderSubgroupClock: {}",
                 shader_clock_features.shaderSubgroupClock);
    }
    const bool calibrated_timestamps =
        TRACY_GPU_ENABLED ? add_extension(VK_EXT_CALIBRATED_TIMESTAMPS_EXTENSION_NAME) : false;

    const auto family_properties = physical_device.getQueueFamilyProperties();
    if (family_properties.empty()) {
        LOG_CRITICAL(Render_Vulkan, "Physical device reported no queues.");
        return false;
    }

    bool graphics_queue_found = false;
    for (std::size_t i = 0; i < family_properties.size(); i++) {
        const u32 index = static_cast<u32>(i);
        if (family_properties[i].queueFlags & vk::QueueFlagBits::eGraphics) {
            queue_family_index = index;
            graphics_queue_found = true;
        }
    }

    if (!graphics_queue_found) {
        LOG_CRITICAL(Render_Vulkan, "Unable to find graphics and/or present queues.");
        return false;
    }

    // bbport: FSR frame generation presents on a second queue of the graphics family, so its
    // paced copies do not wait behind the next frame's draws (from Supermedo/bloodborne_pc PR #69
    // by FIocker; BB_FSR_PRESENT_QUEUE=0: the shared queue). Same family: no ownership transfers.
    const char* fsr_present_queue = std::getenv("BB_FSR_PRESENT_QUEUE");
    const bool separate_present = BbSettings::FrameGenerationStarted() &&
                                  BbSettings::Get().startup_fg_backend == BbSettings::FgFsr &&
                                  IsFsrGenerationSupported() &&
                                  (!fsr_present_queue || fsr_present_queue[0] != '0') &&
                                  family_properties[queue_family_index].queueCount >= 2;
    static constexpr std::array queue_priorities = {1.0f, 1.0f};
    const vk::DeviceQueueCreateInfo queue_info = {
        .queueFamilyIndex = queue_family_index,
        .queueCount = separate_present ? 2u : 1u,
        .pQueuePriorities = queue_priorities.data(),
    };
    // bbport: a queue of a compute and transfer family without graphics, for reading back GPU
    // data the GPU finished writing long ago without waiting behind the queued frame
    // (BufferCache::DownloadMemory). BB_READBACK_QUEUE=0 turns it off.
    std::array<vk::DeviceQueueCreateInfo, 2> queue_infos{queue_info};
    u32 queue_info_count = 1;
    if (const char* env = std::getenv("BB_READBACK_QUEUE"); !env || env[0] != '0') {
        for (std::size_t i = 0; i < family_properties.size(); i++) {
            const auto flags = family_properties[i].queueFlags;
            if (!(flags & vk::QueueFlagBits::eGraphics) && (flags & vk::QueueFlagBits::eCompute) &&
                family_properties[i].queueCount > 0) {
                readback_family_index = static_cast<u32>(i);
                queue_infos[1] = vk::DeviceQueueCreateInfo{
                    .queueFamilyIndex = readback_family_index,
                    .queueCount = 1,
                    .pQueuePriorities = queue_priorities.data(),
                };
                queue_info_count = 2;
                break;
            }
        }
    }

    const auto vk11_features = feature_chain.get<vk::PhysicalDeviceVulkan11Features>();
    vk12_features = feature_chain.get<vk::PhysicalDeviceVulkan12Features>();
    vk13_features = feature_chain.get<vk::PhysicalDeviceVulkan13Features>();
    // bbport: DLSS (optional bridge library) needs its own device extensions on NVIDIA GPUs.
    std::vector<const char*> dlss_extensions;
    std::vector<const char*> dlss_added; // the ones only DLSS asked for (dropped on a retry)
    bb_boot_mark("DLSS probe");
    if (Dlss* dlss = Dlss::Get()) {
        dlss->AppendDeviceExtensions(*instance, physical_device, dlss_extensions);
        for (const char* name : dlss_extensions) {
            if (std::none_of(enabled_extensions.begin(), enabled_extensions.end(),
                             [&](const char* e) { return std::string_view{e} == name; }) &&
                enabled_extensions.size() < enabled_extensions.capacity()) {
                enabled_extensions.push_back(name);
                dlss_added.push_back(name);
            }
        }
    }
    // bbport: NVIDIA Reflex (VK_NV_low_latency2 rev 3 + VK_KHR_present_id; from
    // Supermedo/bloodborne_pc PR #69 by FIocker), only when chosen for this start.
    reflex_supported = false;
    {
        // Auto (the default): Reflex on for an NVIDIA GPU, off elsewhere; Anti-Lag 2 on for an AMD GPU.
        auto& st = BbSettings::Get();
        const bool nvidia = GetVendorID() == 0x10DE, amd = GetVendorID() == 0x1002;
        int reflex = st.startup_reflex;
        if (reflex == BbSettings::ReflexAuto) reflex = nvidia ? BbSettings::ReflexOn : BbSettings::ReflexOff;
        st.reflex_resolved = reflex;
        int anti_lag = st.startup_anti_lag;
        if (anti_lag == BbSettings::AntiLagAuto) anti_lag = amd ? BbSettings::AntiLagOn : BbSettings::AntiLagOff;
        if (anti_lag == BbSettings::AntiLagOn) {
            std::vector<const char*> al_ext;
            anti_lag_supported = AntiLag::ConfigureDevice(physical_device, al_ext);
            for (const char* name : al_ext) {
                if (enabled_extensions.size() < enabled_extensions.capacity()) enabled_extensions.push_back(name);
                else anti_lag_supported = false;
            }
            if (!anti_lag_supported) {
                std::printf("Anti-Lag 2: not supported by this GPU or driver (VK_AMD_anti_lag); off\n");
            }
        }
        std::printf("Low latency: reflex=%s (setting %s), anti-lag-2=%s (setting %s), GPU vendor 0x%04x\n",
                    BbSettings::ReflexModeName(reflex), BbSettings::ReflexModeName(st.startup_reflex),
                    anti_lag_supported ? "on" : "off", BbSettings::AntiLagModeName(st.startup_anti_lag),
                    unsigned(GetVendorID()));
    }
    if (BbSettings::Get().reflex_resolved != BbSettings::ReflexOff) {
        std::vector<const char*> reflex_extensions;
        vk::PhysicalDeviceVulkan12Features reflex_vk12{};
        vk::PhysicalDevicePresentIdFeaturesKHR reflex_present_id{};
        reflex_supported = Reflex::ConfigureDevice(physical_device, reflex_extensions, reflex_vk12,
                                                   reflex_present_id) &&
                           vk12_features.timelineSemaphore;
        for (const char* name : reflex_supported ? reflex_extensions : std::vector<const char*>{}) {
            if (std::none_of(enabled_extensions.begin(), enabled_extensions.end(),
                             [&](const char* e) { return std::string_view{e} == name; })) {
                if (enabled_extensions.size() >= enabled_extensions.capacity()) {
                    reflex_supported = false;
                    break;
                }
                enabled_extensions.push_back(name);
            }
        }
        if (!reflex_supported) {
            std::printf("Reflex: not supported by this GPU or driver (VK_NV_low_latency2 rev 3, "
                        "VK_KHR_present_id); off\n");
        }
    }
    vk::StructureChain device_chain = {
        vk::DeviceCreateInfo{
            .queueCreateInfoCount = queue_info_count,
            .pQueueCreateInfos = queue_infos.data(),
            .enabledExtensionCount = static_cast<u32>(enabled_extensions.size()),
            .ppEnabledExtensionNames = enabled_extensions.data(),
        },
        vk::PhysicalDeviceFeatures2{
            .features{
                .robustBufferAccess = features.robustBufferAccess,
                .imageCubeArray = features.imageCubeArray,
                .independentBlend = features.independentBlend,
                .geometryShader = features.geometryShader,
                .tessellationShader = features.tessellationShader,
                .sampleRateShading = features.sampleRateShading,
                .dualSrcBlend = features.dualSrcBlend,
                .logicOp = features.logicOp,
                .multiDrawIndirect = features.multiDrawIndirect,
                .depthClamp = features.depthClamp,
                .depthBiasClamp = features.depthBiasClamp,
                .fillModeNonSolid = features.fillModeNonSolid,
                .depthBounds = features.depthBounds,
                .wideLines = features.wideLines,
                .multiViewport = features.multiViewport,
                .samplerAnisotropy = features.samplerAnisotropy,
                // bbport: exact sample counts for the game's occlusion queries (vk_occlusion.h).
                .occlusionQueryPrecise = features.occlusionQueryPrecise,
                .vertexPipelineStoresAndAtomics = features.vertexPipelineStoresAndAtomics,
                .fragmentStoresAndAtomics = features.fragmentStoresAndAtomics,
                .shaderImageGatherExtended = features.shaderImageGatherExtended,
                .shaderStorageImageExtendedFormats = features.shaderStorageImageExtendedFormats,
                .shaderStorageImageMultisample = features.shaderStorageImageMultisample,
                // bbport: required by the FSR 3 accumulate shaders (vk_temporal_upscaler).
                .shaderStorageImageWriteWithoutFormat =
                    features.shaderStorageImageWriteWithoutFormat,
                .shaderClipDistance = features.shaderClipDistance,
                .shaderFloat64 = features.shaderFloat64,
                .shaderInt64 = features.shaderInt64,
                .shaderInt16 = features.shaderInt16,
                .sparseBinding = features.sparseBinding,
                .sparseResidencyBuffer = features.sparseResidencyBuffer,
            },
        },
        vk::PhysicalDeviceVulkan11Features{
            .storageBuffer16BitAccess = vk11_features.storageBuffer16BitAccess,
            .shaderDrawParameters = vk11_features.shaderDrawParameters,
        },
        vk::PhysicalDeviceVulkan12Features{
            .samplerMirrorClampToEdge = vk12_features.samplerMirrorClampToEdge,
            .drawIndirectCount = vk12_features.drawIndirectCount,
            .storageBuffer8BitAccess = vk12_features.storageBuffer8BitAccess,
            .shaderBufferInt64Atomics = vk12_features.shaderBufferInt64Atomics,
            .shaderSharedInt64Atomics = vk12_features.shaderSharedInt64Atomics,
            .shaderFloat16 = vk12_features.shaderFloat16,
            .shaderInt8 = vk12_features.shaderInt8,
            .scalarBlockLayout = vk12_features.scalarBlockLayout,
            .uniformBufferStandardLayout = vk12_features.uniformBufferStandardLayout,
            .separateDepthStencilLayouts = vk12_features.separateDepthStencilLayouts,
            .hostQueryReset = vk12_features.hostQueryReset,
            .timelineSemaphore = vk12_features.timelineSemaphore,
            .bufferDeviceAddress = vk12_features.bufferDeviceAddress,
            .vulkanMemoryModel = vk12_features.vulkanMemoryModel,
            .vulkanMemoryModelDeviceScope = vk12_features.vulkanMemoryModelDeviceScope,
            .shaderOutputLayer = vk12_features.shaderOutputLayer,
        },
        vk::PhysicalDeviceVulkan13Features{
            .robustImageAccess = vk13_features.robustImageAccess,
            .shaderDemoteToHelperInvocation = vk13_features.shaderDemoteToHelperInvocation,
            .subgroupSizeControl = vk13_features.subgroupSizeControl,
            .computeFullSubgroups = vk13_features.computeFullSubgroups,
            .synchronization2 = vk13_features.synchronization2,
            .dynamicRendering = vk13_features.dynamicRendering,
            .shaderIntegerDotProduct = vk13_features.shaderIntegerDotProduct,
            .maintenance4 = vk13_features.maintenance4,
        },
        // Extensions
        vk::PhysicalDeviceCustomBorderColorFeaturesEXT{
            .customBorderColors = true,
            .customBorderColorWithoutFormat = true,
        },
        vk::PhysicalDeviceExtendedDynamicState3FeaturesEXT{
            .extendedDynamicState3ColorWriteMask =
                dynamic_state_3_features.extendedDynamicState3ColorWriteMask,
        },
        vk::PhysicalDeviceDepthClipControlFeaturesEXT{
            .depthClipControl = true,
        },
        vk::PhysicalDeviceDepthClipEnableFeaturesEXT{
            .depthClipEnable = true,
        },
        vk::PhysicalDeviceRobustness2FeaturesEXT{
            .robustBufferAccess2 = true,
            .robustImageAccess2 = true,
            .nullDescriptor = true,
        },
        vk::PhysicalDeviceVertexInputDynamicStateFeaturesEXT{
            .vertexInputDynamicState = true,
        },
        vk::PhysicalDevicePrimitiveTopologyListRestartFeaturesEXT{
            .primitiveTopologyListRestart = list_restart_features.primitiveTopologyListRestart,
            .primitiveTopologyPatchListRestart =
                list_restart_features.primitiveTopologyPatchListRestart,
        },
        vk::PhysicalDeviceFragmentShaderBarycentricFeaturesKHR{
            .fragmentShaderBarycentric = true,
        },
        vk::PhysicalDeviceProvokingVertexFeaturesEXT{
            .provokingVertexLast = true,
        },
        vk::PhysicalDeviceVertexAttributeDivisorFeatures{
            .vertexAttributeInstanceRateDivisor = true,
        },
        vk::PhysicalDeviceMaintenance5FeaturesKHR{
            .maintenance5 = true,
        },
        vk::PhysicalDeviceMaintenance6FeaturesKHR{
            .maintenance6 = true,
        },
        vk::PhysicalDeviceMaintenance8FeaturesKHR{
            .maintenance8 = true,
        },
        vk::PhysicalDeviceAttachmentFeedbackLoopLayoutFeaturesEXT{
            .attachmentFeedbackLoopLayout = true,
        },
        vk::PhysicalDeviceAttachmentFeedbackLoopDynamicStateFeaturesEXT{
            .attachmentFeedbackLoopDynamicState = true,
        },
        vk::PhysicalDeviceShaderAtomicFloat2FeaturesEXT{
            .shaderBufferFloat32AtomicMinMax =
                shader_atomic_float2_features.shaderBufferFloat32AtomicMinMax,
            .shaderImageFloat32AtomicMinMax =
                shader_atomic_float2_features.shaderImageFloat32AtomicMinMax,
        },
        vk::PhysicalDeviceWorkgroupMemoryExplicitLayoutFeaturesKHR{
            .workgroupMemoryExplicitLayout =
                workgroup_memory_explicit_layout_features.workgroupMemoryExplicitLayout,
            .workgroupMemoryExplicitLayoutScalarBlockLayout =
                workgroup_memory_explicit_layout_features
                    .workgroupMemoryExplicitLayoutScalarBlockLayout,
            .workgroupMemoryExplicitLayout16BitAccess =
                workgroup_memory_explicit_layout_features.workgroupMemoryExplicitLayout16BitAccess,
        },
        vk::PhysicalDeviceImage2DViewOf3DFeaturesEXT{
            .image2DViewOf3D = image_2d_view_of_3d_features.image2DViewOf3D,
            .sampler2DViewOf3D = image_2d_view_of_3d_features.sampler2DViewOf3D,
        },
        vk::PhysicalDeviceImageViewMinLodFeaturesEXT{
            .minLod = true,
        },
        vk::PhysicalDeviceShaderClockFeaturesKHR{
            .shaderSubgroupClock = shader_clock_features.shaderSubgroupClock,
        },
        vk::PhysicalDeviceComputeShaderDerivativesFeaturesKHR{
            .computeDerivativeGroupQuads =
                compute_shader_derivatives_features.computeDerivativeGroupQuads,
            .computeDerivativeGroupLinear =
                compute_shader_derivatives_features.computeDerivativeGroupLinear,
        },
        vk::PhysicalDeviceShaderMixedFloatDotProductFeaturesVALVE{
            .shaderMixedFloatDotProductFloat16AccFloat32 = true,
        },
        vk::PhysicalDeviceCooperativeMatrixFeaturesKHR{
            .cooperativeMatrix = true,
        },
        vk::PhysicalDeviceShaderFloat8FeaturesEXT{
            .shaderFloat8 = true,
            .shaderFloat8CooperativeMatrix = true,
        },
        vk::PhysicalDeviceGraphicsPipelineLibraryFeaturesEXT{
            .graphicsPipelineLibrary = true,
        },
        vk::PhysicalDevicePresentIdFeaturesKHR{
            .presentId = true,
        },
        vk::PhysicalDeviceFaultFeaturesEXT{
            .deviceFault = true,
        },
        vk::PhysicalDeviceAntiLagFeaturesAMD{
            .antiLag = true,
        },
        vk::PhysicalDeviceFragmentShadingRateFeaturesKHR{
            .pipelineFragmentShadingRate = true,
        },
    };
    if (!device_fault) {
        device_chain.unlink<vk::PhysicalDeviceFaultFeaturesEXT>();
    }
    if (!reflex_supported) {
        device_chain.unlink<vk::PhysicalDevicePresentIdFeaturesKHR>();
    }
    if (!anti_lag_supported) {
        device_chain.unlink<vk::PhysicalDeviceAntiLagFeaturesAMD>();
    }
    if (!pipeline_shading_rate) {
        device_chain.unlink<vk::PhysicalDeviceFragmentShadingRateFeaturesKHR>();
    }

    if (!custom_border_color) {
        device_chain.unlink<vk::PhysicalDeviceCustomBorderColorFeaturesEXT>();
    }
    if (!dynamic_state_3) {
        device_chain.unlink<vk::PhysicalDeviceExtendedDynamicState3FeaturesEXT>();
    }
    if (!depth_clip_control) {
        device_chain.unlink<vk::PhysicalDeviceDepthClipControlFeaturesEXT>();
    }
    if (!depth_clip_enable) {
        device_chain.unlink<vk::PhysicalDeviceDepthClipEnableFeaturesEXT>();
    }
    if (!vertex_input_dynamic_state) {
        device_chain.unlink<vk::PhysicalDeviceVertexInputDynamicStateFeaturesEXT>();
    }
    if (!list_restart) {
        device_chain.unlink<vk::PhysicalDevicePrimitiveTopologyListRestartFeaturesEXT>();
    }
    if (!fragment_shader_barycentric) {
        device_chain.unlink<vk::PhysicalDeviceFragmentShaderBarycentricFeaturesKHR>();
    }
    if (!provoking_vertex) {
        device_chain.unlink<vk::PhysicalDeviceProvokingVertexFeaturesEXT>();
    }
    if (!maintenance_5) {
        device_chain.unlink<vk::PhysicalDeviceMaintenance5FeaturesKHR>();
    }
    if (!maintenance_6) {
        device_chain.unlink<vk::PhysicalDeviceMaintenance6FeaturesKHR>();
    }
    if (!maintenance_8) {
        device_chain.unlink<vk::PhysicalDeviceMaintenance8FeaturesKHR>();
    }
    if (!attachment_feedback_loop) {
        device_chain.unlink<vk::PhysicalDeviceAttachmentFeedbackLoopLayoutFeaturesEXT>();
        device_chain.unlink<vk::PhysicalDeviceAttachmentFeedbackLoopDynamicStateFeaturesEXT>();
    }
    if (!shader_atomic_float2) {
        device_chain.unlink<vk::PhysicalDeviceShaderAtomicFloat2FeaturesEXT>();
    }
    if (!workgroup_memory_explicit_layout) {
        device_chain.unlink<vk::PhysicalDeviceWorkgroupMemoryExplicitLayoutFeaturesKHR>();
    }
    if (!image_2d_view_of_3d) {
        device_chain.unlink<vk::PhysicalDeviceImage2DViewOf3DFeaturesEXT>();
    }
    if (!image_view_min_lod) {
        device_chain.unlink<vk::PhysicalDeviceImageViewMinLodFeaturesEXT>();
    }
    if (!shader_clock) {
        device_chain.unlink<vk::PhysicalDeviceShaderClockFeaturesKHR>();
    }
    if (!compute_shader_derivatives) {
        device_chain.unlink<vk::PhysicalDeviceComputeShaderDerivativesFeaturesKHR>();
    }
    if (!mixed_float_dot_product) {
        device_chain.unlink<vk::PhysicalDeviceShaderMixedFloatDotProductFeaturesVALVE>();
    }
    if (!cooperative_matrix) {
        device_chain.unlink<vk::PhysicalDeviceCooperativeMatrixFeaturesKHR>();
    }
    if (!shader_float8) {
        device_chain.unlink<vk::PhysicalDeviceShaderFloat8FeaturesEXT>();
    }
    if (!graphics_pipeline_library) {
        device_chain.unlink<vk::PhysicalDeviceGraphicsPipelineLibraryFeaturesEXT>();
    }

    bb_boot_mark("vkCreateDevice");
    auto [device_result, dev] = physical_device.createDeviceUnique(device_chain.get());
    bb_boot_mark("vkCreateDevice done");
    if (device_result != vk::Result::eSuccess && !dlss_added.empty()) {
        // The driver lists NGX's extensions but cannot start them (a broken or partial driver
        // install): ErrorInitializationFailed. DLSS is optional, so again without them (from
        // deadinside's Supermedo/bloodborne_pc 72e5c8ce, issues #135 #147 #152; the same
        // fallback by parsifal295, PR #58 there / 3e3b760f, whose reason names the result).
        LOG_WARNING(Render_Vulkan, "Device creation with the DLSS extensions failed ({}): "
                    "again without them", vk::to_string(device_result));
        if (Dlss* dlss = Dlss::Get()) {
            dlss->Disable(fmt::format("the Vulkan device does not start with NGX's extensions: "
                                      "{} (update or reinstall the NVIDIA driver)",
                                      vk::to_string(device_result)));
        }
        enabled_extensions.erase(
            std::remove_if(enabled_extensions.begin(), enabled_extensions.end(),
                           [&](const char* e) {
                               return std::find(dlss_added.begin(), dlss_added.end(), e) !=
                                      dlss_added.end();
                           }),
            enabled_extensions.end());
        auto& create_info = device_chain.get<vk::DeviceCreateInfo>();
        create_info.enabledExtensionCount = static_cast<u32>(enabled_extensions.size());
        create_info.ppEnabledExtensionNames = enabled_extensions.data();
        auto [retry_result, retry_dev] = physical_device.createDeviceUnique(device_chain.get());
        device_result = retry_result;
        dev = std::move(retry_dev);
    }
    if (device_result != vk::Result::eSuccess) {
        LOG_CRITICAL(Render_Vulkan, "Failed to create device: {}", vk::to_string(device_result));
        return false;
    }
    device = std::move(dev);

    VULKAN_HPP_DEFAULT_DISPATCHER.init(*device);
    // An extension the driver lists and enables but whose commands it does not resolve counts as
    // missing: calling them jumped to address 0 (RIP=0; NVIDIA 595, Intel ANV). From deadinside's
    // Supermedo/bloodborne_pc 72e5c8ce (issues #161 #177 #181).
    {
        const auto& dispatch = VULKAN_HPP_DEFAULT_DISPATCHER;
        const auto require = [](bool& flag, const void* command, const char* name) {
            if (flag && !command) {
                LOG_WARNING(Render_Vulkan, "{} is enabled but its commands are not resolved: off",
                            name);
                flag = false;
            }
        };
        require(buffer_marker, reinterpret_cast<const void*>(dispatch.vkCmdWriteBufferMarkerAMD),
                VK_AMD_BUFFER_MARKER_EXTENSION_NAME);
        require(vertex_input_dynamic_state,
                reinterpret_cast<const void*>(dispatch.vkCmdSetVertexInputEXT),
                VK_EXT_VERTEX_INPUT_DYNAMIC_STATE_EXTENSION_NAME);
        require(dynamic_state_3, reinterpret_cast<const void*>(dispatch.vkCmdSetColorWriteMaskEXT),
                VK_EXT_EXTENDED_DYNAMIC_STATE_3_EXTENSION_NAME);
        require(host_memory_import,
                reinterpret_cast<const void*>(dispatch.vkGetMemoryHostPointerPropertiesEXT),
                VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME);
        ASSERT_MSG(dispatch.vkCmdPushDescriptorSetKHR,
                   "the driver does not resolve vkCmdPushDescriptorSetKHR (VK_KHR_push_descriptor)");
    }
    if (Dlss* dlss = Dlss::Get()) {
        dlss->Initialize(*instance, physical_device, *device);
    }
    bb_boot_mark("DLSS init done");

    graphics_queue = device->getQueue(queue_family_index, 0);
    present_queue = device->getQueue(queue_family_index, separate_present ? 1 : 0);
    // bbport: frame generation runs this session only when its provider is here (decided before
    // the renderer exists, so nothing of it is set up otherwise: camera constants, object motion,
    // the output-size UI path).
    if (BbSettings::FrameGenerationStarted()) {
        auto& settings = BbSettings::Get();
        static std::string problem;
        const bool fsr = settings.startup_fg_backend == BbSettings::FgFsr;
        const Dlss* dlss = Dlss::Get();
        const bool ok = fsr ? IsFsrGenerationSupported()
                            : dlss && dlss->FgAvailable() && dlss->FgMaxGenerated() > 0;
        if (!ok) {
            problem = fsr ? "FSR frame generation needs VK_KHR_compute_shader_derivatives (linear "
                            "groups), which this GPU or driver lacks"
                          : dlss ? dlss->FgProblem()
                                 : "the DLSS bridge (bbport_dlss.dll) and NVIDIA's libraries are "
                                   "not installed";
            settings.fg_problem = problem.c_str();
            std::printf("Frame generation: %s unavailable (%s); presenting normally\n",
                        fsr ? "FSR" : "DLSS", problem.c_str());
        }
        settings.fg_active = ok;
    }
    AntiLag::Initialize(*device, anti_lag_supported);
    BbSettings::Get().anti_lag_active = AntiLag::Active();
    if (BbSettings::Get().reflex_resolved != BbSettings::ReflexOff) {
        Reflex::Initialize(*instance, physical_device, *device, reflex_supported);
        reflex_supported = Reflex::Tracking();
        BbSettings::Get().reflex_active = reflex_supported;
        if (reflex_supported && present_queue != graphics_queue) {
            Reflex::OnPresentQueueCreated(present_queue);
        }
    }
    if (readback_family_index != NoFamily) {
        readback_queue = device->getQueue(readback_family_index, 0);
        LOG_INFO(Render_Vulkan, "Readback queue: family {}", readback_family_index);
    }

    if (calibrated_timestamps) {
        const auto [time_domains_result, time_domains] =
            physical_device.getCalibrateableTimeDomainsEXT();
        if (time_domains_result == vk::Result::eSuccess) {
#if _WIN64
            const bool has_host_time_domain =
                std::find(time_domains.cbegin(), time_domains.cend(),
                          vk::TimeDomainEXT::eQueryPerformanceCounter) != time_domains.cend();
#elif __linux__
            const bool has_host_time_domain =
                std::find(time_domains.cbegin(), time_domains.cend(),
                          vk::TimeDomainEXT::eClockMonotonicRaw) != time_domains.cend();
#else
            // Tracy limitation means only Windows and Linux can use host time domain.
            // https://github.com/shadps4-emu/tracy/blob/c6d779d78508514102fbe1b8eb28bda10d95bb2a/public/tracy/TracyVulkan.hpp#L384-L389
            const bool has_host_time_domain = false;
#endif
            if (has_host_time_domain) {
                static constexpr std::string_view context_name{"vk_rasterizer"};
                profiler_context = TracyVkContextHostCalibrated(
                    *instance, physical_device, *device,
                    VULKAN_HPP_DEFAULT_DISPATCHER.vkGetInstanceProcAddr,
                    VULKAN_HPP_DEFAULT_DISPATCHER.vkGetDeviceProcAddr);
                TracyVkContextName(profiler_context, context_name.data(), context_name.size());
            }
        } else {
            LOG_WARNING(Render_Vulkan, "Could not query calibrated time domains for profiling: {}",
                        vk::to_string(time_domains_result));
        }
    }

    CreateAllocator();
    return true;
}

namespace {
const Instance* stats_instance = nullptr;
}

void VmaDeviceUsage(u64& block_bytes, u64& allocation_bytes) {
    block_bytes = allocation_bytes = 0;
    if (!stats_instance) {
        return;
    }
    const auto props = stats_instance->GetPhysicalDevice().getMemoryProperties();
    std::array<VmaBudget, VK_MAX_MEMORY_HEAPS> budgets{};
    vmaGetHeapBudgets(stats_instance->GetAllocator(), budgets.data());
    for (u32 heap = 0; heap < props.memoryHeapCount; ++heap) {
        if (props.memoryHeaps[heap].flags & vk::MemoryHeapFlagBits::eDeviceLocal) {
            block_bytes += budgets[heap].statistics.blockBytes;
            allocation_bytes += budgets[heap].statistics.allocationBytes;
        }
    }
}

void Instance::CreateAllocator() {
    const VmaVulkanFunctions functions = {
        .vkGetInstanceProcAddr = VULKAN_HPP_DEFAULT_DISPATCHER.vkGetInstanceProcAddr,
        .vkGetDeviceProcAddr = VULKAN_HPP_DEFAULT_DISPATCHER.vkGetDeviceProcAddr,
    };
    // bbport: new device memory per frame (BB_FRAME_LOG alloc_mb).
    static const VmaDeviceMemoryCallbacks memory_callbacks = {
        .pfnAllocate = [](VmaAllocator, uint32_t, VkDeviceMemory, VkDeviceSize size, void*) {
            BbStats::device_alloc_bytes.fetch_add(size, std::memory_order_relaxed);
        },
        .pfnFree = [](VmaAllocator, uint32_t, VkDeviceMemory, VkDeviceSize size, void*) {
            BbStats::device_free_bytes.fetch_add(size, std::memory_order_relaxed);
        },
    };

    // bbport: 64 MiB blocks (VMA default 256 MiB). A block goes back to the driver only once
    // empty: images freed here and there (the texture collector) left 256 MiB blocks mostly
    // empty and held. BB_VMA_BLOCK_MB=N.
    static const VkDeviceSize block_size = [] {
        const char* env = std::getenv("BB_VMA_BLOCK_MB");
        return VkDeviceSize(env ? std::max(1ul, std::strtoul(env, nullptr, 10)) : 64ul) << 20;
    }();
    const VmaAllocatorCreateInfo allocator_info = {
        .flags = VMA_ALLOCATOR_CREATE_BUFFER_DEVICE_ADDRESS_BIT,
        .physicalDevice = physical_device,
        .device = *device,
        .preferredLargeHeapBlockSize = block_size,
        .pDeviceMemoryCallbacks = &memory_callbacks,
        .pVulkanFunctions = &functions,
        .instance = *instance,
        .vulkanApiVersion = TargetVulkanApiVersion,
    };

    const VkResult result = vmaCreateAllocator(&allocator_info, &allocator);
    stats_instance = this;
    if (result != VK_SUCCESS) {
        UNREACHABLE_MSG("Failed to initialize VMA with error {}",
                        vk::to_string(vk::Result{result}));
    }
}

void Instance::CollectDeviceParameters() {
    const vk::StructureChain property_chain =
        physical_device
            .getProperties2<vk::PhysicalDeviceProperties2, vk::PhysicalDeviceDriverProperties>();
    const vk::PhysicalDeviceDriverProperties driver =
        property_chain.get<vk::PhysicalDeviceDriverProperties>();

    driver_id = driver.driverID;
    vendor_name = driver.driverName.data();

    const std::string model_name{GetModelName()};
    const std::string driver_version = GetDriverVersionName();
    const std::string driver_name = fmt::format("{} {}", vendor_name, driver_version);
    const std::string api_version = GetReadableVersion(properties.apiVersion);
    const std::string extensions = fmt::format("{}", fmt::join(available_extensions, ", "));

    // bbport: in every log (reports of hangs and device loss need it; LOG_INFO is filtered out).
    u64 device_local = 0;
    for (u32 i = 0; i < memory_properties.memoryHeapCount; ++i) {
        if (memory_properties.memoryHeaps[i].flags & vk::MemoryHeapFlagBits::eDeviceLocal) {
            device_local = std::max<u64>(device_local, memory_properties.memoryHeaps[i].size);
        }
    }
    std::printf("GPU: %s%s, %llu MiB VRAM; %s %s (%s), Vulkan %s\n", model_name.c_str(),
                IsIntegrated() ? " (integrated)" : "",
                static_cast<unsigned long long>(device_local >> 20), vendor_name.c_str(),
                driver_version.c_str(), driver.driverInfo.data(), api_version.c_str());
    // Flushed, so it is there even if the device is lost right after (as in Supermedo c07f0ffa).
    std::fflush(stdout);
    LOG_INFO(Render_Vulkan, "GPU_Vendor: {}", vendor_name);
    LOG_INFO(Render_Vulkan, "GPU_Model: {}", model_name);
    LOG_INFO(Render_Vulkan, "GPU_Integrated: {}", IsIntegrated() ? "Yes" : "No");
    LOG_INFO(Render_Vulkan, "GPU_Vulkan_Driver: {}", driver_name);
    LOG_INFO(Render_Vulkan, "GPU_Vulkan_Version: {}", api_version);
    LOG_INFO(Render_Vulkan, "GPU_Vulkan_Extensions: {}", extensions);
}

void Instance::CollectPhysicalMemoryInfo() {
    vk::PhysicalDeviceMemoryBudgetPropertiesEXT budget{};
    vk::PhysicalDeviceMemoryProperties2 props = {
        .pNext = supports_memory_budget ? &budget : nullptr,
    };
    physical_device.getMemoryProperties2(&props);
    const auto& memory_props = props.memoryProperties;
    const size_t num_props = memory_props.memoryHeapCount;
    total_memory_budget = 0;
    u64 device_initial_usage = 0;
    u64 local_memory = 0;
    for (size_t i = 0; i < num_props; ++i) {
        const bool is_device_local =
            (memory_props.memoryHeaps[i].flags & vk::MemoryHeapFlagBits::eDeviceLocal) !=
            vk::MemoryHeapFlags{};
        if (!IsIntegrated() && !is_device_local) {
            // Ignore non-device local memory on discrete GPUs.
            continue;
        }
        valid_heaps.push_back(i);
        if (is_device_local) {
            local_memory += memory_props.memoryHeaps[i].size;
        }
        if (supports_memory_budget) {
            device_initial_usage += budget.heapUsage[i];
            total_memory_budget += budget.heapBudget[i];
            continue;
        }
        // If memory budget is not supported, use the size of the heap as the budget.
        total_memory_budget += memory_props.memoryHeaps[i].size;
    }
    // BB_VRAM_HEAP_MB=N (tests, with BB_VRAM_LIMIT_MB): the card's own memory taken as N MiB too, so a
    // 3.16 GB card whose driver budget is 2.6 GB is BB_VRAM_HEAP_MB=3236 BB_VRAM_LIMIT_MB=2620.
    static const u64 heap_limit = [] {
        const char* env = std::getenv("BB_VRAM_HEAP_MB");
        const u64 mib = env && *env ? std::strtoull(env, nullptr, 10) : 0;
        if (mib != 0) {
            std::printf("GPU: VRAM heap taken as %llu MiB (BB_VRAM_HEAP_MB)\n", (unsigned long long)mib);
        }
        return mib << 20;
    }();
    total_local_memory = heap_limit != 0 ? std::min(local_memory, heap_limit) : local_memory;
    if (VramLimit() != 0) {
        total_memory_budget = std::min(total_memory_budget, VramLimit());
    }
    if (!IsIntegrated()) {
        // Reserve memory for system only if we have plenty of dedicated VRAM (> 4 GB).
        // On discrete GPUs with <= 4 GB VRAM, the driver's memory budget already accounts
        // for OS/DWM, so subtracting 1 GB starves the application working set.
        if (total_memory_budget > 4_GB) {
            const u64 system_memory = std::min<u64>(total_memory_budget / 8, 1_GB);
            total_memory_budget -= system_memory;
        }
        return;
    }
    // Leave at least 8 GB for the system on integrated GPUs.
    const s64 available_memory = static_cast<s64>(total_memory_budget - device_initial_usage);
    total_memory_budget =
        static_cast<u64>(std::max<s64>(available_memory - 8_GB, static_cast<s64>(local_memory)));
}

void Instance::CollectImageFormatInfo() {
    // Check for block texel view support using basic image format info.
    const vk::PhysicalDeviceImageFormatInfo2 block_texel_view_info{
        .format = vk::Format::eBc1RgbaUnormBlock,
        .type = vk::ImageType::e2D,
        .tiling = vk::ImageTiling::eOptimal,
        .usage = vk::ImageUsageFlagBits::eSampled,
        .flags = vk::ImageCreateFlagBits::eBlockTexelViewCompatible,
    };
    const auto block_texel_view_props =
        physical_device.getImageFormatProperties2(block_texel_view_info);
    supports_block_texel_view = block_texel_view_props.result == vk::Result::eSuccess;
    LOG_INFO(Render_Vulkan, "Block Texel View support: {}",
             supports_block_texel_view ? "Yes" : "No");

    // Check and log format support details.
    for (const auto& format : LiverpoolToVK::SurfaceFormats()) {
        if (!IsFormatSupported(format.vk_format, format.flags)) {
            LOG_WARNING(Render_Vulkan,
                        "Surface format data_format={}, number_format={} is not fully supported "
                        "(vk_format={}, missing features={})",
                        static_cast<u32>(format.data_format),
                        static_cast<u32>(format.number_format), vk::to_string(format.vk_format),
                        vk::to_string(format.flags & ~GetFormatFeatureFlags(format.vk_format)));
        }
    }
    for (const auto& format : LiverpoolToVK::DepthFormats()) {
        if (!IsFormatSupported(format.vk_format, format.flags)) {
            LOG_WARNING(Render_Vulkan,
                        "Depth format z_format={}, stencil_format={} is not fully supported "
                        "(vk_format={}, missing features={})",
                        static_cast<u32>(format.z_format), static_cast<u32>(format.stencil_format),
                        vk::to_string(format.vk_format),
                        vk::to_string(format.flags & ~GetFormatFeatureFlags(format.vk_format)));
        }
    }
}

void Instance::CollectToolingInfo() const {
    if (driver_id == vk::DriverId::eAmdProprietary ||
        driver_id == vk::DriverId::eIntelProprietaryWindows) {
        // AMD: Causes issues with Reshade.
        // Intel: Causes crash on start.
        return;
    }
    const auto [tools_result, tools] = physical_device.getToolProperties();
    if (tools_result != vk::Result::eSuccess) {
        LOG_ERROR(Render_Vulkan, "Could not get Vulkan tool properties: {}",
                  vk::to_string(tools_result));
        return;
    }
    for (const vk::PhysicalDeviceToolProperties& tool : tools) {
        const std::string_view name = tool.name;
        LOG_INFO(Render_Vulkan, "Attached debugging tool: {}", name);
    }
}

u64 Instance::GetDeviceMemoryUsage() const {
    vk::PhysicalDeviceMemoryBudgetPropertiesEXT memory_budget_props{};
    vk::PhysicalDeviceMemoryProperties2 props = {
        .pNext = &memory_budget_props,
    };
    physical_device.getMemoryProperties2(&props);

    u64 total_usage = 0;
    for (const size_t heap : valid_heaps) {
        total_usage += memory_budget_props.heapUsage[heap];
    }
    return total_usage;
}

u64 Instance::GetDeviceMemoryBudgetNow() const {
    vk::PhysicalDeviceMemoryBudgetPropertiesEXT memory_budget_props{};
    vk::PhysicalDeviceMemoryProperties2 props = {
        .pNext = &memory_budget_props,
    };
    physical_device.getMemoryProperties2(&props);

    u64 total_budget = 0;
    for (const size_t heap : valid_heaps) {
        total_budget += memory_budget_props.heapBudget[heap];
    }
    return VramLimit() != 0 ? std::min(total_budget, VramLimit()) : total_budget;
}

u64 Instance::GetDeviceBlockSlack() const {
    if (!allocator) {
        return 0;
    }
    std::array<VmaBudget, VK_MAX_MEMORY_HEAPS> budgets{};
    vmaGetHeapBudgets(allocator, budgets.data());
    u64 slack = 0;
    for (const size_t heap : valid_heaps) {
        const auto& stats = budgets[heap].statistics;
        slack += stats.blockBytes > stats.allocationBytes ? stats.blockBytes - stats.allocationBytes
                                                          : 0;
    }
    return slack;
}

vk::FormatFeatureFlags2 Instance::GetFormatFeatureFlags(vk::Format format) const {
    const auto it = format_properties.find(format);
    if (it == format_properties.end()) {
        UNIMPLEMENTED_MSG("Properties of format {} have not been queried.", vk::to_string(format));
    }

    return it->second.optimalTilingFeatures | it->second.bufferFeatures;
}

bool Instance::IsFormatSupported(const vk::Format format,
                                 const vk::FormatFeatureFlags2 flags) const {
    if (format == vk::Format::eUndefined) [[unlikely]] {
        return true;
    }
    return (GetFormatFeatureFlags(format) & flags) == flags;
}

vk::Format Instance::GetSupportedFormat(const vk::Format format,
                                        const vk::FormatFeatureFlags2 flags) const {
    if (!IsFormatSupported(format, flags)) [[unlikely]] {
        switch (format) {
        case vk::Format::eD16UnormS8Uint:
            if (IsFormatSupported(vk::Format::eD24UnormS8Uint, flags)) {
                return vk::Format::eD24UnormS8Uint;
            }
            if (IsFormatSupported(vk::Format::eD32SfloatS8Uint, flags)) {
                return vk::Format::eD32SfloatS8Uint;
            }
            break;
        case vk::Format::eR8Srgb:
            if (IsFormatSupported(vk::Format::eR8Unorm, flags)) {
                return vk::Format::eR8Unorm;
            }
            break;
        case vk::Format::eR8G8Srgb:
            if (IsFormatSupported(vk::Format::eR8G8Unorm, flags)) {
                return vk::Format::eR8G8Unorm;
            }
            break;
        case vk::Format::eR32G32B32Sfloat:
            if (IsFormatSupported(vk::Format::eR32G32B32A32Sfloat, flags)) {
                return vk::Format::eR32G32B32A32Sfloat;
            }
            break;
        case vk::Format::eR32G32B32Uint:
            if (IsFormatSupported(vk::Format::eR32G32B32A32Uint, flags)) {
                return vk::Format::eR32G32B32A32Uint;
            }
            break;
        case vk::Format::eR32G32B32Sint:
            if (IsFormatSupported(vk::Format::eR32G32B32A32Sint, flags)) {
                return vk::Format::eR32G32B32A32Sint;
            }
            break;
        default:
            break;
        }
    }
    return format;
}

} // namespace Vulkan
