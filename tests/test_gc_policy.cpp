// SPDX-License-Identifier: GPL-2.0-or-later
// Standalone CPU checks of the texture collector's rules (texture_cache/gc_policy.h).
#include <cassert>
#include <cstdint>
#include <cstdio>
#include "gpu/shadps4/video_core/texture_cache/gc_policy.h"

using namespace VideoCore::GcPolicy;

int main() {
    // The player's 8 GB card with 5835 MiB of budget: 0.7.2 started at 4668 (80 %) and freed
    // textures used a moment ago from 5251 (88 %). Now the hard mark is 5% (at most 384 MiB) under
    // the budget and the gradual band 10 % (at most 768 MiB) under that.
    {
        const Marks m = MarksFor(5835 * MiB);
        assert(m.budget == 5835 * MiB);
        assert(m.hard == 5835 * MiB - 5835 * MiB / 20);
        assert(m.soft == m.hard - 5835 * MiB / 10);
        assert(m.soft > 4668 * MiB && m.hard > 5251 * MiB);
        assert(m.trigger <= m.soft && m.soft < m.hard && m.hard < m.budget);
    }
    // A full 8 GB budget: the reserves are capped (384 + 768 MiB).
    {
        const Marks m = MarksFor(8000 * MiB);
        assert(m.hard == 8000 * MiB - 384 * MiB);
        assert(m.soft == m.hard - 768 * MiB);
    }
    // A 3 GB debug cap (BB_GC_BUDGET_MB=3000): the floors (160 + 300 MiB).
    {
        const Marks m = MarksFor(3000 * MiB);
        assert(m.hard == 3000 * MiB - 160 * MiB);
        assert(m.soft == m.hard - 300 * MiB);
    }
    // vram083: a 4 GB card whose driver gives this process 3367 MiB: the marks come from that, not
    // from the 4096 MiB heap (hard 3367 - 168 = 3199, under the budget the driver enforces).
    {
        const u64 base = LowVramBase(4096 * MiB, 3367 * MiB, false);
        assert(base == 3367 * MiB);
        const Marks m = MarksFor(BudgetFor(base, 4096 * MiB));
        assert(m.hard < 3367 * MiB && m.soft < m.hard);
        assert(LowVramBase(4096 * MiB, 3367 * MiB, true) == 4096 * MiB);   // BB_GC_LOW_HEAP=1
        assert(LowVramBase(4096 * MiB, 0, false) == 4096 * MiB);           // no budget from the driver
        assert(LowVramBase(3236 * MiB, 4000 * MiB, false) == 3236 * MiB);  // never above the heap
    }
    // vram083: texture quality auto halves on the 3, 3.16, 3.87 and 4 GB cards, not on 6 GB.
    {
        const u64 limit = 4352 * MiB;
        assert(AutoHalf(3072 * MiB, limit) && AutoHalf(3236 * MiB, limit));
        assert(AutoHalf(3968 * MiB, limit) && AutoHalf(4096 * MiB, limit));
        assert(!AutoHalf(5632 * MiB, limit) && !AutoHalf(6144 * MiB, limit));
        assert(!AutoHalf(3236 * MiB, 3072 * MiB));   // BB_AUTO_HALF_MAX_MB=3072: the old limit
    }
    // A tiny budget still orders the marks.
    {
        const Marks m = MarksFor(256 * MiB);
        assert(m.trigger <= m.soft && m.soft <= m.hard && m.hard < m.budget);
        assert(LevelFor(0, MarksFor(0)) == Level::None);
    }

    // The budget never exceeds the VRAM heaps; no driver budget: the heaps.
    assert(BudgetFor(9000 * MiB, 8192 * MiB) == 8192 * MiB);
    assert(BudgetFor(5835 * MiB, 8192 * MiB) == 5835 * MiB);
    assert(BudgetFor(0, 8192 * MiB) == 8192 * MiB);
    assert(BudgetFor(3000 * MiB, 0) == 3000 * MiB);

    // Holes in shared blocks and images not destroyed yet count as free.
    assert(EffectiveUsage(5000 * MiB, 300 * MiB, 200 * MiB) == 4500 * MiB);
    assert(EffectiveUsage(100 * MiB, 300 * MiB, 0) == 0);

    // Levels.
    {
        const Marks m = MarksFor(5835 * MiB);
        assert(LevelFor(m.trigger - 1, m) == Level::None);
        assert(LevelFor(m.trigger, m) == Level::Idle);
        assert(LevelFor(m.soft, m) == Level::Soft);
        assert(LevelFor(m.hard - 1, m) == Level::Soft);
        assert(LevelFor(m.hard, m) == Level::Hard);
        assert(LevelFor(m.budget, m) == Level::Over);
        // The player's reports: 4628 MiB in use (0.7.2: past the pressure mark) is no pressure now.
        assert(LevelFor(4628 * MiB, m) == Level::Idle);
    }

    // Rules: the higher the level, the younger the images that may go and the bigger the quota;
    // images of the last 8 frames never; write-backs (a GPU wait) only past the budget.
    {
        const Rule idle = RuleFor(Level::Idle), soft = RuleFor(Level::Soft),
                   hard = RuleFor(Level::Hard), over = RuleFor(Level::Over);
        assert(idle.idle_seconds == 20 && soft.idle_seconds == 5 && hard.idle_seconds == 2);
        assert(over.idle_seconds == 0 && over.protect_frames >= 8);
        assert(idle.protect_frames > soft.protect_frames && soft.protect_frames > hard.protect_frames);
        assert(hard.protect_frames > over.protect_frames);
        assert(idle.images_per_frame < soft.images_per_frame &&
               soft.images_per_frame < hard.images_per_frame &&
               hard.images_per_frame < over.images_per_frame);
        assert(!idle.write_back && !soft.write_back && !hard.write_back && over.write_back);
        assert(!hard.drop_old_tiled && over.drop_old_tiled);
        assert(over.images_per_frame <= 128);
        assert(RuleFor(Level::None).images_per_frame == 0);
        assert(RuleFor(Level::Soft, 20, 3).idle_seconds == 3);
        assert(RuleFor(Level::Hard, 20, 1).idle_seconds == 1);
    }

    // The frame quota: shared by all submissions of a frame, new with the next frame or after 64
    // submissions without one.
    {
        const Rule soft = RuleFor(Level::Soft);
        FrameQuota q;
        q.Begin(10, 1000);
        u32 taken = 0;
        while (q.Left(soft)) {
            q.Take(1 * MiB);
            ++taken;
        }
        assert(taken == soft.images_per_frame);
        q.Begin(10, 1010); // the same frame, later submission: still used up
        assert(!q.Left(soft));
        q.Begin(11, 1020);
        assert(q.Left(soft) && q.images == 0);
        // Big images: the byte quota ends it first.
        taken = 0;
        while (q.Left(soft)) {
            q.Take(40 * MiB);
            ++taken;
        }
        assert(taken == 3);
        q.Begin(11, 1020 + 64); // no frame for 64 submissions (a loading screen)
        assert(q.Left(soft));
        q.write_backs = 1;
        q.Begin(12, 1100);
        assert(q.write_backs == 0);
    }

    // Frame ticks: the tick at the start of the frame N ago; frames without a submission take the
    // next tick seen; nothing that old yet: 0.
    {
        FrameTicks<16> f;
        assert(f.TickFramesAgo(0) == 0);
        f.Note(100, 5000);
        f.Note(100, 5007); // the same frame: its start stays
        assert(f.TickFramesAgo(0) == 5000);
        f.Note(101, 5020);
        f.Note(104, 5100); // 102, 103 without a submission
        assert(f.TickFramesAgo(0) == 5100);
        assert(f.TickFramesAgo(1) == 5100 && f.TickFramesAgo(2) == 5100);
        assert(f.TickFramesAgo(3) == 5020);
        assert(f.TickFramesAgo(4) == 5000);
        assert(f.TickFramesAgo(16) == 0);
        f.Note(200, 9000); // a long gap: the ring holds the new tick everywhere
        assert(f.TickFramesAgo(15) == 9000);
    }

    // hitch082: the cache cap is compared with the cached textures, the device usage with the
    // device's own marks; the higher level wins.
    {
        const Marks device = MarksFor(7000 * MiB); // an 8 GB card
        const Marks cap = MarksFor(1536 * MiB);
        // 2.2 GiB of device memory with 0.5 GiB of textures in it: nothing to collect (before:
        // the device usage against the cap = Over, every frame).
        assert(LevelFor(2200 * MiB, cap) == Level::Over);
        assert(LevelWithCap(2200 * MiB, device, 500 * MiB, cap) == Level::None);
        // The textures past the cap's marks: the cap's levels.
        assert(LevelWithCap(2200 * MiB, device, cap.trigger, cap) == Level::Idle);
        assert(LevelWithCap(2200 * MiB, device, cap.soft, cap) == Level::Soft);
        assert(LevelWithCap(2200 * MiB, device, cap.hard, cap) == Level::Hard);
        assert(LevelWithCap(2200 * MiB, device, cap.budget, cap) == Level::Over);
        // Real VRAM pressure still counts, whatever the textures hold.
        assert(LevelWithCap(device.hard, device, 100 * MiB, cap) == Level::Hard);
        assert(LevelWithCap(device.budget, device, cap.soft, cap) == Level::Over);
        // No cap (a small card, BB_GC_BUDGET_CAP=0): the device level alone.
        assert(LevelWithCap(2200 * MiB, device, 5000 * MiB, Marks{}) == Level::None);
    }

    std::printf("gc-policy-test: ok\n");
    return 0;
}
