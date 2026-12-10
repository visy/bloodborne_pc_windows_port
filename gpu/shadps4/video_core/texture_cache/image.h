// SPDX-FileCopyrightText: Copyright 2024 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "common/enum.h"
#include "common/incremental_id.h"
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"
#include "video_core/texture_cache/host_compatibility.h"
#include "video_core/texture_cache/image_info.h"
#include "video_core/texture_cache/image_view.h"

#include <deque>
#include <optional>
#include <boost/container/small_vector.hpp>
#include <boost/container/static_vector.hpp>

namespace Vulkan {
class Instance;
class Runtime;
} // namespace Vulkan

VK_DEFINE_HANDLE(VmaAllocation)
VK_DEFINE_HANDLE(VmaAllocator)

namespace VideoCore {

enum ImageFlagBits : u32 {
    Empty = 0,
    MaybeCpuDirty = 1 << 0, ///< The page this image is in was touched before the image address
    CpuDirty = 1 << 1,      ///< Contents have been modified from the CPU
    GpuDirty = 1 << 2, ///< Contents have been modified from the GPU (valid data in buffer cache)
    Dirty = MaybeCpuDirty | CpuDirty | GpuDirty,
    GpuModified = 1 << 3, ///< Contents have been modified from the GPU
    MaybeGpuDirty = 1 << 4, ///< A GPU write into the buffer cache may have changed its memory
    Registered = 1 << 6,  ///< True when the image is registered
    Picked = 1 << 7,      ///< Temporary flag to mark the image as picked
};
DECLARE_ENUM_FLAG_OPERATORS(ImageFlagBits)

/// bbport: asks the texture cache for device memory when an image allocation runs out of it
/// (UniqueImage::Create): releases unused images, returns the bytes freed. Installed by the
/// TextureCache. BB_IMAGE_OOM_RETRY=0: no reclaim and no host-visible last resort (as before).
/// Ported by intent from Mrsuss60/bloodborne_pc_windows_port 32892b5a (GPL-2.0-or-later), fitted
/// to bbport's reclaim rounds (reclaim_rounds.h, Supermedo 5f56ed6a).
using ImageOomHandler = u64 (*)(void* userdata, u64 bytes);
void SetImageOomHandler(ImageOomHandler handler, void* userdata);
bool ImageOomRetryEnabled();

struct UniqueImage {
    explicit UniqueImage() = default;
    explicit UniqueImage(vk::Device device, VmaAllocator allocator)
        : device{device}, allocator{allocator} {}
    ~UniqueImage();

    UniqueImage(const UniqueImage&) = delete;
    UniqueImage& operator=(const UniqueImage&) = delete;

    UniqueImage(UniqueImage&& other)
        : allocator{std::exchange(other.allocator, VK_NULL_HANDLE)},
          allocation{std::exchange(other.allocation, VK_NULL_HANDLE)},
          image{std::exchange(other.image, VK_NULL_HANDLE)}, image_ci{std::move(other.image_ci)},
          size_bytes{std::exchange(other.size_bytes, 0)} {}
    UniqueImage& operator=(UniqueImage&& other) {
        if (this == &other) return *this;
        Destroy();
        device = other.device;
        image = std::exchange(other.image, VK_NULL_HANDLE);
        allocator = std::exchange(other.allocator, VK_NULL_HANDLE);
        allocation = std::exchange(other.allocation, VK_NULL_HANDLE);
        image_ci = std::move(other.image_ci);
        size_bytes = std::exchange(other.size_bytes, 0);
        return *this;
    }

