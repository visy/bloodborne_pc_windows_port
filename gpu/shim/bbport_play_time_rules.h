// SPDX-License-Identifier: GPL-3.0-or-later
// bbport: the play time above 30 FPS, the arithmetic (bbport_frame_rate.cpp HookPlayTime), header only for the native test
// (tests/test_play_time.cpp). Ported from Nightwatch (vladtepes22; engine based on Lantern Engine by Awaken, GPL-3.0-or-later
// with its section 7 additional terms; commit 8466f53a, play_time_rules.h), modified: the carry follows the step itself
// (anything below a whole 1/30 s) where Nightwatch asks the live clock's target; the idea is droogie/bbhost's 714631a2b.
//
// The game adds each frame's step to the play time (milliseconds, the save list's clock) as (int)(seconds * 1000): the
// part of a millisecond is dropped every frame. At its own 30 FPS that is 0.33 of 33.33 ms (1% slow, as on the console); at
// 60 and 120 it is 4%, at 144 14%. Here the dropped part is carried to the next frame instead.
#pragma once

#include <cmath>
#include <cstdint>

namespace BbPlayTime {

/// The part of a millisecond not yet added, in [0, 1).
struct Carry {
    double part = 0.0;
};

/// The longest step taken as a frame, and the step of the game's own 30 FPS: at it, and above it, the game's count stays
/// (the console's clock; a 1/30 s step in float is a hair below 1/30 in double, so the bound has a margin).
constexpr float kLongestStep = 0.5f;
constexpr float kOwnStep = 1.0f / 30.0f - 1.0e-5f;

/// The whole milliseconds to add for a frame of `seconds`; `game_ms` is what the game computed and is returned untouched
/// (the carry too) when `seconds` is no frame time (not a number, zero or less, above kLongestStep) or is the game's own
/// 30 FPS step or longer.
inline std::uint32_t FrameMs(Carry& carry, float seconds, std::uint32_t game_ms) {
    if (!(seconds > 0.0f) || seconds > kLongestStep || seconds >= kOwnStep) return game_ms;
    if (!(carry.part >= 0.0 && carry.part < 1.0)) carry.part = 0.0;
    const double total = carry.part + double(seconds) * 1000.0;
    const double whole = std::floor(total);
    carry.part = total - whole;
    return std::uint32_t(whole);
}

} // namespace BbPlayTime
