// SPDX-License-Identifier: GPL-3.0-or-later
// bbport: the pure decisions of bbport_stability.cpp (unit-tested in tests/test_stability_logic.cpp).
#pragma once

#include <cstdint>
#include <cstdlib>

namespace BbStability {

/// The game's per-frame linear allocator behind each frame context's command arenas: 256 KiB.
constexpr std::uint64_t kFrameArenaStock = 0x40000;
/// Ours unless BB_FRAME_ARENA_KIB says otherwise: 1 MiB (the two buffers take 1.5 MiB more).
constexpr std::uint64_t kFrameArenaDefault = 0x100000;

/// The frame allocator's size in bytes for BB_FRAME_ARENA_KIB = `env`: unset or not a number:
/// the default; 0: the game's own 256 KiB; else that many KiB, 256 KiB .. 16 MiB, in 64 KiB steps.
inline std::uint64_t FrameArenaBytes(const char* env) {
    if (!env || !*env) {
        return kFrameArenaDefault;
    }
    char* end = nullptr;
    const unsigned long long kib = std::strtoull(env, &end, 10);
    if (end == env || *end) {
        return kFrameArenaDefault;
    }
    if (kib == 0) {
        return kFrameArenaStock;
    }
    std::uint64_t bytes = kib > 16384 ? 16384ull << 10 : kib << 10;
    bytes = bytes < kFrameArenaStock ? kFrameArenaStock : bytes;
    return bytes & ~std::uint64_t(0xffff);
}

/// The frame allocator's fill in eighths (0..8): a log line each time a frame reaches a new one.
inline unsigned FillEighths(std::uint64_t used, std::uint64_t capacity) {
    if (capacity == 0) {
        return 0;
    }
    const std::uint64_t e = used >= capacity ? 8 : used * 8 / capacity;
    return unsigned(e);
}

/// A new fullest frame worth a log line: 64 KiB or more, and a quarter more than the last one logged.
inline bool HighWaterNews(std::uint64_t used, std::uint64_t logged) {
    return used >= 0x10000 && used >= logged + logged / 4 && used > logged;
}

/// BB_ARENA_FAIL_TEST=N: the n-th pass (0-based) through the guarded allocation is made to fail
/// when it is the N-th of its group.
inline bool FailTestHit(std::uint64_t n, std::uint64_t every) {
    return every != 0 && n % every == every - 1;
}

// ---------------------------------------------------------------------------------------------
// The GX range allocator size (BB_GX_REGION_MB). Ported from Nightwatch c6305d7 (engine/start/
// patches.cpp), Lantern Engine by Awaken (https://github.com/Awakenchan/LanternEngine); modified
// (a pure decision here, applied by GxRegion() in bbport_stability.cpp). The game's range
// allocator for CPU-updated GPU buffers is the GX manager's 128 MiB plus 32 MiB, carved at start
// from GFX_GraphicsPrivate; Ebrietas' second phase drives it empty (device lost).
// ---------------------------------------------------------------------------------------------
constexpr unsigned kGxRegionGame = 160, kGxRegionDefault = 288, kGxRegionMax = 416; // MiB

/// The size asked for by BB_GX_REGION_MB's text (null/empty/not digits: the default).
inline unsigned GxRegionRequest(const char* env) {
    if (!env || !*env) {
        return kGxRegionDefault;
    }
    unsigned long long v = 0;
    for (const char* c = env; *c; ++c) {
        if (*c < '0' || *c > '9') {
            return kGxRegionDefault;
        }
        v = v * 10 + unsigned(*c - '0');
        if (v > 100000) {
            v = 100000;
        }
    }
    return unsigned(v);
}

/// The size to apply in MiB: 0 when the game's own (request <= 160) is kept, else the request capped.
inline unsigned GxRegionApplied(unsigned request) {
    if (request <= kGxRegionGame) {
        return 0;
    }
    return request > kGxRegionMax ? kGxRegionMax : request;
}

/// The immediate the allocator's size is written as: the GX manager's default 128 MiB plus the growth.
inline std::uint32_t GxRegionImmediate(unsigned mib) {
    return std::uint32_t(mib - kGxRegionGame + 128) << 20;
}

/// MiB GFX_GraphicsPrivate must grow by for the region: the growth itself, unless the heap is already
/// enlarged (a resolution growth or the Increased Graphics Heap Sizes patch: it holds the region),
/// so nothing grows twice.
inline std::uint64_t GxRegionHeapMore(unsigned mib, bool heap_stock) {
    return heap_stock ? mib - kGxRegionGame : 0;
}

// ---------------------------------------------------------------------------------------------
// BB_FAST_RESPAWN_SECONDS: the hold timer of a death respawn's loading screen (the game's fixed 12.0 s).
// ---------------------------------------------------------------------------------------------
constexpr float kRespawnGame = 12.0f, kRespawnDefault = 2.0f, kRespawnMin = 0.5f;

/// Seconds from the env text: null/empty/not a number: the default; clamped to 0.5 .. 12.
inline float RespawnSeconds(const char* env) {
    if (!env || !*env) {
        return kRespawnDefault;
    }
    char* end = nullptr;
    const double v = std::strtod(env, &end);
    if (end == env || *end || !(v == v)) {
        return kRespawnDefault;
    }
    return v < kRespawnMin ? kRespawnMin : v > kRespawnGame ? kRespawnGame : float(v);
}

// ---------------------------------------------------------------------------------------------
// BB_CLIP_CAPACITY: the behaviour clip capacity of the player's clip-generator collection
// (0xACEFD0 sizes it; 0xACF4C0 drops every clip past it, and the binder gives those no animation).
// Nightwatch 8cfe003 (Lantern Engine by Awaken, https://github.com/Awakenchan/LanternEngine,
// GPL-3.0-or-later with its section 7 terms): the immediate at 0xACEFF3, 0x2000 -> 0x4000.
// ---------------------------------------------------------------------------------------------
constexpr std::uint64_t kClipCapacitySite = 0xACEFF3;
enum class ClipCapacityState { Unpatched, Patched, Mismatch };

/// What the two bytes at the site are: the game's 00 20 (0x2000), our 00 40 (0x4000), or other.
inline ClipCapacityState ClipCapacityBytes(const unsigned char* at) {
    if (at[0] == 0x00 && at[1] == 0x20) return ClipCapacityState::Unpatched;
    if (at[0] == 0x00 && at[1] == 0x40) return ClipCapacityState::Patched;
    return ClipCapacityState::Mismatch;
}

// ---------------------------------------------------------------------------------------------
// BB_FACEGEN_LOCK: FaceGenMan's removal of a face job (0x184B740) only TRIES the worker's list lock
// (call 0x207EF80 at 0x184B921); the removal of the other job kind (0x184B3D0, call at 0x184B4E8)
// waits for it (0x207EE90). The fix makes the first wait too: the same call, the other target.
// ---------------------------------------------------------------------------------------------
constexpr std::uint64_t kFaceGenTryCall = 0x184B921, kFaceGenTryLock = 0x207EF80, kFaceGenLock = 0x207EE90;
enum class FaceGenLockState { Unpatched, Patched, Mismatch };

/// The target (guest offset) of the 5-byte `call rel32` whose bytes are `at`, placed at guest
/// offset `site`; 0 when it is not a call.
inline std::uint64_t CallTarget(const unsigned char* at, std::uint64_t site) {
    if (at[0] != 0xe8) {
        return 0;
    }
    const std::uint32_t rel = std::uint32_t(at[1]) | std::uint32_t(at[2]) << 8 | std::uint32_t(at[3]) << 16 |
                              std::uint32_t(at[4]) << 24;
    return site + 5 + std::uint64_t(std::int64_t(std::int32_t(rel)));
}

/// What the five bytes at kFaceGenTryCall are: the game's try, our wait, or something else.
inline FaceGenLockState FaceGenLockBytes(const unsigned char* at) {
    const std::uint64_t target = CallTarget(at, kFaceGenTryCall);
    return target == kFaceGenTryLock ? FaceGenLockState::Unpatched
           : target == kFaceGenLock  ? FaceGenLockState::Patched
                                     : FaceGenLockState::Mismatch;
}

/// Writes `call kFaceGenLock` for the site into `out` (5 bytes).
inline void FaceGenLockCall(unsigned char* out) {
    const std::uint32_t rel = std::uint32_t(kFaceGenLock - (kFaceGenTryCall + 5));
    out[0] = 0xe8;
    out[1] = static_cast<unsigned char>(rel);
    out[2] = static_cast<unsigned char>(rel >> 8);
    out[3] = static_cast<unsigned char>(rel >> 16);
    out[4] = static_cast<unsigned char>(rel >> 24);
}

} // namespace BbStability