    void Create(const vk::ImageCreateInfo& image_ci);
    /// bbport: as Create, but false where the GPU has no memory left for the image (the
    /// texture cache frees unused images and tries again).
    /// over_budget_ok false: no memory within the driver's budget is a failure too, where the
    /// driver would keep the image in system memory (the caller frees textures and tries again,
    /// then accepts over-budget memory).
    bool TryCreate(const vk::ImageCreateInfo& image_ci, bool over_budget_ok = true);
    /// bbport: the last resort once nothing can be freed: host-visible memory (integrated GPUs
    /// expose it for optimal images; a discrete GPU says no and this is false). BB_IMAGE_OOM_RETRY=0: false.
    bool TryCreateHostVisible(const vk::ImageCreateInfo& image_ci);

    void Destroy();

    operator vk::Image() const {
        return image;
    }

    operator bool() const {
        return image;
    }

public:
    vk::Device device{};
    VmaAllocator allocator{};
    VmaAllocation allocation{};
    vk::Image image{};
    vk::ImageCreateInfo image_ci{};
    vk::DeviceSize size_bytes{};
};

struct Image {
    explicit Image(const Vulkan::Instance& instance, Vulkan::Runtime& runtime,
                   Common::SlotVector<ImageView>& slot_image_views, const ImageInfo& info);
    ~Image();

    Image(const Image&) = delete;
    Image& operator=(const Image&) = delete;

    Image(Image&&) = default;
    Image& operator=(Image&&) = default;

    bool Overlaps(VAddr overlap_cpu_addr, size_t overlap_size) const noexcept {
        const VAddr overlap_end = overlap_cpu_addr + overlap_size;
        const auto image_addr = info.guest_address;
        const auto image_end = info.guest_address + info.guest_size;
        return image_addr < overlap_end && overlap_cpu_addr < image_end;
    }

    vk::Image GetImage() const {
        return backing->image.image;
    }

    vk::DeviceSize GetHostImageSize() const {
        return backing->image.size_bytes;
    }

    bool IsTracked() {
        return track_addr != 0 && track_addr_end != 0;
    }

    /// The GPU holds newer contents than guest memory (6b2cc0e0 / shadPS4 699009c9).
    bool HasGpuValidData() const {
        return True(flags & ImageFlagBits::GpuModified) && False(flags & ImageFlagBits::Dirty);
    }

    /// Fit for a write-back to guest memory (Mrsuss60 d81d63be, shadPS4 GC part 2): single sample,
    /// no stencil plane, and a host format that reads back as the guest's.
    bool CanBeDownloaded() const {
        return HasGpuValidData() && info.num_samples == 1 && !info.props.has_stencil && backing &&
               IsVulkanFormatCompatible(info.pixel_format, backing->image.image_ci.format);
    }

    bool SafeToDownload() const {
        return True(flags & ImageFlagBits::GpuModified) && False(flags & (ImageFlagBits::Dirty));
    }

    void AssociateDepth(ImageId depth_image_id, u64 depth_image_uid) {
        depth_id = depth_image_id;
        depth_uid = depth_image_uid;
    }

    void DisassociateDepth() {
        depth_id = {};
        depth_uid = {};
    }

    ImageView& FindView(const ImageViewInfo& view_info, bool ensure_guest_samples = true);

    /// bbport: creates the Vulkan image again after allocation_failed; false while no memory.
    bool RetryAllocation(bool over_budget_ok = true);
    /// bbport: as RetryAllocation, in host-visible memory (see UniqueImage::TryCreateHostVisible).
    bool RetryAllocationHostVisible();
    /// bbport: the image was not made because the card's budget is full (see TryCreate).
    bool allocation_over_budget = false;

