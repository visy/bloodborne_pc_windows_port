// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include "bbport_toggles.h"
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <ranges>
#include "common/assert.h"
#include "video_core/renderer_vulkan/liverpool_to_vk.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_runtime.h"
#include "video_core/renderer_vulkan/vk_scheduler.h"
#include "video_core/texture_cache/blit_helper.h"
#include "video_core/texture_cache/image.h"
#include "video_core/texture_cache/reclaim_rounds.h"

#include <vk_mem_alloc.h>

namespace VideoCore {

using namespace Vulkan;

Common::IncrementalIdProvider<u64> Image::global_image_uid{};

static vk::ImageUsageFlags ImageUsageFlags(const Vulkan::Instance& instance,
                                           const ImageInfo& info) {
    vk::ImageUsageFlags usage = vk::ImageUsageFlagBits::eTransferSrc |
                                vk::ImageUsageFlagBits::eTransferDst |
                                vk::ImageUsageFlagBits::eSampled;
    if (!info.props.is_block) {
        if (info.props.is_depth) {
            usage |= vk::ImageUsageFlagBits::eDepthStencilAttachment;
        } else {
            usage |= vk::ImageUsageFlagBits::eColorAttachment;
            if (instance.IsAttachmentFeedbackLoopLayoutSupported()) {
                usage |= vk::ImageUsageFlagBits::eAttachmentFeedbackLoopEXT;
            }
            // Always create images with storage flag to avoid needing re-creation in case of e.g
            // compute clears This sacrifices a bit of performance but is less work. ExtendedUsage
            // flag is also used.
            usage |= vk::ImageUsageFlagBits::eStorage;
        }
    } else {
        // Similarly to above, we specify storage usage. This is typically not supported by
        // compressed formats, but may be used for uncompressed views. In order to satisfy this,
        // we will also specify the extended usage bit.
        usage |= vk::ImageUsageFlagBits::eStorage;
    }

    return usage;
}

static vk::ImageType ConvertImageType(AmdGpu::ImageType type) noexcept {
    switch (type) {
    case AmdGpu::ImageType::Color1D:
    case AmdGpu::ImageType::Color1DArray:
        return vk::ImageType::e1D;
    case AmdGpu::ImageType::Color2D:
    case AmdGpu::ImageType::Color2DMsaa:
    case AmdGpu::ImageType::Color2DArray:
        return vk::ImageType::e2D;
    case AmdGpu::ImageType::Color3D:
        return vk::ImageType::e3D;
    default:
        UNREACHABLE();
    }
}

static vk::FormatFeatureFlags2 FormatFeatureFlags(const vk::ImageUsageFlags usage_flags) {
    vk::FormatFeatureFlags2 feature_flags{};
    if (usage_flags & vk::ImageUsageFlagBits::eTransferSrc) {
        feature_flags |= vk::FormatFeatureFlagBits2::eTransferSrc;
    }
    if (usage_flags & vk::ImageUsageFlagBits::eTransferDst) {
        feature_flags |= vk::FormatFeatureFlagBits2::eTransferDst;
    }
    if (usage_flags & vk::ImageUsageFlagBits::eSampled) {
        feature_flags |= vk::FormatFeatureFlagBits2::eSampledImage;
    }
    if (usage_flags & vk::ImageUsageFlagBits::eColorAttachment) {
        feature_flags |= vk::FormatFeatureFlagBits2::eColorAttachment;
    }
    if (usage_flags & vk::ImageUsageFlagBits::eDepthStencilAttachment) {
        feature_flags |= vk::FormatFeatureFlagBits2::eDepthStencilAttachment;
    }
    // Note: StorageImage is intentionally ignored for now since it is always set, and can mess up
    // compatibility checks.
    return feature_flags;
}

UniqueImage::~UniqueImage() {
    if (image) {
        BbStats::vk_image_bytes.fetch_sub(size_bytes, std::memory_order_relaxed);
        vmaDestroyImage(allocator, image, allocation);
    }
}

void UniqueImage::Destroy() {
    if (image) {
        BbStats::vk_image_bytes.fetch_sub(size_bytes, std::memory_order_relaxed);
        vmaDestroyImage(allocator, image, allocation);
        image = vk::Image{};
        allocation = {};
    }
}

namespace {
// bbport: installed by the texture cache (SetImageOomHandler).
ImageOomHandler g_image_oom_handler = nullptr;
void* g_image_oom_userdata = nullptr;
} // namespace

void SetImageOomHandler(ImageOomHandler handler, void* userdata) {
    g_image_oom_userdata = userdata;
    g_image_oom_handler = handler;
}

bool ImageOomRetryEnabled() {
    static const bool on = [] {
        const char* env = std::getenv("BB_IMAGE_OOM_RETRY");
        return !(env && env[0] == '0');
    }();
    return on;
}

void UniqueImage::Create(const vk::ImageCreateInfo& image_ci) {
    // BB_IMAGE_CREATE_FAIL_EVERY=N (tests): every Nth image made here finds no memory the first
    // time, as on a full 4 GB card, so the reclaim below runs on any GPU.
    static const u32 fail_every = [] {
        const char* env = std::getenv("BB_IMAGE_CREATE_FAIL_EVERY");
        return env ? u32(std::strtoul(env, nullptr, 10)) : 0u;
    }();
    static std::atomic<u32> num_created{0};
    const bool forced = fail_every != 0 &&
                        (num_created.fetch_add(1, std::memory_order_relaxed) + 1) % fail_every == 0;
    if (!forced && TryCreate(image_ci)) {
        return;
    }
    // bbport: out of device memory past the driver's budget (a map change on a 4 GB card, an
    // upscaler target after a resolution change). Not the end of the game yet: unused textures
    // are released, round by round, and the image is tried again; host-visible memory is the
    // last resort. Ported by intent from Mrsuss60 32892b5a.
    vk::DeviceSize memory_size = 0;
    if (device) {
        const vk::DeviceImageMemoryRequirements query{.pCreateInfo = &image_ci};
        memory_size = device.getImageMemoryRequirements(query).memoryRequirements.size;
    }
    if (ImageOomRetryEnabled()) {
        u64 freed = 0;
        bool created = false;
        if (g_image_oom_handler != nullptr) {
            created = ReclaimAndRetry(
                u64(memory_size) * 2,
                [&](u64 want) { return g_image_oom_handler(g_image_oom_userdata, want); },
                [&] { return TryCreate(image_ci); }, freed);
        }
        const bool host = !created && TryCreateHostVisible(image_ci);
        std::printf("GPU: video memory full: %llu MiB of unused textures freed for a %ux%u image%s\n",
                    (unsigned long long)(freed >> 20), image_ci.extent.width, image_ci.extent.height,
                    created ? "" : host ? " (made in host-visible memory)" : ", not enough");
        std::fflush(stdout);
        if (created || host) {
            return;
        }
    }
    ASSERT_MSG(false, "Failed allocating image {}x{}x{} {} ({} bytes): {}", image_ci.extent.width,
               image_ci.extent.height, image_ci.extent.depth, vk::to_string(image_ci.format),
               static_cast<unsigned long long>(memory_size),
               vk::to_string(vk::Result::eErrorOutOfDeviceMemory));
}

bool UniqueImage::TryCreateHostVisible(const vk::ImageCreateInfo& image_ci) {
    if (!ImageOomRetryEnabled() || image) {
        return false;
    }
    this->image_ci = image_ci;
    const VkImageCreateInfo image_ci_unsafe = static_cast<VkImageCreateInfo>(image_ci);
    const VmaAllocationCreateInfo alloc_ci = {
        .flags = VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT,
        .usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST,
        .requiredFlags = 0,
        .preferredFlags = 0,
        .pool = VK_NULL_HANDLE,
        .pUserData = nullptr,
    };
    VkImage unsafe_image{};
    VmaAllocationInfo alloc_info{};
    const VkResult result = vmaCreateImage(allocator, &image_ci_unsafe, &alloc_ci, &unsafe_image,
                                           &allocation, &alloc_info);
    if (result != VK_SUCCESS) {
        // A discrete GPU cannot back an optimal image with host memory (FEATURE_NOT_PRESENT).
        allocation = {};
        return false;
    }
    image = vk::Image{unsafe_image};
    size_bytes = alloc_info.size;
    BbStats::vk_image_bytes.fetch_add(size_bytes, std::memory_order_relaxed);
    return true;
}

bool UniqueImage::TryCreate(const vk::ImageCreateInfo& image_ci, bool over_budget_ok) {
    this->image_ci = image_ci;
    ASSERT(!image);
    // bbport: images of BB_VMA_DEDICATED_MB (4) or more get memory of their own, given back to
    // the driver when they are freed. In shared VMA blocks the texture collector's evictions left
    // holes (~0.9 GB on an RX 7800 XT) that a block only returns once wholly empty.
    static const vk::DeviceSize dedicated_from = [] {
        const char* env = std::getenv("BB_VMA_DEDICATED_MB");
        return vk::DeviceSize(env ? std::strtoull(env, nullptr, 10) : 4) << 20;
    }();
    VmaAllocationCreateFlags dedicated = 0;
    if (device && dedicated_from != 0) {
        const vk::DeviceImageMemoryRequirements query{.pCreateInfo = &image_ci};
        if (device.getImageMemoryRequirements(query).memoryRequirements.size >= dedicated_from) {
            dedicated = VMA_ALLOCATION_CREATE_DEDICATED_MEMORY_BIT;
        }
    }
    const VmaAllocationCreateInfo alloc_ci = {
        .flags = VMA_ALLOCATION_CREATE_WITHIN_BUDGET_BIT | dedicated,
        .usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE,
        .requiredFlags = 0,
        .preferredFlags = 0,
        .pool = VK_NULL_HANDLE,
        .pUserData = nullptr,
    };

    const VkImageCreateInfo image_ci_unsafe = static_cast<VkImageCreateInfo>(image_ci);
    VkImage unsafe_image{};
    VmaAllocationInfo alloc_info{};
    // bbport BB_VRAM_VMA_BUDGET_MB=N (tests): the first try finds no memory once the allocator's device-local
    // allocations reach N MiB, as when the driver's budget is full (the card's real budget is never
    // reached on the test PC), so the full-budget paths below run.
    static const u64 test_budget = [] {
        const char* env = std::getenv("BB_VRAM_VMA_BUDGET_MB");
        return (env && *env ? std::strtoull(env, nullptr, 10) : 0ull) << 20;
    }();
    u64 vma_blocks = 0, vma_used = 0;
    if (test_budget != 0) {
        Vulkan::VmaDeviceUsage(vma_blocks, vma_used);
    }
    VkResult result =
        test_budget != 0 && vma_used >= test_budget
            ? VK_ERROR_OUT_OF_DEVICE_MEMORY
            : vmaCreateImage(allocator, &image_ci_unsafe, &alloc_ci, &unsafe_image, &allocation,
                             &alloc_info);
    if (result == VK_ERROR_OUT_OF_DEVICE_MEMORY && !over_budget_ok) {
        // bbport vram083: the budget is full: unused textures go first (TextureCache::InsertImage),
        // before the driver is left to keep this image in system memory (read over PCIe).
        allocation = {};
        return false;
    }
    if (result == VK_ERROR_OUT_OF_DEVICE_MEMORY) {
        // bbport: VRAM full (6 GB cards, high resolutions). Past the budget the driver keeps the
        // image in system memory, which is slower but no crash (from Supermedo/bloodborne_pc
        // 44e7644).
        Vulkan::NoteOverBudget("image");
        VmaAllocationCreateInfo over_budget = alloc_ci;
        over_budget.flags &= ~VMA_ALLOCATION_CREATE_WITHIN_BUDGET_BIT;
        result = vmaCreateImage(allocator, &image_ci_unsafe, &over_budget, &unsafe_image,
                                &allocation, &alloc_info);
    }
    // bbport: out of memory past the budget too (AMD keeps render targets in VRAM only, so a
    // 4 GB card has no system memory to fall back on): the caller frees unused textures and
    // tries again (from Supermedo/bloodborne_pc 5f56ed6a).
    if (result == VK_ERROR_OUT_OF_DEVICE_MEMORY) {
        allocation = {};
        return false;
    }
    ASSERT_MSG(result == VK_SUCCESS, "Failed allocating image with error {}",
               vk::to_string(vk::Result{result}));
    image = vk::Image{unsafe_image};
    size_bytes = alloc_info.size;
    BbStats::vk_image_bytes.fetch_add(size_bytes, std::memory_order_relaxed);
    return true;
}

Image::Image(const Vulkan::Instance& instance, Vulkan::Runtime& runtime_,
             Common::SlotVector<ImageView>& slot_image_views_, const ImageInfo& info_)
    : guest_begin{info_.guest_address}, guest_end{info_.guest_address + info_.guest_size},
      info{info_}, guest_info{info_}, runtime{&runtime_}, slot_image_views{&slot_image_views_} {
    BbStats::Timer timer{BbStats::t_image_create};
    if (info.pixel_format == vk::Format::eUndefined) {
        return;
    }

    image_uid = global_image_uid.Next();
    mip_hashes.resize(info.resources.levels);
    vk::ImageCreateFlags flags{vk::ImageCreateFlagBits::eMutableFormat |
                               vk::ImageCreateFlagBits::eExtendedUsage};
    if (info.props.is_volume) {
        flags |= vk::ImageCreateFlagBits::e2DArrayCompatible;
        if (instance.Is2dViewOf3dSupported()) {
            flags |= vk::ImageCreateFlagBits::e2DViewCompatibleEXT;
        }
    }
    if (info.props.is_block && instance.IsBlockTexelViewSupported()) {
        flags |= vk::ImageCreateFlagBits::eBlockTexelViewCompatible;
    }

    usage_flags = ImageUsageFlags(instance, info);
    format_features = FormatFeatureFlags(usage_flags);
    if (info.props.is_depth) {
        aspect_mask = vk::ImageAspectFlagBits::eDepth;
        if (info.props.has_stencil) {
            aspect_mask |= vk::ImageAspectFlagBits::eStencil;
        }
    }

    constexpr auto tiling = vk::ImageTiling::eOptimal;
    const auto supported_format = instance.GetSupportedFormat(info.pixel_format, format_features);
    vk::PhysicalDeviceImageFormatInfo2 format_info{
        .format = supported_format,
        .type = ConvertImageType(info.type),
        .tiling = tiling,
        .usage = usage_flags,
        .flags = flags,
    };
    auto image_format_properties =
        instance.GetPhysicalDevice().getImageFormatProperties2(format_info);
    // Mrsuss60/bloodborne_pc_windows_port f8f450b1 (#174): a driver that rejects STORAGE usage on a
    // compressed format (BC6H) gets the image without it, not a creation failure.
    if (image_format_properties.result == vk::Result::eErrorFormatNotSupported &&
        (usage_flags & vk::ImageUsageFlagBits::eStorage)) {
        auto fallback_info = format_info;
        fallback_info.usage &= ~vk::ImageUsageFlagBits::eStorage;
        const auto fallback = instance.GetPhysicalDevice().getImageFormatProperties2(fallback_info);
        if (fallback.result == vk::Result::eSuccess) {
            usage_flags = fallback_info.usage;
            format_info = fallback_info;
            image_format_properties = fallback;
        }
    }
    if (image_format_properties.result == vk::Result::eErrorFormatNotSupported) {
        LOG_ERROR(Render_Vulkan, "image format {} type {} is not supported (flags {}, usage {})",
                  vk::to_string(supported_format), vk::to_string(format_info.type),
                  vk::to_string(format_info.flags), vk::to_string(format_info.usage));
    }
    supported_samples = image_format_properties.result == vk::Result::eSuccess
                            ? image_format_properties.value.imageFormatProperties.sampleCounts
                            : vk::SampleCountFlagBits::e1;

    const vk::ImageCreateInfo image_ci = {
        .flags = flags,
        .imageType = ConvertImageType(info.type),
        .format = supported_format,
        .extent{
            .width = info.size.width,
            .height = info.size.height,
            .depth = info.size.depth,
        },
        .mipLevels = static_cast<u32>(info.resources.levels),
        .arrayLayers = static_cast<u32>(info.resources.layers),
        .samples = LiverpoolToVK::NumSamples(info.num_samples, supported_samples),
        .tiling = tiling,
        .usage = usage_flags,
        .initialLayout = vk::ImageLayout::eUndefined,
    };

    backing = &backing_images.emplace_back();
    backing->num_samples = info.num_samples;
    backing->image = UniqueImage{instance.GetDevice(), instance.GetAllocator()};
    // bbport: BB_IMAGE_FAIL_EVERY=N (tests): every Nth image finds no memory once, as on a full
    // 4 GB card, so TextureCache::InsertImage's freeing runs on any GPU.
    static const u32 fail_every = [] {
        const char* env = std::getenv("BB_IMAGE_FAIL_EVERY");
        return env ? u32(std::strtoul(env, nullptr, 10)) : 0u;
    }();
    static std::atomic<u32> num_created{0};
    if (fail_every != 0 &&
        (num_created.fetch_add(1, std::memory_order_relaxed) + 1) % fail_every == 0) {
        backing->image.image_ci = image_ci;
        allocation_failed = true;
        return;
    }
    // vram083: on a discrete card the first try stays within the driver's budget; a failure frees
    // unused textures first (BB_VRAM_RECLAIM=0 off: the driver's system-memory spill at once).
    static const bool reclaim_first = [] {
        const char* env = std::getenv("BB_VRAM_RECLAIM");
        return !(env && env[0] == '0');
    }();
    const bool within_budget = reclaim_first && !instance.IsIntegrated();
    if (!backing->image.TryCreate(image_ci, !within_budget)) {
        allocation_failed = true; // TextureCache::InsertImage frees memory and retries
        allocation_over_budget = within_budget;
        return;
    }

    Vulkan::SetObjectName(instance.GetDevice(), GetImage(),
                          "Image {}x{}x{} {} {} {:#x}:{:#x} L:{} M:{} S:{}", info.size.width,
                          info.size.height, info.size.depth, AmdGpu::NameOf(info.tile_mode),
                          vk::to_string(info.pixel_format), info.guest_address, info.guest_size,
                          info.resources.layers, info.resources.levels, info.num_samples);
}

Image::~Image() = default;

bool Image::RetryAllocationHostVisible() {
    if (!backing->image.TryCreateHostVisible(backing->image.image_ci)) {
        return false;
    }
    allocation_failed = false;
    allocation_over_budget = false;
    return true;
}

bool Image::RetryAllocation(bool over_budget_ok) {
    if (!backing->image.TryCreate(backing->image.image_ci, over_budget_ok)) {
        return false;
    }
    allocation_failed = false;
    allocation_over_budget = false;
    return true;
}

ImageView& Image::FindView(const ImageViewInfo& view_info, bool ensure_guest_samples) {
    if (ensure_guest_samples && backing->num_samples > 1 != info.num_samples > 1) {
        runtime->SetBackingSamples(this, info.num_samples);
    }
    const auto& view_infos = backing->image_view_infos;
    if (backing->last_view < view_infos.size() && view_infos[backing->last_view] == view_info) {
        return (*slot_image_views)[backing->image_view_ids[backing->last_view]];
    }
    const auto it = std::ranges::find(view_infos, view_info);
    if (it != view_infos.end()) {
        backing->last_view = static_cast<u32>(std::distance(view_infos.begin(), it));
        const auto view_id = backing->image_view_ids[backing->last_view];
        return (*slot_image_views)[view_id];
    }
    const auto view_id = slot_image_views->insert(runtime->GetInstance(), view_info, *this);
    backing->image_view_infos.emplace_back(view_info);
    backing->image_view_ids.emplace_back(view_id);
    return (*slot_image_views)[view_id];
}

void Image::GetBarriers(Barriers& barriers, vk::ImageLayout dst_layout, vk::AccessFlags2 dst_mask,
                        vk::PipelineStageFlags2 dst_stage,
                        std::optional<SubresourceRange> subres_range) {
    auto& last_state = backing->state;
    auto& subresource_states = backing->subresource_states;
    // Ported from Nightwatch d9a81bd (texture quality crash): a reduced image (info.skip_levels) never
    // takes a range past its own levels; a range of the whole texture's levels failed the
    // subresource assertion below (GPU stop at the first bind of a reduced texture). Modified from
    // Nightwatch's Lantern Engine by Awaken (https://github.com/Awakenchan/LanternEngine), GPL-2.0-or-later
    // as this file. BB_TEXTURE_RANGE_CLAMP=0 restores the old behaviour.
    static const bool clamp_reduced_range = [] {
        const char* v = std::getenv("BB_TEXTURE_RANGE_CLAMP");
        return !(v && std::strcmp(v, "0") == 0);
    }();
    if (clamp_reduced_range && subres_range && info.skip_levels != 0) {
        auto& range = *subres_range;
        const u32 levels = info.resources.levels;
        range.base.level = std::min(range.base.level, levels - 1);
        range.extent.levels = std::clamp(range.extent.levels, 1u, levels - range.base.level);
        const u32 layers = info.resources.layers;
        range.base.layer = std::min(range.base.layer, layers - 1);
        range.extent.layers = std::clamp(range.extent.layers, 1u, layers - range.base.layer);
    }

    const bool needs_partial_transition =
        subres_range &&
        (subres_range->base != SubresourceBase{} || subres_range->extent != info.resources);
    const bool partially_transited = !subresource_states.empty();

    if (needs_partial_transition || partially_transited) {
        if (!partially_transited) {
            subresource_states.resize(info.resources.levels * info.resources.layers);
            std::fill(subresource_states.begin(), subresource_states.end(), last_state);
        }

        // In case of partial transition, we need to change the specified subresources only.
        // Otherwise all subresources need to be set to the same state so we can use a full
        // resource transition for the next time.
        const auto mips =
            needs_partial_transition
                ? std::ranges::views::iota(subres_range->base.level,
                                           subres_range->base.level + subres_range->extent.levels)
                : std::views::iota(0u, info.resources.levels);
        const auto layers =
            needs_partial_transition
                ? std::ranges::views::iota(subres_range->base.layer,
                                           subres_range->base.layer + subres_range->extent.layers)
                : std::views::iota(0u, info.resources.layers);

        for (u32 mip : mips) {
            for (u32 layer : layers) {
                // NOTE: these loops may produce a lot of small barriers.
                // If this becomes a problem, we can optimize it by merging adjacent barriers.
                const auto subres_idx = mip * info.resources.layers + layer;
                // bbport: a range past the image's own mips or layers (a view of more than the
                // cached image has) stopped the engine here. Those subresources do not exist:
                // nothing to transition, logged a few times. From Nightwatch 76545f3 (engine based
                // on "Lantern Engine by Awaken (https://github.com/Awakenchan/LanternEngine)",
                // GPL-3 with section 7 terms; modified here: kill switch BB_IMAGE_BARRIER_SKIP=0
                // keeps the old ASSERT).
                if (mip >= info.resources.levels || layer >= info.resources.layers ||
                    subres_idx >= subresource_states.size()) {
                    static const bool skip_on = []() {
                        const char* e = std::getenv("BB_IMAGE_BARRIER_SKIP");
                        return !(e && e[0] == '0');
                    }();
                    if (skip_on) {
                        static std::atomic<u32> said{0};
                        if (said.fetch_add(1, std::memory_order_relaxed) < 4) {
                            std::printf("Texture cache: a transition of mip %u layer %u of an image "
                                        "with %u mips and %u layers was left out\n",
                                        mip, layer, info.resources.levels, info.resources.layers);
                        }
                        continue;
                    }
                }
                ASSERT(subres_idx < subresource_states.size());
                auto& state = subresource_states[subres_idx];

                constexpr auto write_flags = vk::AccessFlagBits2::eTransferWrite |
                                             vk::AccessFlagBits2::eShaderWrite |
                                             vk::AccessFlagBits2::eMemoryWrite;
                const bool is_write = static_cast<bool>(state.access_mask & write_flags);
                if (state.layout != dst_layout || state.access_mask != dst_mask || is_write) {
                    barriers.emplace_back(vk::ImageMemoryBarrier2{
                        .srcStageMask = state.pl_stage,
                        .srcAccessMask = state.access_mask,
                        .dstStageMask = dst_stage,
                        .dstAccessMask = dst_mask,
                        .oldLayout = state.layout,
                        .newLayout = dst_layout,
                        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                        .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                        .image = GetImage(),
                        .subresourceRange{
                            .aspectMask = aspect_mask,
                            .baseMipLevel = mip,
                            .levelCount = 1,
                            .baseArrayLayer = layer,
                            .layerCount = 1,
                        },
                    });
                    state.layout = dst_layout;
                    state.access_mask = dst_mask;
                    state.pl_stage = dst_stage;
                }
            }
        }

        if (!needs_partial_transition) {
            subresource_states.clear();
        }
    } else { // Full resource transition
        constexpr auto write_flags = vk::AccessFlagBits2::eTransferWrite |
                                     vk::AccessFlagBits2::eShaderWrite |
                                     vk::AccessFlagBits2::eMemoryWrite;
        const bool is_write = static_cast<bool>(last_state.access_mask & write_flags);
        if (last_state.layout == dst_layout && last_state.access_mask == dst_mask && !is_write) {
            return;
        }

        barriers.emplace_back(vk::ImageMemoryBarrier2{
            .srcStageMask = last_state.pl_stage,
            .srcAccessMask = last_state.access_mask,
            .dstStageMask = dst_stage,
            .dstAccessMask = dst_mask,
            .oldLayout = last_state.layout,
            .newLayout = dst_layout,
            .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
            .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
            .image = GetImage(),
            .subresourceRange{
                .aspectMask = aspect_mask,
                .baseMipLevel = 0,
                .levelCount = VK_REMAINING_MIP_LEVELS,
                .baseArrayLayer = 0,
                .layerCount = VK_REMAINING_ARRAY_LAYERS,
            },
        });
    }

    last_state.layout = dst_layout;
    last_state.access_mask = dst_mask;
    last_state.pl_stage = dst_stage;
}

} // namespace VideoCore
