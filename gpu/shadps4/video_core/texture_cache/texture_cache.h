// SPDX-FileCopyrightText: Copyright 2025 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <string>
#include <atomic>
#include <chrono>
#include "bbport_toggles.h"

#include <condition_variable>
#include <mutex>
#include <thread>
#include <unordered_set>
#include <boost/container/small_vector.hpp>
#include <queue>
#include <span>
#include <vector>
#include <tsl/robin_map.h>

#include "common/lru_cache.h"
#include "common/slot_vector.h"
#include "shader_recompiler/resource.h"
#include "video_core/multi_level_page_table.h"
#include "video_core/renderer_vulkan/vk_staging_buffer_pool.h"
#include "video_core/texture_cache/blit_helper.h"
#include "video_core/texture_cache/image.h"
#include "video_core/texture_cache/gc_policy.h"
#include "video_core/texture_cache/image_view.h"
#include "video_core/texture_cache/sampler.h"
#include "video_core/texture_cache/tile_manager.h"

namespace AmdGpu {
struct Liverpool;
}

namespace Vulkan {
class Runtime;
}

namespace VideoCore {

class BufferCache;
class PageManager;

class TextureCache {
    // Default values for garbage collection
    static constexpr s64 DEFAULT_PRESSURE_GC_MEMORY = 1_GB + 512_MB;
    static constexpr s64 DEFAULT_CRITICAL_GC_MEMORY = 3_GB;
    static constexpr s64 TARGET_GC_THRESHOLD = 8_GB;

    using ImageIds = boost::container::small_vector<ImageId, 16>;

    struct Traits {
        using Entry = ImageIds;
        static constexpr size_t AddressSpaceBits = 40;
        static constexpr size_t FirstLevelBits = 10;
        static constexpr size_t PageBits = 20;
    };
    using PageTable = MultiLevelPageTable<Traits>;

public:
    using BindingType = VideoCore::BindingType;

    struct ImageDesc {
        ImageInfo info;
        ImageViewInfo view_info;
        BindingType type{BindingType::Texture};

        ImageDesc() = default;
        ImageDesc(const AmdGpu::Image& image, const Shader::ImageResource& desc)
            : info{image, desc}, view_info{image, desc},
              type{desc.is_written ? BindingType::Storage : BindingType::Texture} {}
        ImageDesc(const AmdGpu::ColorBuffer& buffer, AmdGpu::CbDbExtent hint)
            : info{buffer, hint}, view_info{buffer}, type{BindingType::RenderTarget} {}
        ImageDesc(const AmdGpu::DepthBuffer& buffer, AmdGpu::DepthView view,
                  AmdGpu::DepthControl ctl, VAddr htile_address, AmdGpu::CbDbExtent hint,
                  bool write_buffer = false)
            : info{buffer, view.NumSlices(), htile_address, hint, write_buffer},
              view_info{buffer, view, ctl}, type{BindingType::DepthTarget} {}
        ImageDesc(const Libraries::VideoOut::BufferAttributeGroup& group, VAddr cpu_address)
            : info{group, cpu_address}, type{BindingType::VideoOut} {}
    };

public:
    TextureCache(const Vulkan::Instance& instance, Vulkan::Scheduler& scheduler,
                 Vulkan::Runtime& runtime, AmdGpu::Liverpool* liverpool, BufferCache& buffer_cache,
                 PageManager& tracker);
    ~TextureCache();

    /// bbport (diagnostics): the images over [addr, addr + size), described briefly.
    std::string DescribeImagesIn(VAddr addr, u64 size);

    /// bbport: changes whenever an image is registered or unregistered.
    [[nodiscard]] u64 RegistryGeneration() const noexcept {
        return registry_generation.load(std::memory_order_acquire);
    }

    /// bbport: FindImage's access tick for an image found by a memoized lookup. The LRU touch
    /// FindImage also does happens in UpdateImage (FindTexture), which every binding reaches.
    void MarkFound(ImageId image_id) {
        slot_images[image_id].tick_accessed_last = scheduler.CurrentTick();
    }

    TileManager& GetTileManager() noexcept {
        return tile_manager;
    }

