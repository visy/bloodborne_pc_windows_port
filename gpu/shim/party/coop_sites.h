// SPDX-License-Identifier: GPL-3.0-or-later
// The co-op hook site table: every place the party layer writes into the 1.09 game code, with its feature, offset
// and the bytes (or call target) it expects there. The install helpers (coop_hooks.h) take a site from here by name
// and still compare the bytes at run time exactly as before. What the table adds is that the sites can be checked
// offline: tests/test_coop_sites.cpp (well formed, unique names, no two writes overlapping, every feature has
// sites) and tests/test_coop_eboot.cpp (every site holds its original bytes in a real eboot, every call/jump goes
// where the table says), and `coop_sites.json` for scripts/patches.py, which refuses an XML patch that writes over a
// required site.
//
// Offsets are "our offsets" (coop_hooks.h). The site names are the install names the party version check hashes
// (InstalledHooks): do not rename one without bumping what that check compares.
//
// Moved in file by file; a site still written inline in its file is checked at run time only. Currently: balance,
// progress, items, enemy AI, boss clear, story, NPC talk, drop roll.
#pragma once

#include <cstddef>
#include <cstdint>
#include <initializer_list>

namespace coop::sites {

enum class Kind : std::uint8_t {
    Prologue,  // an entry hook on a function: `orig` is its first bytes (relocated into the stub)
    Replace,   // the function is replaced: same `orig` rules
    Call,      // a `call rel32` at `off` that calls `target`, retargeted
    TailJump,  // a `jmp rel32` at `off` that jumps to `target`, retargeted
    Patch,     // `orig` is rewritten to `patched`
};

constexpr std::size_t kMaxBytes = 32;

struct Bytes {
    std::uint8_t b[kMaxBytes] = {};
    std::uint8_t n = 0;
    constexpr Bytes() = default;
    constexpr Bytes(std::initializer_list<std::uint8_t> v) {
        for (std::uint8_t x : v) {
            if (n < kMaxBytes) b[n++] = x;
        }
    }
};

struct Site {
    const char* name;     // the install name (hashed by the party version check)
    const char* feature;  // what stops working without it
    Kind kind;
    std::uint64_t off;    // our offset (guest address - image base)
    Bytes orig;           // Prologue / Replace / Patch
    std::uint64_t target; // Call / TailJump
    bool required;        // the feature does not work (or is unsafe) without this site
    Bytes patched = {};   // Patch only
    // The bytes this site writes over: a hook's 5-byte branch or the whole prologue; a patch its length.
    constexpr std::size_t span() const {
        return (kind == Kind::Call || kind == Kind::TailJump) ? 5 : (orig.n < 5 ? 5 : orig.n);
    }
};

// ---- balance (party_balance.cpp): rot and the killer log -------------------------------------------------------
inline constexpr Site kBalMaxHpRate{"balance: max HP rate (rot)", "balance", Kind::Replace, 0x17e46e0,
                                    {0x55, 0x48, 0x89, 0xe5, 0x53, 0x50}, 0, true};
inline constexpr Site kBalMaxStaminaRate{"balance: max stamina rate (rot)", "balance", Kind::Replace, 0x17e4a20,
                                         {0x55, 0x48, 0x89, 0xe5, 0x48, 0x83, 0xec, 0x10}, 0, false};
inline constexpr Site kBalDiscovery{"balance: item discovery sum (rot)", "balance", Kind::Replace, 0x17e8010,
                                    {0x48, 0x8b, 0x47, 0x08, 0xc5, 0xf8, 0x57, 0xc0}, 0, false};
inline constexpr Site kBalKilledBy{"balance: kill log (rot: the killer)", "balance", Kind::Replace, 0x1feb2a0,
                                   {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56}, 0, false};

// ---- progress (party_progress.cpp): the event flag hooks -------------------------------------------------------
inline constexpr Site kProgSetEventFlag{"progress: SetEventFlag", "progress", Kind::Prologue, 0x13cfcc0,
                                        {0x41, 0x89, 0xd0, 0x8b, 0x4f, 0x1c}, 0, true};
inline constexpr Site kProgSetEventFlagValue{"progress: SetEventFlagValue", "progress", Kind::Prologue, 0x13d0060,
                                             {0x55, 0x41, 0x57, 0x41, 0x56}, 0, false};
inline constexpr Site kProgCompleteEvent{"progress: CompleteEvent (BroadcastSetFlag)", "progress", Kind::Prologue,
                                         0x132aad0, {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57}, 0, false};
inline constexpr Site kProgEmkEndOrRestart{"progress: EMEVD EndOrRestart", "progress", Kind::Prologue, 0x12ed100,
                                           {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57}, 0, false};

// ---- items (party_items.cpp): the award, the give log and the summoned key view -------------------------------------
inline constexpr Site kItemAward{"item award (0x17DDC50)", "items", Kind::Replace, 0x17ddc50,
                                 {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53}, 0,
                                 true};
inline constexpr Site kItemGiveLog{"item give log (0x17D89F0)", "items", Kind::Prologue, 0x17d89f0,
                                   {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53}, 0,
                                   false};
inline constexpr Site kItemKeyView{"summoned key view (0x1937A97)", "items", Kind::Call, 0x1937a97, {}, 0x1ac5600,
                                   false};

// ---- enemy AI (party_enemyai.cpp): who drives a lone guest's enemies --------------------------------------------
inline constexpr Site kEnemySetManipulator{"enemy AI: NpcIns::SetManipulator (lone guest)", "enemy AI", Kind::Replace,
                                           0x18e6540, {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57}, 0, true};

// ---- boss clear (party_phantom.cpp) ----------------------------------------------------------------------------
inline constexpr Site kBossClearWatch{"party boss clear watch", "boss clear", Kind::Call, 0x1384b92, {}, 0x1335400,
                                      true};

// ---- story (party_story.cpp): the cutscene capture -------------------------------------------------------------
inline constexpr Site kStoryRemo{"story capture (EMEVD bank 2002 handler)", "story", Kind::Prologue, 0x17c53b0,
                                 {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48,
                                  0x83, 0xec, 0x68},
                                 0, true};

// ---- NPC talk (party_npctalk.cpp): shared dialogue observers ---------------------------------------------------
inline constexpr Site kNpcTalkLine{"NPC talk line (observer)", "NPC talk", Kind::Prologue, 0x2049170,
                                   {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x54, 0x53, 0x48, 0x81, 0xec,
                                    0x70, 0x01, 0x00, 0x00},
                                   0, true};
inline constexpr Site kNpcTalkCommand{"talk command switch (observer)", "NPC talk", Kind::Prologue, 0x203ffd0,
                                      {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53,
                                       0x48, 0x81, 0xec, 0xc8, 0x03, 0x00, 0x00},
                                      0, false};

// ---- drop roll (party_droproll.cpp): one enemy drop roll for the party ----------------------------------------
inline constexpr Site kDropRollEnemy{"enemy drop roll", "drop roll", Kind::Replace, 0x17dd0b0,
                                     {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53}, 0,
                                     true};
inline constexpr Site kDropRollLot{"lot roll request (shared drop discovery)", "drop roll", Kind::Prologue, 0x1a8b080,
                                   {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53}, 0,
                                   false};
inline constexpr Site kDropRollInsert{"drop insert (shared drop log)", "drop roll", Kind::Prologue, 0x17d5320,
                                      {0x55, 0x48, 0x89, 0xe5, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53}, 0,
                                      false};

inline constexpr const Site* kAll[] = {
    &kBalMaxHpRate,        &kBalMaxStaminaRate,   &kBalDiscovery,    &kBalKilledBy,
    &kProgSetEventFlag,    &kProgSetEventFlagValue, &kProgCompleteEvent, &kProgEmkEndOrRestart,
    &kItemAward,           &kItemGiveLog,         &kItemKeyView,
    &kEnemySetManipulator, &kBossClearWatch,      &kStoryRemo,
    &kNpcTalkLine,         &kNpcTalkCommand,
    &kDropRollEnemy,       &kDropRollLot,         &kDropRollInsert,
};
inline constexpr std::size_t kCount = sizeof(kAll) / sizeof(kAll[0]);

}  // namespace coop::sites
