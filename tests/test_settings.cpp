// SPDX-License-Identifier: GPL-2.0-or-later
// bbport_settings.cpp: the menu saves its keys into bbport.ini and keeps the launcher's (controls).
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <string>
#include "gpu/shim/bbport_settings.h"
#include "gpu/shim/party/party_traversal.h"
#include "test_portable.h"

static std::string Read(const char* path) {
    std::ifstream file(path);
    std::stringstream text;
    text << file.rdbuf();
    return text.str();
}

int main() {
    char path[1024];
    const int created = bb_test_temp_file(path, sizeof(path), "bbport-settings-test-");
    assert(created == 0);
    const char ini[] = "# launcher\nupscaler=fsr3\nkey.cross=X, Space\npad.circle=a\nshow_fps=0\n"
                       "fullscreen_hint=1\nparty_enemy_poise=-50\nparty_boss_poise=-100\nmodel_lod=2\n";
    const int written = bb_test_write_file(path, ini, sizeof(ini) - 1);
    assert(written == 0);
    const int env = bb_test_setenv("BB_CONFIG", path);
    assert(env == 0);

    assert(bb_test_setenv("BB_PARTY_RENDEZVOUS", "") == 0);
    BbSettings::Load();
    auto& s = BbSettings::Get();
    assert(!s.party_rendezvous);  // the DHT rendezvous is opt-in: off without the ini key / env
    assert(s.upscaler == BbSettings::UpscalerFsr3 && !s.show_fps && s.menu_x < 0.0f);
    // Poise starts at 0 (2026-10-21: below 0 enemies staggered less): old negative values read as 0.
    assert(s.party_enemy_poise == 0 && s.party_boss_poise == 0);
    // Model detail "Lowest" (2) drops map pieces without a third level of detail: read as Lower.
    assert(s.model_lod == 1);
    s.show_fps = true;
    s.upscaler = BbSettings::UpscalerFsr411;
    s.menu_x = 0.625f;
    s.menu_y = 0.125f;
    BbSettings::Save();

    const std::string saved = Read(path);
    // The launcher's controls, its other keys and comments stay; the menu's keys are replaced
    // in place, new ones appended.
    assert(saved.find("# launcher\nupscaler=fsr411\nkey.cross=X, Space\npad.circle=a\nshow_fps=1\n"
                      "fullscreen_hint=1\n") == 0);
    assert(saved.find("menu_pos=0.6250,0.1250\n") != std::string::npos);
    assert(saved.find("upscaler=fsr3") == std::string::npos);

    s.menu_x = -1.0f;
    s.menu_y = -1.0f;
    BbSettings::Load();
    assert(s.menu_x == 0.625f && s.menu_y == 0.125f && s.upscaler == BbSettings::UpscalerFsr411);

    // BB_PARTY_RENDEZVOUS (the launcher's Party tab) wins over bbport.ini party_rendezvous.
    using party::traversal::rendezvous_switch;
    assert(!rendezvous_switch(nullptr, false) && rendezvous_switch(nullptr, true));
    assert(!rendezvous_switch("", false) && rendezvous_switch("1", false) && rendezvous_switch("ON", false));
    assert(rendezvous_switch("yes", false) && rendezvous_switch("true", false));
    assert(!rendezvous_switch("0", true) && !rendezvous_switch("off", true) && !rendezvous_switch("No", true));
    assert(rendezvous_switch("maybe", true) && !rendezvous_switch("maybe", false));
    assert(Read(path).find("party_rendezvous=0\n") != std::string::npos);
    assert(bb_test_setenv("BB_PARTY_RENDEZVOUS", "1") == 0);
    BbSettings::Load();
    assert(s.party_rendezvous);
    s.party_rendezvous = true;
    BbSettings::Save();  // System > Party members: saved to the ini
    assert(bb_test_setenv("BB_PARTY_RENDEZVOUS", "") == 0);
    BbSettings::Load();
    assert(s.party_rendezvous);  // from the ini now
    assert(bb_test_setenv("BB_PARTY_RENDEZVOUS", "0") == 0);
    BbSettings::Load();
    assert(!s.party_rendezvous);  // the launcher's off wins

    // F2 (0.7.1): the member relay and IPv6, on by default; the launcher's env wins over the ini.
    assert(bb_test_setenv("BB_PARTY_MEMBER_RELAY", "") == 0 && bb_test_setenv("BB_PARTY_IPV6", "") == 0);
    BbSettings::Load();
    assert(s.party_member_relay && !s.party_ipv6);  // relay on, IPv6 off by default (0.7.1 decision)
    assert(Read(path).find("party_member_relay=1\n") != std::string::npos);
    assert(Read(path).find("party_ipv6=0\n") != std::string::npos);
    s.party_ipv6 = true;
    BbSettings::Save();  // System > Party network
    BbSettings::Load();
    assert(s.party_ipv6 && Read(path).find("party_ipv6=1\n") != std::string::npos);
    s.party_ipv6 = false;
    BbSettings::Save();
    assert(bb_test_setenv("BB_PARTY_IPV6", "1") == 0 && bb_test_setenv("BB_PARTY_MEMBER_RELAY", "0") == 0);
    BbSettings::Load();
    assert(s.party_ipv6 && !s.party_member_relay);
    assert(bb_test_setenv("BB_PARTY_IPV6", "") == 0 && bb_test_setenv("BB_PARTY_MEMBER_RELAY", "") == 0);
    // 0.7.1 party switches with rows (System > Party rules: World / My party: Rewards, the launcher's Party
    // Rules / My Party tabs): on by default, saved under their key, an explicit variable wins at start and
    // nothing is put into the environment (the modules read the setting live).
    const char* const new_envs[] = {"BB_PARTY_KILL_RECORD", "BB_PARTY_NPC_MIRROR", "BB_PARTY_GATHER",
                                    "BB_PARTY_KEY_VIEW", "BB_PARTY_KEY_ITEMS_SUMMONED", "BB_PARTY_NPC_FIGHTS",
                                    "BB_PARTY_ANY_KIDNAP", "BB_PARTY_BOSS_DROPS"};
    for (const char* e : new_envs) assert(bb_test_setenv(e, "") == 0);
    BbSettings::Load();
    assert(s.party_kill_record && s.party_npc_mirror && s.party_gather && s.party_key_view &&
           s.party_key_items_summoned && s.party_npc_fights && s.party_any_kidnap && s.party_level_sync && s.party_phantom_hp &&
           s.party_pvp_full_hp && s.party_boss_drops);
    for (const char* e : new_envs) assert(!std::getenv(e) || !std::getenv(e)[0]);  // not exported
    s.party_kill_record = false;
    s.party_key_items_summoned = false;
    BbSettings::Save();
    assert(Read(path).find("party_kill_record=0\n") != std::string::npos);
    assert(Read(path).find("party_key_items_summoned=0\n") != std::string::npos);
    assert(Read(path).find("party_gather=1\n") != std::string::npos);
    BbSettings::Load();
    assert(!s.party_kill_record && !s.party_key_items_summoned && s.party_gather);
    assert(bb_test_setenv("BB_PARTY_KILL_RECORD", "1") == 0);
    assert(bb_test_setenv("BB_PARTY_GATHER", "0") == 0);
    BbSettings::Load();
    assert(s.party_kill_record && !s.party_gather);  // the variable wins over the ini
    assert(std::string(std::getenv("BB_PARTY_GATHER")) == "0");
    for (const char* e : new_envs) assert(bb_test_setenv(e, "") == 0);
    // 0.7.7 (CL-a3a9e6): guests may gather the party: the host's rule, OFF by default, ini key + variable
    assert(bb_test_setenv("BB_PARTY_GUEST_GATHER", "") == 0);
    BbSettings::Load();
    assert(!s.party_guest_gather);
    s.party_guest_gather = true;
    BbSettings::Save();
    assert(Read(path).find("party_guest_gather=1\n") != std::string::npos);
    BbSettings::Load();
    assert(s.party_guest_gather);
    assert(bb_test_setenv("BB_PARTY_GUEST_GATHER", "0") == 0);
    BbSettings::Load();
    assert(!s.party_guest_gather);  // the variable wins over the ini
    assert(bb_test_setenv("BB_PARTY_GUEST_GATHER", "") == 0);
    s.party_guest_gather = false;
    // 0.7.7 (CL-48ee07): Chalice layer travel: the host's rule, OFF by default, ini key + variable
    assert(bb_test_setenv("BB_PARTY_LAYER_TRAVEL", "") == 0);
    BbSettings::Load();
    assert(!s.party_layer_travel);
    s.party_layer_travel = true;
    BbSettings::Save();
    assert(Read(path).find("party_layer_travel=1\n") != std::string::npos);
    BbSettings::Load();
    assert(s.party_layer_travel);
    assert(bb_test_setenv("BB_PARTY_LAYER_TRAVEL", "0") == 0);
    BbSettings::Load();
    assert(!s.party_layer_travel);
    assert(bb_test_setenv("BB_PARTY_LAYER_TRAVEL", "") == 0);
    s.party_layer_travel = false;
    // 0.7.8 (CL-420d9f): the Chalice glyph pick list: this player's own, OFF by default, ini key + variable
    assert(bb_test_setenv("BB_PARTY_GLYPH_LIST", "") == 0);
    BbSettings::Load();
    assert(!s.party_glyph_list);
    s.party_glyph_list = true;
    BbSettings::Save();
    assert(Read(path).find("party_glyph_list=1\n") != std::string::npos);
    BbSettings::Load();
    assert(s.party_glyph_list);
    assert(bb_test_setenv("BB_PARTY_GLYPH_LIST", "0") == 0);
    BbSettings::Load();
    assert(!s.party_glyph_list);
    assert(bb_test_setenv("BB_PARTY_GLYPH_LIST", "") == 0);
    s.party_glyph_list = false;
    // 0.7.9 (CL-13f7d1): the Ritual Altar as a guest: this player's own, OFF by default, ini key + variable
    assert(bb_test_setenv("BB_PARTY_GUEST_ALTAR", "") == 0);
    BbSettings::Load();
    assert(!s.party_guest_altar);
    s.party_guest_altar = true;
    BbSettings::Save();
    assert(Read(path).find("party_guest_altar=1\n") != std::string::npos);
    BbSettings::Load();
    assert(s.party_guest_altar);
    assert(bb_test_setenv("BB_PARTY_GUEST_ALTAR", "0") == 0);
    BbSettings::Load();
    assert(!s.party_guest_altar);
    assert(bb_test_setenv("BB_PARTY_GUEST_ALTAR", "") == 0);
    s.party_guest_altar = false;
    // 0.8.1 (glyphdb081): Noxde's community glyph list: OFF by default, ini key + variable
    assert(bb_test_setenv("BB_CHALICE_GLYPHDB", "") == 0);
    BbSettings::Load();
    assert(!s.chalice_glyphdb);
    s.chalice_glyphdb = true;
    BbSettings::Save();
    assert(Read(path).find("chalice_glyphdb=1\n") != std::string::npos);
    BbSettings::Load();
    assert(s.chalice_glyphdb);
    assert(bb_test_setenv("BB_CHALICE_GLYPHDB", "0") == 0);
    BbSettings::Load();
    assert(!s.chalice_glyphdb);
    assert(bb_test_setenv("BB_CHALICE_GLYPHDB", "") == 0);
    s.chalice_glyphdb = false;
    // 0.8.3 (absol083): Absolution: OFF by default, ini key + variable
    assert(bb_test_setenv("BB_ABSOLUTION", "") == 0);
    BbSettings::Load();
    assert(!s.absolution);
    s.absolution = true;
    BbSettings::Save();
    assert(Read(path).find("absolution=1\n") != std::string::npos);
    BbSettings::Load();
    assert(s.absolution);
    assert(bb_test_setenv("BB_ABSOLUTION", "0") == 0);
    BbSettings::Load();
    assert(!s.absolution);
    assert(bb_test_setenv("BB_ABSOLUTION", "") == 0);
    s.absolution = false;
    s.party_kill_record = true;
    s.party_gather = true;
    s.party_key_items_summoned = true;
    BbSettings::Save();

    // The in-game menu's key rows (after Mrsuss60 90008b39): set, change and remove binding
    // lines, keep the rest of the file, bump the generation runtime_pad.c watches.
    const int generation = BbSettings::BindingsGeneration();
    BbSettings::WriteBindingLines({{"mkkey.cross", std::string("Q")}, {"mkkey.r3", std::string("")}});
    assert(BbSettings::BindingsGeneration() == generation + 1);
    auto lines = BbSettings::ReadLines("mkkey.");
    assert(lines.size() == 2 && lines[0].first == "mkkey.cross" && lines[0].second == "Q" &&
           lines[1].first == "mkkey.r3" && lines[1].second.empty());
    BbSettings::WriteBindingLines({{"mkkey.cross", std::string("Mouse X1,E")}});
    lines = BbSettings::ReadLines("mkkey.");
    assert(lines.size() == 2 && lines[0].second == "Mouse X1,E");
    BbSettings::WriteBindingLines({{"mkkey.cross", std::nullopt}, {"mkkey.r3", std::nullopt},
                                   {"mkkey.square", std::nullopt}});  // Default keys
    assert(BbSettings::ReadLines("mkkey.").empty());
    assert(Read(path).find("party_rendezvous=") != std::string::npos);  // the rest is kept
    // Model detail "Highest" (-2) left objects past their nearest detail distance undrawn
    // (Central Yharnam's corpses popped in and out): read as the game's own detail.
    const char lod_ini[] = "model_lod=-2\n";
    assert(bb_test_write_file(path, lod_ini, sizeof(lod_ini) - 1) == 0);
    BbSettings::Load();
    assert(BbSettings::Get().model_lod == 0);
    // texture_quality (Mrsuss60 8841db5b): auto by default; names read; unknown stays; key_ramp default on.
    BbSettings::Get().texture_quality = BbSettings::TqAuto;
    {
        const char tq_ini[] = "texture_quality=quarter\nkey_ramp=0\n";
        assert(bb_test_write_file(path, tq_ini, sizeof(tq_ini) - 1) == 0);
        BbSettings::Load();
        assert(BbSettings::Get().texture_quality == BbSettings::TqQuarter && !BbSettings::Get().key_ramp);
        const char tq_bad[] = "texture_quality=half\ntexture_quality=bogus\n";
        assert(bb_test_write_file(path, tq_bad, sizeof(tq_bad) - 1) == 0);
        BbSettings::Load();
        assert(BbSettings::Get().texture_quality == BbSettings::TqHalf);
    }
    std::remove(path);

    // 0.7.2 settings_rev 1: a 0.7.1 bbport.ini's party_rot=1 (the game wrote its old default at
    // every save) goes to 0 once; a later explicit 1 stays; a new file starts at the revision.
    {
        const char old_ini[] = "upscaler=fsr3\nparty_rot=1\nshow_fps=1\n";
        assert(bb_test_write_file(path, old_ini, sizeof(old_ini) - 1) == 0);
        BbSettings::Load();
        assert(!s.party_rot && s.settings_rev == BbSettings::kSettingsRev);
        std::string text = Read(path);
        assert(text.find("party_rot=0\n") != std::string::npos && text.find("party_rot=1") == std::string::npos &&
               text.find("settings_rev=2\n") != std::string::npos && text.find("show_fps=1\n") != std::string::npos);
        s.party_rot = true;  // the player turns it on again
        BbSettings::Save();
        BbSettings::Load();
        assert(s.party_rot && s.settings_rev == BbSettings::kSettingsRev);  // once only
        text = Read(path);
        assert(text.find("party_rot=1\n") != std::string::npos && text.find("settings_rev=2\n") != std::string::npos);
        std::remove(path);
        BbSettings::Load();  // no file: nothing to migrate (rot as it was), the revision is current
        assert(s.party_rot && s.settings_rev == BbSettings::kSettingsRev);
        BbSettings::Save();
        BbSettings::Load();
        assert(s.party_rot && Read(path).find("settings_rev=2\n") != std::string::npos);
    }
    // 0.8.2 settings_rev 2: Hold the screen until smooth is on by default; an old explicit 0 goes to 1
    // once, a v2 file's 0 stays, an old 1 or a missing key stays on, a new file starts at v2.
    {
        const char v1_zero[] = "party_settled_drop=0\nsettings_rev=1\n";
        assert(bb_test_write_file(path, v1_zero, sizeof(v1_zero) - 1) == 0);
        BbSettings::Load();
        assert(s.party_settled_drop && s.settings_rev == 2);
        assert(Read(path).find("party_settled_drop=1\n") != std::string::npos);
        s.party_settled_drop = false;  // the player turns it off again
        BbSettings::Save();
        BbSettings::Load();
        assert(!s.party_settled_drop && Read(path).find("settings_rev=2\n") != std::string::npos);
        const char none_zero[] = "party_settled_drop=0\n";  // no revision at all
        assert(bb_test_write_file(path, none_zero, sizeof(none_zero) - 1) == 0);
        BbSettings::Load();
        assert(s.party_settled_drop);
        const char v1_one[] = "party_settled_drop=1\nsettings_rev=1\n";
        assert(bb_test_write_file(path, v1_one, sizeof(v1_one) - 1) == 0);
        BbSettings::Load();
        assert(s.party_settled_drop && s.settings_rev == 2);
        std::remove(path);
        BbSettings::Load();  // fresh: default on, current revision
        assert(s.party_settled_drop && s.settings_rev == 2);
    }
    std::remove(path);
    std::puts("PASS: settings save keeps other keys, menu position, DHT rendezvous opt-in, poise clamp, 0.7.1 party switches, key binding lines, model detail -2 read as 0, 0.7.2 rot migration");
}