    /// Invalidates any image in the logical page range.
    void InvalidateMemory(VAddr addr, size_t size);

    /// Marks an image as dirty if it exists at the provided address.
    void InvalidateMemoryFromGPU(VAddr address, size_t max_size);

    /// Marks the images with GPU-written contents inside the provided range as maybe GPU dirty
    /// (the buffer cache was written over them), noting a hash of their guest memory.
    void MarkAsMaybeGpuDirty(VAddr addr, size_t size);

    /// Evicts any images that overlap the unmapped range.
    void UnmapMemory(VAddr cpu_addr, size_t size);

    /// Schedules a copy of pending images for download back to CPU memory.
    void ProcessDownloadImages();

    /// Retrieves the image handle of the image with the provided attributes.
    [[nodiscard]] ImageId FindImage(ImageDesc& desc, bool exact_fmt = false);

    /// Adjusts view mip levels when the image has reduced texture quality (skipped top mips).
    void AdjustView(const Image& image, ImageViewInfo& view);

    /// Retrieves image whose address matches provided
    [[nodiscard]] ImageId FindImageFromRange(VAddr address, size_t size, bool ensure_valid = true);
    [[nodiscard]] ImageId FindImageLayer(VAddr address, size_t size, u32& layer);

    /// bbport: a FindView result remembered by the caller for the same image and view info.
    struct ViewMemo {
        ImageId image_id{};
        u64 image_uid = 0; ///< a freed image's slot is reused: the uid tells them apart
        const void* backing = nullptr;
        ImageViewId view_id{};
    };

    /// Retrieves an image view with the properties of the specified image id.
    /// `refresh` false: an image found out of date is used as is (the texture binding helper
    /// checked it beforehand; only a guest write racing with the draw can make it so).
    [[nodiscard]] ImageView& FindTexture(ImageId image_id, const ImageDesc& desc,
                                         ViewMemo* memo = nullptr, bool refresh = true);

    /// Retrieves the render target with specified properties
    [[nodiscard]] ImageView& FindRenderTarget(ImageId image_id, const ImageDesc& desc);

    /// Retrieves the depth target with specified properties
    [[nodiscard]] ImageView& FindDepthTarget(ImageId image_id, const ImageDesc& desc);

    /// bbport: whether UpdateImage has nothing to do for this image (its fast path).
    [[nodiscard]] bool IsUpToDate(ImageId image_id) const {
        const Image& image = slot_images[image_id];
        const u32 flags = std::atomic_ref<const u32>(reinterpret_cast<const u32&>(image.flags))
                              .load(std::memory_order_acquire);
        constexpr u32 Dirty = static_cast<u32>(ImageFlagBits::Dirty);
        constexpr u32 Registered = static_cast<u32>(ImageFlagBits::Registered);
        return (flags & (Dirty | Registered)) == Registered &&
               image.track_addr == image.guest_begin && image.track_addr_end == image.guest_end &&
               image.lru_touched_tick == gc_tick;
    }

    /// Updates image contents if it was modified by CPU.
    void UpdateImage(ImageId image_id) {
        // bbport: a clean image already tracked and touched in this GC period needs nothing.
        // Every texture binding comes here; the mutex (shared with the fault handlers of the
        // guest threads) was ~3% of the GPU thread. Flags are read atomically: an invalidation
        // racing with this check races the same way with the locked path.
        if (!BbToggle::Disabled(BbToggle::UpdateImageFastPath)) {
            const Image& image = slot_images[image_id];
            const u32 flags = std::atomic_ref<const u32>(reinterpret_cast<const u32&>(image.flags))
                                  .load(std::memory_order_acquire);
            constexpr u32 Dirty = static_cast<u32>(ImageFlagBits::Dirty);
            constexpr u32 Registered = static_cast<u32>(ImageFlagBits::Registered);
            if ((flags & (Dirty | Registered)) == Registered &&
                image.track_addr == image.guest_begin && image.track_addr_end == image.guest_end &&
                image.lru_touched_tick == gc_tick) {
                return;
            }
        }
        std::scoped_lock lock{mutex};
        Image& image = slot_images[image_id];
        TrackImage(image_id);
        WatchImage(image, "update image (slow path)");
        TouchImage(image);
        RefreshImage(image);
    }