    using Barriers = boost::container::small_vector<vk::ImageMemoryBarrier2, 32>;
    void GetBarriers(Barriers& out_barriers, vk::ImageLayout dst_layout, vk::AccessFlags2 dst_mask,
                     vk::PipelineStageFlags2 dst_stage,
                     std::optional<SubresourceRange> subres_range = {});

public:
    struct BackingImage;
    // bbport: fields every binding of the image reads, together ahead of the large ImageInfo
    // (they were spread over several cache lines: one miss each per texture per draw).
    ImageFlagBits flags = ImageFlagBits::Dirty;
    struct {
        u32 is_bound : 1;
        u32 is_target : 1;
        u32 needs_rebind : 1;
        u32 force_general : 1;
    } binding{};
    struct {
        u32 texture : 1;
        u32 storage : 1;
        u32 render_target : 1;
        u32 depth_target : 1;
        u32 vo_surface : 1;
    } usage{};
    bool scene_proxy = false; ///< bbport: SceneTargets holds a reduced-size proxy of it
    /// bbport: no GPU memory for the image when it was created (RetryAllocation).
    bool allocation_failed = false;
    // bbport button prompts (vk_button_prompts.h; from deadinside28/bloodborne_pc 72e5c8ce):
    u8 prompt_icon = 0;    ///< one of the game's key guide icons (BbPrompts::IconOf + 1)
    u8 prompt_atlas = 0;   ///< one of the HUD's icon atlases (BbPrompts::AtlasOf + 1)
    u32 prompt_upload = 0; ///< the upload that gave it its bytes (ButtonPrompts::Atlas)
    /// Its memory may hold one of the key guide icons (32x32, one level, block-compressed): the
    /// bytes are checked at each bind until they are one (a copy the GPU made is never uploaded).
    bool MaybePromptIcon() const {
        return prompt_icon == 0 && info.size.width == 32 && info.size.height == 32 &&
               info.resources.levels == 1 && info.resources.layers == 1 && info.props.is_block &&
               info.guest_size >= 1024;
    }
    /// bbport: part of the game's half-resolution effect chain (volumetric_resolution.h)
    bool volumetric = false;
    VAddr track_addr = 0;
    VAddr track_addr_end = 0;
    VAddr guest_begin = 0; ///< info.guest_address
    VAddr guest_end = 0;   ///< info.guest_address + info.guest_size
    BackingImage* backing{};
    /// bbport: gc tick of the last LRU touch; skips the LRU list (a cache miss) when current.
    mutable u64 lru_touched_tick = ~0ULL;
    u64 tick_accessed_last{};
    /// bbport collector verification: the hash of the guest memory under the image when the buffer
    /// cache was written over it (gpu_hash), and of its untracked first / last page (0: none).
    u64 gpu_hash{};
    u64 head_hash{};
    u64 tail_hash{};
    /// bbport: scheduler tick of the last binding that lets the GPU write it (render or depth target,
    /// storage image); 0 never.
    u64 gpu_write_tick{};
    ImageId depth_id{};
    u64 depth_uid{};
    u64 image_uid{};

    ImageInfo info;
    ImageInfo guest_info;
    Vulkan::Runtime* runtime;
    Common::SlotVector<ImageView>* slot_image_views;
    vk::ImageAspectFlags aspect_mask = vk::ImageAspectFlagBits::eColor;
    vk::SampleCountFlags supported_samples = vk::SampleCountFlagBits::e1;

    vk::ImageUsageFlags usage_flags;
    vk::FormatFeatureFlags2 format_features;
    struct State {
        vk::PipelineStageFlags2 pl_stage = vk::PipelineStageFlagBits2::eAllCommands;
        vk::AccessFlags2 access_mask = vk::AccessFlagBits2::eNone;
        vk::ImageLayout layout = vk::ImageLayout::eUndefined;
    };
    struct BackingImage {
        UniqueImage image;
        State state;
        std::vector<State> subresource_states;
        boost::container::small_vector<ImageViewInfo, 4> image_view_infos;
        boost::container::small_vector<ImageViewId, 4> image_view_ids;
        u32 last_view = 0; ///< bbport: index of the view FindView returned last
        u32 num_samples;
    };
    std::deque<BackingImage> backing_images;
    boost::container::static_vector<u64, 16> mip_hashes{};
    u64 lru_id{};
    u64 hash{};

private:
    static Common::IncrementalIdProvider<u64> global_image_uid;
};

} // namespace VideoCore