    /// bbport hitch082b: the images of the list no page of which is tracked yet (new ones: the
    /// textures of one draw, a batch of pre-registered ones) are tracked together, their page
    /// protections set in one pass over their sorted, joined page runs
    /// (PageManager::BeginTrapBatch): neighbouring textures (a texture file's are loaded one
    /// after another) share one protection change instead of one each. Nothing is read or
    /// uploaded here: UpdateImage does that afterwards, as before. Opt-in (BB_PROTECT_BATCH=1;
    /// no measured gain, see TrackBatching): without it UpdateImage tracks each image by itself.
    void TrackImages(std::span<const ImageId> image_ids);
    [[nodiscard]] static bool TrackBatching(); ///< BB_PROTECT_BATCH=1

    /// The id still names an image (the rasterizer's lists of ids across FindImage calls).
    [[nodiscard]] bool IsAllocated(ImageId image_id) const {
        return image_id && slot_images.is_allocated(image_id);
    }

    /// No page of the image is tracked (unlocked read: TrackImages checks again).
    [[nodiscard]] bool IsUntracked(ImageId image_id) const {
        const Image& image = slot_images[image_id];
        return image.track_addr == 0 && image.track_addr_end == 0;
    }

    /// Resolves overlap between existing cache image and pending merged image
    [[nodiscard]] std::tuple<ImageId, int, int> ResolveOverlap(const ImageInfo& info,
                                                               BindingType binding,
                                                               ImageId cache_img_id,
                                                               ImageId merged_image_id);

    /// Resolves depth overlap and either re-creates the image or returns existing one
    [[nodiscard]] ImageId ResolveDepthOverlap(const ImageInfo& requested_info, BindingType binding,
                                              ImageId cache_img_id);

    /// Creates a new image with provided image info and copies subresources from image_id
    [[nodiscard]] ImageId ExpandImage(const ImageInfo& info, ImageId image_id);

    /// Reuploads image contents.
    void RefreshImage(Image& image);
    void WatchImage(const Image& image, const char* what);

    /// Retrieves the sampler that matches the provided S# descriptor.
    /// extra_lod_bias: bbport, added to the S#'s bias (reduced scene rendering).
    [[nodiscard]] vk::Sampler GetSampler(const AmdGpu::Sampler& sampler,
                                         AmdGpu::BorderColorBuffer border_color_base,
                                         bool is_depth, float extra_lod_bias = 0.0f,
                                         size_t* lru_id = nullptr);

    /// Ported from Lantern Engine by Awaken (https://github.com/Awakenchan/LanternEngine),
    /// Nightwatch BB_SAMPLER_MEMO, modified. Lantern Engine is GPL-3 with the GPL section 7 additional
    /// terms of its NOTICE file, which apply to this code.
    /// A sampler GetSampler returned stays alive while SamplerGeneration is unchanged (the collector
    /// frees samplers only in RunGarbageCollector), provided the caller touches it once per GC period.
    [[nodiscard]] u64 SamplerGeneration() const noexcept {
        return sampler_generation;
    }
    [[nodiscard]] u64 GcTick() const noexcept {
        return gc_tick;
    }
    void TouchSampler(size_t lru_id) {
        std::scoped_lock lock{samplers_mutex};
        sampler_lru_cache.Touch(lru_id, gc_tick);
    }

    /// bbport: out of GPU memory for an image of its own (scene proxies): unused textures go at
    /// once, up to `bytes` (ReclaimMemoryFor). Not with the cache's lock held.
    u64 ReclaimMemory(u64 bytes) {
        std::scoped_lock lock{mutex};
        return ReclaimMemoryFor(0, 0, bytes);
    }

    /// Retrieves the image with the specified id.
    Image* TryGetImage(ImageId id, u64 uid) {
        if (!slot_images.is_allocated(id)) return nullptr;
        auto& image = slot_images[id];
        return !uid || image.image_uid == uid ? &image : nullptr;
    }
    [[nodiscard]] Image& GetImage(ImageId id) {
        auto& image = slot_images[id];
        TouchImage(image);
        return image;
    }

    /// Retrieves the image view with the specified id.
    [[nodiscard]] ImageView& GetImageView(ImageId id) {
        return slot_image_views[id];
    }

    /// Get the associated depth stencil image if it is still valid.
    ImageId GetAssociatedDepth(Image& image) {
        if (!image.depth_id) {
            return {};
        }
        if (slot_images.is_allocated(image.depth_id)) {
            auto& depth_image = slot_images[image.depth_id];
            if (depth_image.image_uid == image.depth_uid &&
                depth_image.flags & ImageFlagBits::Registered) {
                return image.depth_id;
            }
        }
        // The linked depth image is no longer valid, disassociate it.
        image.DisassociateDepth();
        return {};
    }

    /// The depth stencil image to sample in place of `image` through a view of `view_format`, or
    /// none: only a stencil (R8) or depth (R16/R32) view is redirected (Nightwatch b615c639).
    ImageId GetAssociatedDepth(Image& image, vk::Format view_format);

    enum class MetaType {
        CMask,
        FMask,
        HTile,
    };

    /// Returns meta type if the specified address is a metadata surface.
    std::optional<MetaType> IsMeta(VAddr address) const {
        auto it = surface_metas.find(address);
        if (it != surface_metas.end()) {
            return it->second.type;
        }
        return std::nullopt;
    }

    /// Returns true if a slice of the specified metadata surface has been cleared.
    bool IsMetaCleared(VAddr address, u32 slice) const {
        const auto& it = surface_metas.find(address);
        if (it != surface_metas.end()) {
            return it.value().clear_mask & (1u << slice);
        }
        return false;
    }

    /// Clears all slices of the specified metadata surface.
    bool ClearMeta(VAddr address) {
        auto it = surface_metas.find(address);
        if (it != surface_metas.end()) {
            it.value().clear_mask = u32(-1);
            return true;
        }
        return false;
    }

    /// Updates the state of a slice of the specified metadata surface.
    bool TouchMeta(VAddr address, u32 slice, bool is_clear) {
        auto it = surface_metas.find(address);
        if (it != surface_metas.end()) {
            if (is_clear) {
                it.value().clear_mask |= 1u << slice;
            } else {
                it.value().clear_mask &= ~(1u << slice);
            }
            return true;
        }
        return false;
    }

    /// Runs the garbage collector.
    void RunGarbageCollector();

    /// bbport: VRAM ran out (BufferCache::AllocateResidency, any thread): for the next 30 s the
    /// collector evicts by submissions under pressure again, as before 0.5, instead of keeping
    /// textures unused for seconds.
    static void NoteVramShort();
    /// Within the 30 s after NoteVramShort.
    static bool VramShort();

    template <typename Func>
    void ForEachImageInRegion(VAddr cpu_addr, size_t size, Func&& func) {
        using FuncReturn = typename std::invoke_result<Func, ImageId, Image&>::type;
        static constexpr bool BOOL_BREAK = std::is_same_v<FuncReturn, bool>;
        ImageIds images;
        ForEachPage(cpu_addr, size, [this, &images, cpu_addr, size, func](u64 page) {
            const auto it = page_table.find(page);
            if (it == nullptr) {
                if constexpr (BOOL_BREAK) {
                    return false;
                } else {
                    return;
                }
            }
            for (const ImageId image_id : *it) {
                Image& image = slot_images[image_id];
                if (image.flags & ImageFlagBits::Picked) {
                    continue;
                }
                if (!image.Overlaps(cpu_addr, size)) {
                    continue;
                }
                image.flags |= ImageFlagBits::Picked;
                images.push_back(image_id);
                if constexpr (BOOL_BREAK) {
                    if (func(image_id, image)) {
                        return true;
                    }
                } else {
                    func(image_id, image);
                }
            }
            if constexpr (BOOL_BREAK) {
                return false;
            }
        });
        for (const ImageId image_id : images) {
            slot_images[image_id].flags &= ~ImageFlagBits::Picked;
        }
    }

    /// Images that start exactly at cpu_addr (and overlap [cpu_addr, cpu_addr + size)). Such an
    /// image is always registered in the page of its start, so only that page's bucket is looked
    /// at instead of every page of the range (shadPS4 145932bf).
    template <typename Func>
    void ForEachImageWithAddress(VAddr cpu_addr, size_t size, Func&& func) {
        const auto it = page_table.find(cpu_addr >> Traits::PageBits);
        if (it == nullptr) {
            return;
        }
        for (const ImageId image_id : *it) {
            Image& image = slot_images[image_id];
            if (image.info.guest_address == cpu_addr && image.Overlaps(cpu_addr, size)) {
                func(image_id, image);
            }
        }
    }

private:
    /// Iterate over all page indices in a range
    template <typename Func>
    static void ForEachPage(PAddr addr, size_t size, Func&& func) {
        static constexpr bool RETURNS_BOOL = std::is_same_v<std::invoke_result<Func, u64>, bool>;
        const u64 page_end = (addr + size - 1) >> Traits::PageBits;
        for (u64 page = addr >> Traits::PageBits; page <= page_end; ++page) {
            if constexpr (RETURNS_BOOL) {
                if (func(page)) {
                    break;
                }
            } else {
                func(page);
            }
        }
    }

    /// Copies image memory back to CPU.
    /// A synchronous download whose wait is shared by a whole batch (ProcessDownloadImages).
    struct BatchedDownload {
        Vulkan::StagingBufferRef download;
        VAddr guest_address;
        u32 size;
        VAddr store_address; ///< bbport: the watched part written back (WatchedStoreRange)
        u64 store_size;
    };
    /// bbport (Nightwatch 403ba62, Lantern 0.9.41): see store_range.h.
    std::pair<VAddr, u64> WatchedPart(Image& image, VAddr address, u64 size);
    void DownloadImageMemory(ImageId image_id, bool sync = false,
                             std::vector<BatchedDownload>* batch = nullptr);
    void FinishDownload(const BatchedDownload& item);

    /// Thread function for copying downloaded images out to CPU memory.
    void DownloadedImagesThread(const std::stop_token& token);

    /// Create an image from the given parameters
    [[nodiscard]] ImageId InsertImage(const ImageInfo& info, VAddr cpu_addr);

    /// Register image in the page table
    void RegisterImage(ImageId image);

    /// Unregister image from the page table
    void UnregisterImage(ImageId image);

    /// Track CPU reads and writes for image
    void TrackImage(ImageId image_id);
    void TrackImageHead(ImageId image_id);
    void TrackImageTail(ImageId image_id);

    /// Stop tracking CPU reads and writes for image
    void UntrackImage(ImageId image_id);
    void UntrackImageHead(ImageId image_id);
    void UntrackImageTail(ImageId image_id);

    void MarkAsMaybeDirty(ImageId image_id, Image& image);

    /// Marks the image CPU dirty if the guest wrote its untracked first or last page meanwhile.
    void MarkDirtyIfEdgesModified(Image& image);

    /// Removes the image and any views/surface metas that reference it.
    /// bbport: now: at once, for an image the GPU is done with (ReclaimMemoryFor).
    void DeleteImage(ImageId image_id, bool now = false);
    /// Destroys the image and its views (DeleteImage, once the GPU is done with them).
    void EraseImage(ImageId image_id);

    /// bbport: a new image in slot_images; out of GPU memory for it, frees unused images and
    /// tries again (ReclaimMemoryFor) rather than ending the game.
    ImageId InsertImage(const ImageInfo& info);

    /// bbport: destroys at once up to `bytes` of images unused for 2 s that can be recreated
    /// from guest memory, none overlapping [addr, addr + size). Returns bytes freed.
    u64 ReclaimMemoryFor(VAddr addr, size_t size, u64 bytes);

    /// Touch the image in the LRU cache.
    void TouchImage(Image& image);

    void FreeImage(ImageId image_id) {
        UntrackImage(image_id);
        UnregisterImage(image_id);
        DeleteImage(image_id);
    }

    void GarbageCollectImages();
    void TrimIdleImages(u64 second);
    void GarbageCollectSamplers();

private:
    const Vulkan::Instance& instance;
    Vulkan::Scheduler& scheduler;
    Vulkan::Runtime& runtime;
    AmdGpu::Liverpool* liverpool;
    BufferCache& buffer_cache;
    PageManager& tracker;
    BlitHelper blit_helper;
    TileManager tile_manager;
    Common::SlotVector<Image> slot_images;
    Common::SlotVector<ImageView> slot_image_views;
    tsl::robin_map<u64, Sampler> samplers;
    std::unordered_set<ImageId> download_images;
    std::unordered_set<VAddr> whole_textures; ///< addresses whose textures stay whole (texture_quality)
    u32 texture_skip_wanted = 0;              ///< mip levels texture_quality skips (0 full, 1 half, 2 quarter)
    u64 total_used_memory = 0;
    u64 gc_evictions = 0, gc_downloads = 0, gc_dropped = 0; ///< bbport: pressure report
    std::chrono::steady_clock::time_point gc_report_time{};
    /// bbport: gc_tick at each of the last 64 seconds (GarbageCollectImages).
    std::array<u64, 64> gc_tick_at_second{};
    u64 gc_second = 0;
    /// bbport: the collector's marks (GcPolicy::MarksFor), the gc tick at each recent frame, what
    /// this frame may still evict, the effective usage last measured (once a frame), and bytes
    /// of images freed but not destroyed yet (DeleteImage's deferred EraseImage).
    GcPolicy::Marks gc_marks{};
    /// hitch082: the cache cap's marks, compared with the cached image bytes (budget 0: no cap, or
    /// the cap is applied to the device budget as before, BB_GC_CAP_IMAGES=0).
    GcPolicy::Marks gc_cap_marks{};
    GcPolicy::FrameTicks<> gc_frame_ticks{};
    GcPolicy::FrameQuota gc_quota{};
    u32 gc_measured_frame = ~0u;
    u64 gc_measured_tick = 0;
    u64 gc_kept_gpu = 0, gc_freed_bytes = 0; ///< pressure report
    std::atomic<u64> gc_pending_free_bytes{0};
    u64 trigger_gc_memory = 0;
    u64 pressure_gc_memory = 0;
    u64 critical_gc_memory = 0;
    u64 total_used_samplers = 0;
    u64 trigger_gc_samplers = 0;
    u64 pressure_gc_samplers = 0;
    u64 critical_gc_samplers = 0;
    u64 gc_tick = 0;
    u64 sampler_generation = 0; ///< samplers freed so far (SamplerGeneration)
    Common::LeastRecentlyUsedCache<ImageId, u64> lru_cache;
    Common::LeastRecentlyUsedCache<u64, u64> sampler_lru_cache;
    const bool readback_linear_images;
    PageTable page_table;
    // bbport: recursive because an image made while this cache holds it (SetBackingSamples in a
    // copy) can run out of memory and ask this cache to release unused textures (ReclaimMemory).
    std::recursive_mutex mutex;
    static inline std::atomic<u64> vram_short_until{0}; ///< steady seconds (NoteVramShort)
    // bbport: FindImage results for unchanged image registrations (guarded by `mutex`).
    struct FindImageCacheEntry {
        VAddr address = 0;
        u64 size = 0;
        Extent3D extent{};
        vk::Format format{};
        AmdGpu::ImageType type{};
        bool exact_fmt = false;
        BindingType binding{};
        u32 levels = 0;
        u32 layers = 0;
        u64 generation = ~0ULL;
        ImageId image_id{};
        int view_mip = -1;
        int view_slice = -1;
    };
    std::array<FindImageCacheEntry, 1024> find_image_cache{};
    std::atomic<u64> registry_generation{0};
    std::mutex samplers_mutex;
    std::mutex download_images_mutex;
    std::atomic<bool> downloads_queued{false}; ///< download_images may be non-empty (checked without the lock)
    struct MetaDataInfo {
        MetaType type;
        s32 clear_mask = -1;
    };
    tsl::robin_map<VAddr, MetaDataInfo> surface_metas;
};

} // namespace VideoCore
