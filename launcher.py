#!/usr/bin/env python3
"""Bloodborne PC (Windows) Launcher GUI."""

import json
import locale
import os
import hashlib
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

APP_DIR = Path(__file__).resolve().parent
# The port's version (VERSION at the repository root; the release has no such file).
PORT_VERSION = "0.8.2"
RUN_BAT = APP_DIR / "run.bat"
LOG_FILE = APP_DIR / "launcher.log"
LOG_DIR = APP_DIR / "logs"
LOG_KEEP = 20
SETTINGS_FILE = APP_DIR / "launcher_settings.json"
UPDATE_CACHE_FILE = APP_DIR / "launcher_update_check.json"  # scripts/update_check.py, 6 h
PATCHES_XML = APP_DIR / "patches" / "Bloodborne.xml"
DEFAULT_GAME = Path(os.environ.get("BB_GAME_DIR", "../CUSA03173"))

WINDOW_MODE_CHOICES = ["Windowed", "Borderless", "Fullscreen"]
FPS_CHOICES = ["uncap", "60", "90", "120", "144", "30"]
# BB_FPS values the FPS patches know; any other target is the uncapped preset with BB_FPS_LIMIT (as the
# test harness does for 120): the hooks and the live clock pace to it.
FPS_PRESET_VALUES = ("uncap", "60", "90", "30")
RES_CHOICES = ["From in-game menu", "1280x720", "1920x1080", "2560x1440", "3840x2160"]
# Earlier name of RES_CHOICES[0] in saved settings
LEGACY_RES_DEFAULT = "Default (1080p)"
TIMEOUT_CHOICES = ["0 (no limit)", "10", "30", "60", "120", "300", "600"]
ANISO_CHOICES = [
    ("16x", "16", "16x anisotropic filtering of scene textures (recommended)"),
    ("8x", "8", "8x anisotropic filtering"),
    ("4x", "4", "4x anisotropic filtering"),
    ("2x", "2", "2x anisotropic filtering"),
    ("Off", "0", "Game's default anisotropic filtering (no override)"),
]

# Motion blur resolution (0.6.2's "Volumetric effects"; idea from a playtester): the game's
# half-resolution motion blur buffers. A game setting: bbport.ini volumetric_res (System > Game Settings > Display),
# read and written by the launcher. (label, value); "In-game setting" was a launcher-only choice.
VOLUMETRIC_LEGACY_INGAME = "In-game setting"
VOLUMETRIC_CHOICES = [
    ("Game default (half)", "0"),
    ("2x pixels", "1"),
    ("Full resolution", "2"),
]
# (label, BB_PREUPLOAD value); "" keeps run.bat's default (1)
PREUPLOAD_CHOICES = [("Normal", ""), ("Full (~3 GB more VRAM, 12 GB+ GPU)", "2"), ("Off", "0")]
# (label, BB_FRAMES_AHEAD value): guest frames the GPU thread may run ahead of the display
FRAMES_AHEAD_CHOICES = [("2 (smooth, default)", "2"), ("1 (lowest input lag)", "1"), ("3 (smoothest)", "3")]
DEFAULT_DISPLAY = "Primary (default)"
DEFAULT_GAMEPAD = "Any (default)"
GPU_CAPS = APP_DIR / "out" / "bb-gpu-capabilities.exe"
ZSTDPACK = APP_DIR / "out" / "bb-zstdpack.exe"  # zstd081: the one-time game file converter (tools/zstdpack)
MAX_LOG_LINES = 5000
VK_NOISE = "<Warning> vk_instance.cpp"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Party co-op (docs/PARTY_COOP_PLAN.md): (label, BB_PARTY value); "" = off (BB_PARTY unset)
PARTY_MODES = [("Off", ""), ("Host a party", "host"), ("Join a party", "join")]
PARTY_MAX_CHOICES = ["2", "3", "4"]
# 0.8.0 (CL-10e56b): with "Large parties" on. 6 is offered only once a 6-game run has passed (docs/party/six_players.md section 10):
# 6 is offered (experimental, only under Large parties) since fpi6 + fp6j + fp6k pass (round 7); fp6 (travel, boss) is a manual playtest item.
PARTY_SIX_PROVEN = True
PARTY_MAX_CHOICES_LARGE = PARTY_MAX_CHOICES + ["5"] + (["6"] if PARTY_SIX_PROVEN else [])
PARTY_DEFAULT_PORT = 9307
PARTY_DEFAULT_STUN = "stun.l.google.com:19302"
PARTY_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
# BBP3- (or the older BBP2- / BBP1-) + Crockford base32 groups (I/L/O accepted as aliases of 1/1/0,
# U is never used). party_code.h has the layouts.
PARTY_CODE_RE = re.compile(r"^BBP[123IL](-[0-9A-HJ-NP-TV-Z]+)+$", re.IGNORECASE)
PARTY_CODE_PREFIXES = ("BBP1", "BBPI", "BBPL", "BBP2", "BBP3")
# Shown wherever a code is asked for or shown (party_code.h PARTY_CODE_EXAMPLE): an Internet code
# with a password; without one it is 3 characters longer, a LAN code 5 shorter.
PARTY_CODE_EXAMPLE = "BBP3-NJR0-E43N-WWN9-2C2P"
PARTY_LAN_CODE_EXAMPLE = "BBP3-PAJY-EAMH-7TD"
PARTY_HOSTPORT_RE = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+):(\d{1,5})$")
MP_INSTANCES = APP_DIR / "tools" / "mp" / "instances.py"
PARTY_GUIDE = APP_DIR / "docs" / "PARTY.md"
# The Party Rules / My Party tabs' combos: (label, env value); the first entry is the game's default.
PARTY_START_CHOICES = [("After the prologue (recommended)", "prologue_solo"), ("Right away", "immediate")]
PARTY_INSIGHT_CHOICES = [("Same as the host (default)", "parity"), ("Full bonus", "full"),
                         ("Game's own (+1 only)", "0")]
# 0.7.7 (CL-2eec68): which party messages show; splitscreen mode turns All into Errors only (party_splitscreen_rules.h)
PARTY_MESSAGES_CHOICES = [("All (default)", "all"), ("Errors only", "errors"), ("Off", "off")]
PARTY_BACKUP_MINUTES_CHOICES = ["5", "10", "15", "30", "60", "0"]  # 0 = only at the start
PARTY_BACKUP_KEEP_CHOICES = ["5", "10", "20", "50", "100"]
# Party logging (docs/party/logging.md): BB_PARTY_LOG level and BB_PARTY_LOG_AREAS.
PARTY_LOG_LEVELS = [("Normal", ""), ("Verbose", "verbose"), ("Trace", "trace")]
PARTY_LOG_AREAS = [("net", "Network / link"), ("summon", "Summons / joins"), ("travel", "Travel / loads"),
                   ("death", "Deaths / bloodstains"), ("items", "Items / drops"),
                   ("flags", "Flags / NPCs / events"), ("dialog", "Dialogs / prompts")]
# On/off party options: (settings key, environment variable, default = the game's default).
# Every one is written as 1 / 0 while party mode is on and unset while it is off.
PARTY_HELP_SHORT = ("How to play together: the host picks Host a party and starts the game, then sends the "
                    f"code shown under Internet code (like {PARTY_CODE_EXAMPLE}) to the friends. Each friend "
                    "picks Join a party, pastes the code and starts the game. Everyone needs the same game version (1.09), the same "
                    "gameplay patches and mods and the same Max players. Click for the full steps.")
PARTY_HELP = f"""Party co-op lets 2 to 4 players play the campaign together. It is still in development: it has been tested on one PC, between two PCs on a LAN and over the Internet between two PCs (one 2.5-hour session so far) - expect bugs.

You can also start a party without the launcher: in the game's title screen, Party (New / Join / Continue party game). That is the recommended way; this tab does the same.

HOST
1. Party tab: Mode = Host a party, enter your name. Max players: 3 is the game's normal limit. Optional: a Password (every player enters the same one; it also makes the code shorter).
2. Launch the game and allow the Windows Firewall prompt once. When the game is hosting, your codes appear under Internet code (friends elsewhere), like {PARTY_CODE_EXAMPLE}, and LAN code (players on your own network, same router), like {PARTY_LAN_CODE_EXAMPLE}. Click Copy next to one and send it to your friends.
3. Leave UPnP on. If friends cannot connect, forward the port (default 9307, UDP and TCP) to this PC in your router, or use a VPN such as Tailscale and give them your VPN address as host:port.

JOIN
1. Party tab: Mode = Join a party, enter your name, click Paste next to Party code (the host's code, like {PARTY_CODE_EXAMPLE}). At the host's home, use its LAN code.
2. Enter the host's Password, if it set one, and pick the same Max players as the host.
3. Launch the game after the host's game is running.

IN THE GAME
- Everyone creates a character and plays the short prologue in their own world (until the first visit to the Hunter's Dream and taking a weapon). After that the host's game summons the others automatically (no bells or Insight needed).
- Story progress, boss kills, lamps, shortcuts, items from the host's world and cutscenes are shared with the guests' own saves.
- If a game crashes, it restarts by itself and rejoins the party.

IF JOINING FAILS
- "version mismatch": the bbport build, the game files or params, gameplay patches, gameplay mods, party options or Max players differ from the host's. The message says which and what to do, and names the host's bbport version and yours. The launcher says when a new version is out.
- "wrong password or party code": copy the code again; check the Password field on both sides.
- Nothing happens: the host's port is not reachable. See step 3 for the host.

Saves: the party plays from user\\savedata_party and backs it up to user\\save_backups (README.txt there explains restoring a backup). Right before every party session the game also copies both save folders to user\\save_backups\\party_sessions: "Undo last party session" on this tab puts them back (it shows what it replaces first and keeps your current saves, so the undo can be undone). After a session the launcher checks the party save and offers the undo if something looks wrong.

The full guide is docs\\PARTY.md."""
PARTY_SWITCHES = [
    ("party_restart", "BB_PARTY_RESTART", True),
]
# The party gameplay switches, game settings in bbport.ini (also on the game's System pages Deaths &
# revives, World & PvP, Shared world, Story & dialogue, Party rewards; bbport_settings PartySwitches):
# (bbport.ini key = the launcher_settings.json key before 0.7.0, the variable the launcher set until
# then, the game's default; 0.7.1's: the variable that overrides the ini). The launcher sets no
# variable for them (an explicit BB_PARTY_* still wins).
PARTY_INI_SWITCHES = [
    ("party_host_revive", "BB_PARTY_B2_HOST_REVIVE", True),
    ("party_host_limbo_revive", "BB_PARTY_HOST_LIMBO_REVIVE", True),
    ("party_guest_revive_inplace", "BB_PARTY_GUEST_REVIVE_INPLACE", True),
    ("party_guest_respawn", "BB_PARTY_GUEST_RESPAWN", True),
    ("party_guest_refill", "BB_PARTY_GUEST_REFILL", True),
    ("party_chalice_rejoin", "BB_PARTY_CHALICE_REJOIN", True),
    ("party_guest_mark", "BB_PARTY_GUEST_MARK", True),
    ("party_full_rewards", "BB_PARTY_FULL_REWARDS", True),
    ("party_items", "BB_PARTY_ITEMS", True),
    ("party_grant_bells", "BB_PARTY_GRANT_BELLS", True),
    ("party_open_world", "BB_PARTY_OPEN_WORLD", True),
    ("party_progress", "BB_PARTY_PROGRESS", True),
    ("party_progress_npc", "BB_PARTY_PROGRESS_NPC", True),
    ("party_story", "BB_PARTY_STORY", True),
    ("party_story_mirror", "BB_PARTY_STORY_MIRROR", True),
    # 0.7.1 (no launcher_settings.json key before: nothing to migrate, INI_SYNC_REV stays)
    ("party_kill_record", "BB_PARTY_KILL_RECORD", True),
    ("party_gather", "BB_PARTY_GATHER", True),
    ("party_npc_mirror", "BB_PARTY_NPC_MIRROR", True),
    # 0.7.3: covenant outcomes per player (the host's rule; System > Party Settings > Party rules: World)
    ("party_covenant_per_player", "BB_PARTY_COVENANT_PER_PLAYER", True),
    # 0.7.3 (D11): NPC hunters fight the whole party (the host's rule; System > Party Settings > Party rules: World)
    ("party_npc_fights", "BB_PARTY_NPC_FIGHTS", True),
    # 0.7.7: bosses share their attention between the players in reach (the host's game acts)
    ("party_boss_share", "BB_PARTY_BOSS_SHARE", True),
    # 0.7.3: a Snatcher grabbing a guest takes the whole party to the Hypogean Gaol (the host's rule;
    # System > Deaths & revives)
    ("party_any_kidnap", "BB_PARTY_ANY_KIDNAP", True),
    # 0.7.5: Party starts = skip the prologue (the host's rule; System > Party Settings > Party rules: Phantoms)
    ("party_skip_prologue", "BB_PARTY_SKIP_PROLOGUE", False),
    # 0.7.5: level sync and the phantom health cut (the host's rules; System > Party Settings > Party rules: Phantoms)
    ("party_level_sync", "BB_PARTY_LEVEL_SYNC", True),
    ("party_phantom_hp", "BB_PARTY_PHANTOM_HP", True),
    # 0.7.6: full health in PvP (the host's rule; System > Party Settings > Party rules: PvP & lamps)
    ("party_pvp_full_hp", "BB_PARTY_PVP_FULL_HP", True),
    # 0.7.6: a world boss's item drop also goes to the guests (the host's rule; System > Party Settings > Party rules: Rewards)
    ("party_boss_drops", "BB_PARTY_BOSS_DROPS", True),
    ("party_key_view", "BB_PARTY_KEY_VIEW", True),
    ("party_key_items_summoned", "BB_PARTY_KEY_ITEMS_SUMMONED", True),
    # 0.7.2: rot (the death debuff, OFF by default since 0.7.2: an unset key is off, a saved value
    # stays) and what else cleanses it (the host's rules; System > Party Settings > Party rules: Rot)
    ("party_rot", "BB_PARTY_ROT", False),
    ("party_rot_cleanse_boss", "BB_PARTY_ROT_CLEANSE_BOSS", True),
    ("party_rot_cleanse_killer", "BB_PARTY_ROT_CLEANSE_KILLER", True),
    ("party_rot_cleanse_echoes", "BB_PARTY_ROT_CLEANSE_ECHOES", True),
    ("party_rot_extra", "BB_PARTY_ROT_EXTRA", False),
    # 0.7.3: lamp travel voting (the host's rule, OFF by default; System > Party Settings > Party rules: World)
    ("party_travel_vote", "BB_PARTY_TRAVEL_VOTE", False),
    # 0.7.7 (CL-a3a9e6): guests may gather the party too (the host's rule, OFF by default; System > Party Settings > Party rules: Travel)
    ("party_guest_gather", "BB_PARTY_GUEST_GATHER", False),
    # 0.7.7 (CL-48ee07): a Chalice Dungeon lamp lists the dungeon's lit lamps for the party (the host's rule, OFF by default)
    ("party_layer_travel", "BB_PARTY_LAYER_TRAVEL", False),
    # 0.7.8 (CL-420d9f): the Ritual Altar's Chalice Glyph pick list (this player's own, OFF by default)
    ("party_glyph_list", "BB_PARTY_GLYPH_LIST", False),
    # 0.7.9 (CL-13f7d1): a summoned guest can use the Ritual Altar in the host's Dream (this player's own, OFF by default)
    ("party_guest_altar", "BB_PARTY_GUEST_ALTAR", False),
    # 0.8.1 (glyphdb081): Noxde's community Chalice glyph list at the Ritual Altar (OFF by default; the launcher fetches it)
    ("chalice_glyphdb", "BB_CHALICE_GLYPHDB", False),
    # 0.7.9 (gdrf079): the host's empty room stays open for a restarted guest's title join (the host's own, ON: a bug fix)
    ("party_title_room_hold", "BB_PARTY_TITLE_ROOM_HOLD", True),
    # 0.8.3 (absol083): Absolution: NPCs turned hostile by the player's hits calm down at a Dream waking (solo and party, OFF)
    ("absolution", "BB_ABSOLUTION", False),
]
# Party checkboxes that are one bbport.ini key each, outside PARTY_INI_SWITCHES (read again with the
# other game settings; written one key at a time): (key, the game's default).
PARTY_INI_FLAGS = [
    ("party_hud", True), ("party_name_tags", True), ("party_glow_off", True), ("party_npc_talk", True),
    ("party_pings", True), ("party_chat", False), ("party_chat_receive", True), ("party_name_colours", False), ("party_look_sync", False), ("party_parallel_follow", True), ("party_settled_drop", True), ("party_load_beside", True), ("party_quick_rejoin", True), ("party_nw_direct", False), ("party_map_marks", False), ("party_cheat_watch", False), ("party_hud_ping", True), ("party_through_walls", False), ("party_stain_marker", False),
    ("party_friendly_fire", False), ("party_share_lamps", True), ("party_guests_bring_lamps", False),
    # 0.7.3 (launchtabs): rows the game's menus had and the launcher had not
    ("party_toasts", True), ("party_conn_warnings", True), ("party_guest_lamps", True),
    # 0.7.8: hateful member names shown masked on this PC; ON by default (safety)
    ("party_hide_bad_names", True),
    ("party_item_notices", True),
    # 0.7.8 (CL-63e235): give items to a party member, off by default (System > Party Settings > My party: Giving)
    ("party_give_items", False),
    # 0.7.9 (CL-1b3b98): give weapons and armor (with upgrade level and blood gems), off by default
    ("party_give_gear", False),
    # 0.7.7 (CL-2eec68): splitscreen mode, off by default (System > Party Settings > My party: Splitscreen)
    ("party_splitscreen", False),
    # 0.7.7 (CL-adeb50): a guest pauses the automatic joining, off by default (System > Party Settings > Party > Stay in my world)
    ("party_stay", False),
]

# ---- The party settings tabs (0.7.3, user request): the Party tab holds hosting / joining /
# connection; these two hold the party's settings, one table entry per row (build_party_settings_tab).
#  - PARTY_RULES_TAB ("Party Rules", the game's System > Party Settings > Party rules: ... pages): what the HOST decides
#    for the whole party - the party_balance Rules sent to every guest (party_status HostRule,
#    friendly fire, shared lamps); a guest sees the host's values read-only in the game.
#  - MY_PARTY_TAB ("My Party", System > Party Settings > My party: ...): what each player chooses for itself (its
#    screen, notices, what it gets as a guest, story sync, saves).
# A section: (column, row, title, rows). A row:
#   ("check", key, label, tooltip)            a checkbox: a PARTY_SWITCHES / PARTY_INI_SWITCHES key
#   ("check", key, label, tooltip, needs)     (saved with the party rules) or a PARTY_INI_FLAGS key
#                                             (its own bbport.ini key); `needs`: greyed while the
#                                             checkbox of that key is off
#   ("combo", var attribute, label, choices, tooltip, width)   a combobox, saved with the party rules
# New rows: add the key to PARTY_INI_SWITCHES (or PARTY_INI_FLAGS) and one row here.
PARTY_RULES_TAB_TITLE = "Party Rules"
PARTY_RULES_TAB_INTRO = ("The host's rules for the whole party: they apply when you host. When you join a party, "
                         "the host's settings count and yours are kept for when you host (in the game a guest "
                         "sees the host's read-only, System > Party Settings > Party rules). Lamps, Hunter's Mark, full rewards, "
                         "boss Insight and Party starts are read once at start: they must match the host's. "
                         "Enemy scaling: in the game, System > Party Settings > Party rules: Enemies.")
PARTY_RULES_TAB = [
    (0, 1, "World", [
        ("check", "party_kill_record", "Enemies stay dead",
         "An enemy the party killed is dead on every player's game: a kill across an area border "
         "reaches the others, and an enemy that comes back alive when its area loads again as you "
         "walk is put down again. Only a rest or a party wipe brings enemies back. The host's "
         "setting; guests follow it. Off: a kill another player did not see can leave the enemy "
         "standing on their game. Default: on (bbport.ini party_kill_record; in the game: System > Party Settings > Party rules: World)."),
        ("check", "party_gather", "Host can gather the party",
         "Lets the host bring every guest to it with System > Party Settings > Party > Gather the party (each guest "
         "is asked first and may say no). The host's setting. Off: the row says gathering is off. "
         "Default: on (bbport.ini party_gather; in the game: System > Party Settings > Party rules: World)."),
        ("check", "party_npc_mirror", "NPCs as in the host's world",
         "An NPC that is gone from the host's world (moved on by a story event, such as the one "
         "at the clinic's door) is gone for the guests too. The host's setting; guests follow it. "
         "Default: on (bbport.ini party_npc_mirror; in the game: System > Party Settings > Party rules: World)."),
        ("check", "party_covenant_per_player", "Covenant outcomes per player",
         "How the covenant quests end stays in each player's own world and save: Alfred killing "
         "Queen Annalise, her revival, Valtr's death and the other covenant leaders' fates. While "
         "you are summoned the host's world shows the host's state; nothing of it reaches your "
         "save, and nothing of yours reaches the host's. Lamps, bosses, doors and other quests "
         "stay shared. The host's setting; guests follow it. Off: covenant outcomes are shared like "
         "other NPC quests. Default: on (bbport.ini party_covenant_per_player; in the game: "
         "System > Party Settings > Party rules: World)."),
        ("check", "party_travel_vote", "Party votes on travel",
         "A party travel by lamp, headstone or Hunter's Mark only happens when every member votes yes: "
         "each one gets the game's YES / NO question. One no, or no answer within 20 s, cancels it "
         "and everyone is told who said no or did not answer. The host's setting; guests see it. "
         "Default: off (bbport.ini party_travel_vote; in the game: System > Party Settings > Party rules: World)."),
        ("check", "party_npc_fights", "NPC hunters fight the whole party",
         "A story NPC hunter who turns on the host (Alfred, the blood-drunk Eileen, Valtr, the "
         "DLC hunters) turns on the guests too (Brador should show for guests too; not tried yet): "
         "everyone sees and fights the same hunter, and its death counts for all. The host's "
         "setting; guests follow it. Default: on (bbport.ini party_npc_fights; in the game: "
         "System > Party Settings > Party rules: World)."),
    ]),
    (0, 2, "Deaths", [
        ("check", "party_host_limbo_revive", "Get up after a boss kill",
         "When you die in a boss fight and the others kill the boss, you get up right there in "
         "the arena (where you fell, or beside a living hunter), with no loading screen; your "
         "Blood Echoes stay in your bloodstain. Host and guests alike; the host's setting. Off: a host's death "
         "takes the whole party's respawn loading screen at the host's lamp, a guest gets up "
         "at the host's lamp. "
         "Default: on (bbport.ini party_host_limbo_revive; in the game: System > Party Settings > Party rules: Deaths)."),
        ("check", "party_host_revive", "Host gets up without a loading screen",
         "When the host dies, it gets up at its lamp in the loaded area with no loading screen for "
         "anyone (a lamp in another area: the host loads alone). Off: the whole party gets the "
         "respawn loading screen. Host's setting. Default: on (bbport.ini party_host_revive; in "
         "the game: System > Party Settings > Party rules: Deaths)."),
        ("check", "party_any_kidnap", "Anyone can be abducted",
         "When a Snatcher grabs a guest in the host's world, the whole party is taken to the "
         "Hypogean Gaol in Yahar'gul, just as when the host is grabbed: one loading screen for "
         "everyone, all of you wake up in the cell together. Only the first kidnap of the host's "
         "world does this, as in the game. The host's setting; guests follow it. Off: only a "
         "grabbed host takes the party there, a grabbed guest just dies. The waking scene plays "
         "for everyone either way. Default: on (bbport.ini party_any_kidnap; in the game: "
         "System > Party Settings > Party rules: Deaths)."),
        ("check", "party_guest_revive_inplace", "Get up without a loading screen",
         "A guest who dies gets up at the host's lamp right away, with no loading screen (after a "
         "fall: the respawn load). Off: every death takes the respawn loading screen. Applies to "
         "you while you are a guest. Default: on (bbport.ini party_guest_revive_inplace; in the "
         "game: System > Party Settings > Party rules: Deaths)."),
        ("check", "party_guest_respawn", "Respawn at the host's lamp",
         "A guest who dies comes back at the host's last lamp and is summoned again, instead of "
         "being sent home to their own world. The host's rule: guests follow it. "
         "Default: on (bbport.ini party_guest_respawn; in the game: System > Party Settings > Party rules: Deaths)."),
        ("check", "party_guest_refill", "Refill vials and bullets",
         "Guests get their Blood Vials and Quicksilver Bullets refilled when the host rests at a "
         "lamp, dies or travels to the Dream, as the host does. Applies to you while you are a "
         "guest. Default: on (bbport.ini party_guest_refill; in the game: System > Party Settings > Party rules: Deaths)."),
    ]),
    (0, 3, "Phantoms", [
        ("check", "party_level_sync", "Level sync",
         "As in Bloodborne's own co-op: a hunter whose level is above the host's range is scaled "
         "down while it plays in the host's world - less maximum health and stamina, less defence "
         "and resistance - and gets a blue icon by its name. Anyone can still join at any level. "
         "The host's setting; guests follow it. Off: everyone keeps full stats. Default: on "
         "(bbport.ini party_level_sync; in the game: System > Party Settings > Party rules: Phantoms)."),
        ("check", "party_phantom_hp", "Phantom health cut",
         "As in Bloodborne's own co-op: hunters who join a party have 30 % less maximum health. "
         "The host's setting; guests follow it. Off: full maximum health for everyone. Default: on "
         "(bbport.ini party_phantom_hp; in the game: System > Party Settings > Party rules: Phantoms)."),
        ("check", "party_skip_prologue", "Skip the prologue (new characters)",
         "A NEW character (one that has not finished the prologue) skips the clinic and the first "
         "Hunter's Dream visit: the prologue's story flags are set, the starting weapons are given "
         "(Saw Cleaver and Hunter Pistol - no choice at the messengers), and the hunter appears at "
         "the Central Yharnam lamp, ready for the party. Characters past the prologue are never "
         "touched. The host's setting; guests follow it. Off: the prologue is played as in the "
         "game. Default: off (bbport.ini "
         "party_skip_prologue; in the game: System > Party Settings > Party rules: Phantoms)."),
    ]),
    (1, 1, "PvP & lamps", [
        ("check", "party_friendly_fire", "Friendly fire / PvP",
         "Host only: party members can hurt each other, both ways, like invaders (ERSC's "
         "Judicator's Rulebook). A party kill is a normal party death; the killer gets no "
         "Echoes or Insight. Your setting is the party's rule: guests see it and get a notice "
         "when you switch it. Also in the game: System > Party Settings > Party rules: PvP & lamps (live). Default: off "
         "(bbport.ini party_friendly_fire)."),
        ("check", "party_pvp_full_hp", "    Full health in PvP",
         "Host only: while friendly fire is on, hunters who joined your world keep their full "
         "maximum health (the game's 30 % phantom health cut is lifted), so a duel is fair. "
         "Switching friendly fire on or off keeps each hunter's health at the same fraction of the "
         "new maximum (half stays half, full stays full; nobody is healed or hurt by the switch). "
         "Needs Friendly fire / PvP. Off: the Phantom health cut applies in PvP too. Your setting is "
         "the party's rule. Also in the game: System > Party Settings > Party rules: PvP & lamps. Default: on "
         "(bbport.ini party_pvp_full_hp).", "party_friendly_fire"),
        ("check", "party_share_lamps", "Shared lamps",
         "Host only: a lamp any party member lights in your world is lit for everyone, in "
         "each member's own save too, and your lamps reach the guests' saves. Your setting "
         "is the party's rule. Also in the game: System > Party Settings > Party rules: PvP & lamps (Shared lamps). "
         "Default: on (bbport.ini party_share_lamps)."),
        ("check", "party_guests_bring_lamps", "Guests bring their lamps",
         "Host only: a joining guest's lamps from its own world light up in yours too "
         "(needs Shared lamps). Off: your world keeps its own lamps; any lamp a party "
         "member lights in it is saved for everyone. Your setting is the party's rule. "
         "Also in the game: System > Party Settings > Party rules: PvP & lamps. Default: off (bbport.ini "
         "party_guests_bring_lamps)."),
        ("check", "party_layer_travel", "Chalice layer travel",
         "Host only: at your Chalice Dungeon lamp the travel list shows the dungeon's other unlocked lamps "
         "(layers) next to the Hunter's Dream, and your choice takes the party along: the guests "
         "are summoned back in next to you (a guest without a dungeon of its own runs the same lamp warp itself). Default: off (bbport.ini party_layer_travel; in the game: System > Party Settings > Party rules: PvP & lamps)."),
    ]),
    (1, 2, "Rot", [
        ("check", "party_rot", "Rot on death",
         "Each death stacks one penalty, picked at random, up to 5: max HP -10 %, max stamina -10 %, "
         "stamina costs +10 %, rally -15 % or item discovery -10. Resting at a lamp (even just "
         "opening its travel menu) or levelling up cleanses it. The host's setting counts for the "
         "whole party. Default: off (bbport.ini party_rot; in the game: System > Party Settings > Party rules: Rot)."),
        ("check", "party_rot_cleanse_boss", "    A boss kill cleanses it",
         "When a boss dies, every party member in the host's world loses all their rot, "
         "alive or dead in that fight. Needs Rot on death. Default: on (bbport.ini "
         "party_rot_cleanse_boss; in the game: System > Party Settings > Party rules: Rot).", "party_rot"),
        ("check", "party_rot_cleanse_killer", "    Killing your killer cleanses it",
         "When the enemy that killed you dies (anyone in the party may kill it), you lose "
         "the rot of that death. A fall or a trap has no killer; a rest brings the killer "
         "back. Needs Rot on death. Default: on (bbport.ini party_rot_cleanse_killer; in "
         "the game: System > Party Settings > Party rules: Rot).", "party_rot"),
        ("check", "party_rot_cleanse_echoes", "    Retrieving your Blood Echoes cleanses it",
         "Picking up your bloodstain removes the rot of the death that dropped it (not a "
         "second time if your killer already died). Needs Rot on death. Default: on "
         "(bbport.ini party_rot_cleanse_echoes; in the game: System > Party Settings > Party rules: Rot).", "party_rot"),
        ("check", "party_rot_extra", "    Death may slow stamina recovery",
         "A death may also add a stack that takes 15 % of the stamina you get back (the bar "
         "refills slower). Host's rule. Needs Rot on death. Default: off (bbport.ini "
         "party_rot_extra; in the game: System > Party Settings > Party rules: Rot).", "party_rot"),
    ]),
    (1, 3, "Travel", [
        ("check", "party_guest_lamps", "Guests use lamps",
         "Guests may use lamps and the Dream's headstones; the host leads and the whole party "
         "travels. After a restart. Default: on (bbport.ini party_guest_lamps; in the game: "
         "System > Party Settings > Party rules: Travel)."),
        ("check", "party_guest_mark", "Guests can use Hunter's Mark",
         "Lets a guest use the Hunter's Mark (and Bold Hunter's Mark). Like a lamp it asks "
         "\"Travel with the party?\": alone to your own last lamp, or the party to the host's. "
         "Off: guests cannot use it, as in the normal game. Default: on (bbport.ini party_guest_mark; "
         "in the game: System > Party Settings > Party rules: Travel)."),
        ("check", "party_open_world", "Open world (no co-op area walls)",
         "Removes the walls the game puts on area borders while a helper is in your world, "
         "so the party can walk anywhere the host can. Off: the game's walls stay. Keep it the "
         "same for everyone. Default: on (bbport.ini party_open_world; in the game: System > Party Settings > Party rules: Travel)."),
        ("check", "party_guest_gather", "Guests can gather the party",
         "Lets a guest bring the host and the other guests to it with System > Party Settings > Party > Gather the party "
         "(each one is asked first and may say no; only players in the same area as the guest are moved, "
         "never through a loading screen). The host's setting; guests only see the row while it is on. "
         "Default: off (bbport.ini party_guest_gather; in the game: System > Party Settings > Party rules: Travel)."),
        ("check", "party_chalice_rejoin", "Stay in the host's Chalice Dungeon",
         "A guest who dies in the host's Chalice Dungeon gets up beside the party there. A guest "
         "pulled out of the dungeon by a death or a forced trip (a scripted warp, a host's trip it "
         "could not follow) goes back to their own world and is summoned into the dungeon again "
         "automatically. A guest who chose to leave (\"alone\" at a lamp, their own Hunter's Mark) "
         "stays out until they press Party > Rejoin. The host's rule: guests follow it. Default: on "
         "(bbport.ini party_chalice_rejoin; in the game: System > Party Settings > Party rules: Travel)."),
        ("check", "party_story_mirror", "    Play them live with the host",
         "A guest in the host's world watches the cutscene at the same time as the "
         "host. Off: the guest sees it later, back in their own world. The host's "
         "rule (a guest also needs Share cutscenes and endings on). Default: on (bbport.ini party_story_mirror; "
         "in the game: System > Party Settings > Party rules: Travel)."),
    ]),
    (1, 4, "Rewards", [
        ("check", "party_full_rewards", "Full rewards for guests",
         "Guests get the full Blood Echoes for kills and bosses and the full enemy drops, like the "
         "host. Off: the game's co-op rules (half echoes, only vials and bullets drop). Applies "
         "to you while you are a guest. Default: on (bbport.ini party_full_rewards; in the game: "
         "System > Party Settings > Party rules: Rewards)."),
        ("check", "party_boss_drops", "Boss drops for guests",
         "Host only: the item a world boss drops for you (Kin Coldblood from Rom, ...) is given to "
         "every guest who is there when the boss dies, too, once, in their own save. Key and unique "
         "items already reach every guest and are not given twice. Your setting is the party's rule; "
         "guests see it. Off: guests get only what the game gives them. Default: on "
         "(bbport.ini party_boss_drops; in the game: System > Party Settings > Party rules: Rewards)."),
        ("combo", "party_insight_var", "Insight for bosses:", [c[0] for c in PARTY_INSIGHT_CHOICES],
         "Insight a guest gets when the host kills a boss. Same as the host: the guest ends up with "
         "the same Insight the host got for that boss. Full bonus: that much on top of the game's own "
         "+1. Game's own: only the +1 the game gives a helper. "
         "Default: Same as the host (bbport.ini party_guest_insight=parity|full|0; in the game: "
         "System > Party Settings > Party rules: Rewards).", 24),
    ]),
]
MY_PARTY_TAB_TITLE = "My Party"
MY_PARTY_TAB_INTRO = ("Your own party settings: what you see on your screen, what the party brings into your own save "
                      "and items, and your saves. Each player chooses them for itself (in the game: System > Party Settings > My party).")
MY_PARTY_TAB = [
    (0, 1, "Bosses", [
        ("check", "party_boss_share", "Bosses share their attention",
         "In a party boss fight the boss turns on each player within reach in turn (about every eight "
         "seconds) instead of keeping to the first one or the nearest, so a guest who fights from a "
         "few metres further is attacked too. Takes effect when you host. Default: on (bbport.ini "
         "party_boss_share; in the game: System > Party Settings > My party: Bosses)."),
    ]),
    (1, 1, "Chalice", [
        ("check", "party_glyph_list", "Chalice glyph list",
         "At the Ritual Altar, Search by Chalice Glyph first shows a list of the party's glyphs to pick from "
         "(your own dungeons, the guests' dungeons and the shipped patches/chalice_glyphs.json), then the code "
         "keyboard: typing a code still works. Pick one and the whole party enters that dungeon together. "
         "Your own setting. Default: off (bbport.ini party_glyph_list; in the game: System > Party Settings > My party: Chalice)."),
        ("check", "chalice_glyphdb", "Community Chalice glyphs (Noxde's list)",
         "The Ritual Altar's Search by Chalice Glyph lists about 200 community glyphs (farming, equipment, blood gems, "
         "testing) to pick from, solo or as the party's host; the dungeon is made the game's own way. The list is Noxde's "
         "\"Add dungeons to Bloodborne save\" (Nexus mod 121, https://gist.github.com/Noxde/a29f699f4175bf315d9bd4baeebefb66): "
         "only while this is on, the launcher downloads it from GitHub when it is missing or a week old and keeps it in your "
         "user folder; it is never part of bbport. Works offline once downloaded. Credit: Noxde. "
         "Default: off (bbport.ini chalice_glyphdb; in the game: System > Party Settings > My party: Chalice)."),
        ("check", "party_guest_altar", "Ritual Altar as a guest",
         "While you are a guest in the host's Hunter's Dream, the Ritual Altar answers you too: conduct a Chalice ritual "
         "with your own chalice and materials. The dungeon lands in your own save and the party can enter it. "
         "Your own setting. Default: off (bbport.ini party_guest_altar; in the game: System > Party Settings > My party: Chalice)."),
    ]),
    (1, 1, "Names", [
        ("check", "party_hide_bad_names", "Hide offensive names",
         "Hateful names (slurs, hate codes, hostile phrases about groups of people) are shown as Hunter and a short "
         "code on your screen: in the party list, the games found and the party notices. Only how you see them; the "
         "Nightwatch VPN lobby does the same for everyone. Your own setting. Default: on, unlike most new party "
         "features, for safety (bbport.ini party_hide_bad_names; in the game: System > Party Settings > My party: Names)."),
        ("check", "party_look_sync", "Share look changes",
         "When your appearance data changes (the Dream's mirror or any editor), the other players "
         "rebuild your hunter from the new look at once, without a reload. Also in the game: "
         "System > Party Settings > My party: Names. Default: off (bbport.ini party_look_sync)."),
    ]),
    (0, 1, "Display", [
        ("check", "party_hud", "Party HUD",
         "Your companions' names and health in the bottom left corner of the game, "
         "greyed while they are not in your world; on the same map their distance, a "
         "direction arrow and a name tag above them. Never shown in single-player. Also "
         "in the game: System > Party Settings > My party: Display > Party HUD. Default: on (bbport.ini "
         "party_hud)."),
        ("check", "party_name_tags", "Party name tags",
         "On: in a party our name plate (name and a thin health bar) above each "
         "companion replaces the game's own phantom plate, which hides behind any "
         "tree or corner. Off: the game's own plate, as in the original game. Also in "
         "the game: System > Party Settings > My party: Display > Party name tags. Default: on (bbport.ini "
         "party_name_tags)."),
        ("check", "party_pings", "Pings",
         "Hold the touchpad (keyboard Tab) and press R3 (Q), or press V: a marker on the "
         "spot you look at. Every party member sees it through walls with its distance "
         "in metres, in your colour, for 10 seconds. Also in the game: System > Party Settings > My party: Display. "
         "Default: on (bbport.ini party_pings)."),
        ("check", "party_through_walls", "Show party through walls",
         "A small diamond with the distance on every companion on your map, drawn over "
         "walls and trees in the companion's colour. Also in the game: System > Party Settings > My party: Display. "
         "Default: off (bbport.ini party_through_walls)."),
        ("check", "party_name_colours", "Coloured name tags",
         "Name tags above your companions use each hunter's party colour (the same as in the "
         "party panel and chat), with a strong outline. Off: the game's plate blue. Also in the "
         "game: System > Party Settings > My party: Display. Default: off (bbport.ini party_name_colours)."),
    ]),
    (0, 1, "Chat & markers", [
        ("check", "party_chat", "Party chat",
         "Text chat for the party: press T (change it with party_chat_key=<key name> in "
         "bbport.ini) and type, or on a pad hold the touchpad and press L1 (Back + L1 without a "
         "touchpad) and pick a short line. Lines show for a few seconds in the sender's "
         "colour. With Hide offensive names on, offensive words are masked. Also in the game: "
         "System > Party Settings > My party: Chat & markers. Default: off (bbport.ini party_chat)."),
        ("check", "party_chat_receive", "Show others' chat",
         "With Party chat on: show the lines the other hunters write. Off: they are muted. "
         "Also in the game: System > Party Settings > My party: Chat & markers. Default: on (bbport.ini "
         "party_chat_receive)."),
        ("check", "party_stain_marker", "Bloodstain marker",
         "A red drop with \"Blood Echoes\" and the distance on the bloodstain of your lost "
         "echoes in the host's world, drawn over walls. The bloodstain is there either "
         "way. Also in the game: System > Party Settings > My party: Chat & markers. Default: off (bbport.ini "
         "party_stain_marker)."),
        ("check", "party_map_marks", "Shared map markers",
         "A spot you mark on the in-game map (right click, R3 or P) shows on every companion's map, and theirs "
         "on yours. Needs the in-game map. Also in the game: System > Party Settings > My party: Chat & markers. Default: off "
         "(bbport.ini party_map_marks)."),
        ("check", "party_cheat_watch", "Log suspicious party vitals (host)",
         "When you host: your log names a member whose level, max HP or max stamina no unmodified game shows (the "
         "player's name is in the line, and the logs you share). Report only: nobody is refused, kicked or banned. "
         "Also in the game: System > Party Settings > My party: Chat & markers. Default: off (bbport.ini party_cheat_watch)."),
    ]),
    (0, 2, "Look & notices", [
        ("check", "party_glow_off", "Companions without glow",
         "On: the other hunters of the party look like normal hunters on your screen, "
         "without the game's blue, glowing phantom look. Off: that look, as in the "
         "original game. Only how you see them: they stay cooperators. Also in the game: "
         "System > Party Settings > My party: Look & notices. Default: on (bbport.ini party_glow_off)."),
        ("check", "party_hud_ping", "Ping in the party list",
         "The connection delay to each companion in ms after the name in the party list "
         "(bottom left), green under 80 ms, yellow under 160, red above. Also in the game: "
         "System > Party Settings > My party: Look & notices. Default: on (bbport.ini party_hud_ping)."),
        ("check", "party_toasts", "Join/leave notices",
         "A short notice in a top corner when a hunter joins or leaves the party. Also in the game: "
         "System > Party Settings > My party: Look & notices. Default: on (bbport.ini party_toasts)."),
        ("check", "party_conn_warnings", "Connection warnings",
         "A notice on the screen, with the fix, when the Windows Firewall, the router or a wrong address "
         "keeps the party from working: nobody reaches your party after a few minutes, a guest's game is "
         "not heard, or you cannot reach the host. Each at most once per session; the log has the same "
         "line. Your own setting, not a host rule. In the game: System > Party Settings > Party members (the other notices are on "
         "System > Party Settings > My party: Look & notices). "
         "Default: on (bbport.ini party_conn_warnings)."),
        ("check", "party_item_notices", "Shared item notices",
         "A short notice \"<item>: shared with the party\" on your screen when a key or unique item, a weapon or a "
         "rune is given to the party (yours or a companion's; never for ordinary pickups). Shows while the "
         "party notices are on. In the game: System > Party Settings > Party members (the other notices are on "
         "System > Party Settings > My party: Look & notices). "
         "Default: on (bbport.ini party_item_notices)."),
        ("check", "party_npc_talk", "Share NPC dialogue",
         "When a companion near you talks to an NPC you get the conversation too: "
         "the game's subtitles, the NPC's voice, their choices and gifts (passive, "
         "no menu opens). Range: in the game, System > Party Settings > My party: Look & notices > NPC dialogue "
         "range (default 25 m). Default: on (bbport.ini party_npc_talk)."),
    ]),
    (1, 2, "Splitscreen", [
        ("check", "party_splitscreen", "Splitscreen mode",
         "For several game windows on one screen (the Nucleus Co-op splitscreen mod): the party HUD shows "
         "only the compass (a direction arrow and the distance per companion), there are no name tags above "
         "the companions, and party messages are cut to errors only (connection lost, failed join). Your own "
         "setting, not a host rule. Default: off (bbport.ini party_splitscreen; in the game: "
         "System > Party Settings > My party: Splitscreen)."),
        ("combo", "party_messages_var", "Party messages:", [c[0] for c in PARTY_MESSAGES_CHOICES],
         "Which party notices and message boxes show: all of them, only errors (the connection to the host "
         "lost or unstable, a refused or failed join, a desync), or none. Splitscreen mode turns All into "
         "Errors only (Off stays off). Your own setting. Default: All (bbport.ini party_messages; in the game: "
         "System > Party Settings > My party: Splitscreen).", 14),
    ]),
    (0, 4, "Start & saves", [
        ("check", "party_stay", "Stay in my world",
         "As a guest: pause the automatic joining and stay in your own world (your Chalice ritual, shopping) while "
         "the party goes on: no bell, no gather to the host, you are not asked to vote on the host's travel and the "
         "host does not wait for you; chat, the party panel and the connection keep working. Switch it off to join "
         "again at the next opportunity (nothing is forced mid-action). Your own setting; takes effect live. "
         "Default: off (bbport.ini party_stay, env BB_PARTY_STAY; in the game: System > Party Settings > Party > Stay in my world)."),
        ("combo", "party_start_var", "Party starts:", [c[0] for c in PARTY_START_CHOICES],
         "When a player counts as ready to be summoned. After the prologue (recommended): once the "
         "player has seen the opening, reached the Hunter's Dream for the first time and taken a "
         "weapon; until then the others see '(prologue)' next to the name. Right away: as soon as "
         "the opening cutscene is over (summons inside the clinic, before anyone has a weapon - "
         "experimental). Each player's own setting; keep it the same for everyone. "
         "Default: After the prologue (BB_PARTY_START=prologue_solo|immediate).", 26),
        ("combo", "party_backup_minutes_var", "Back up every (min):", PARTY_BACKUP_MINUTES_CHOICES,
         "During a party session the game copies the save folder to user\\save_backups at the start "
         "and then every N minutes (0 = only at the start). README.txt there explains restoring. "
         "Default: 10 (BB_SAVE_BACKUP_MINUTES).", 6),
        ("combo", "party_backup_keep_var", "Backups to keep:", PARTY_BACKUP_KEEP_CHOICES,
         "How many backups are kept; the oldest are deleted. Backups that fail the save check are "
         "kept separately, so a broken save never pushes good backups out. "
         "Default: 10 (BB_SAVE_BACKUP_KEEP).", 6),
        ("check", "party_restart", "Restart the game after a crash",
         "If the game crashes during a party session it starts again by itself, continues the "
         "save and rejoins the party (the host keeps your place for 60 s). At most 5 restarts "
         "in 10 minutes. Default: on (BB_PARTY_RESTART)."),
    ]),
    (0, 3, "Your save", [
        ("check", "party_progress", "Share story progress",
         "The host's progress - bosses killed, lamps lit, shortcuts and doors opened, key "
         "events - is copied into each guest's own save, so the guests' worlds keep up with "
         "the host's. Needs to be on for the host and for each guest. "
         "Default: on (bbport.ini party_progress; in the game: System > Party Settings > My party: Your save)."),
        ("check", "party_progress_npc", "    Also NPC quests",
         "NPC quest choices are shared: the first choice anyone makes (Eileen, Alfred, "
         "Djura ...) applies to the host's world and every player's save. Guest's setting. "
         "Default: on (bbport.ini party_progress_npc; in the game: System > Party Settings > My party: Your save).", "party_progress"),
        ("check", "party_story", "Share cutscenes and endings",
         "Every guest also sees the cutscenes the host triggers (shown again in the guest's own "
         "world if needed), the time of day (evening, night, Blood Moon) follows the host, and "
         "the ending the host gets plays for everyone. Needs to be on for the host and for "
         "each guest. Default: on (bbport.ini party_story; in the game: System > Party Settings > My party: Your save)."),
        ("check", "party_title_room_hold", "Keep my room for a rejoining guest",
         "Host: when a guest's game ended and it restarts and rejoins from its title, your game would close its empty "
         "room about 5 s after the guest left, before the guest has joined. With this on the room stays open while "
         "the rejoin is served. Your own setting. Default: on (bbport.ini party_title_room_hold; in the game: "
         "System > Party Settings > My party: Your save)."),
        ("check", "absolution", "Absolution (calm NPCs you hit)",
         "Bloodborne has no way to calm a friendly NPC you hit by accident. With this on, an NPC that turned hostile "
         "because you hit it goes back to exactly the quest step it was at when you next wake in the Hunter's Dream "
         "(return there from any lamp); it is friendly and talks again on your next visit. Free, no item needed. "
         "It never revives a dead NPC and never undoes a story turn (an NPC the story made hostile stays hostile). "
         "Works in single player too. In a party each player's own world is forgiven by its own setting; a host's "
         "forgiving reaches the guests' saves that follow the host's NPC quests. Only NPCs that turned hostile on "
         "0.8.3 or later can be forgiven (the game forgets the earlier quest step; bbport now remembers it). "
         "Your own setting. Default: off (bbport.ini absolution; in the game: System > Party Settings > My party: Your save)."),
    ]),
    (1, 1, "Your items", [
        ("check", "party_items", "Share the host's item rewards",
         "Boss drops, key items and gifts the host receives (which guests never get in the "
         "normal game) are given to each guest too, in their own world, once each. "
         "Default: on (bbport.ini party_items; in the game: System > Party Settings > My party: Your items)."),
        ("check", "party_grant_bells", "Give the bells",
         "Gives each player the Beckoning Bell and the Small Resonant Bell once the prologue is "
         "done, so nobody has to buy or find them. Automatic summoning does not need them; they "
         "are for ringing by hand. Default: on (bbport.ini party_grant_bells; in the game: "
         "System > Party Settings > My party: Your items)."),
        ("check", "party_key_view", "Own key items as a guest",
         "While you are a guest in the host's world, your Key Items tab shows your own keys, "
         "badges and tools. Off: the game's view for a visiting hunter (an empty list; your save "
         "keeps them). Applies to you while you are a guest; at the next start. "
         "Default: on (bbport.ini party_key_view; in the game: System > Party Settings > My party: Your items)."),
        ("check", "party_key_items_summoned", "    Key items at once",
         "A key item the host's world gives you (Oedon Tomb Key, a badge) is yours "
         "right away, while you are still in the host's world. Off: it waits until "
         "you are back in your own world. Needs Own key items. Default: on "
         "(bbport.ini party_key_items_summoned; in the game: System > Party Settings > My party: Your items).", "party_key_view"),
    ]),
    (1, 1, "Giving", [
        ("check", "party_give_items", "Give items to the party",
         "Lets you give consumables (vials, bullets, throwables, materials) to a hunter in your party and receive "
         "theirs: open an item in the inventory, its menu has a Give entry (hunter, then amount). Your switch shows it; theirs is their consent. The "
         "giver loses the items only once the receiver has them (a lost link puts them back). Never key items, "
         "unique items, badges, tools or story items. In the game: System > Party Settings > My party: Giving. "
         "Default: off (bbport.ini party_give_items)."),
        ("check", "party_give_gear", "Give weapons and armor",
         "Lets you give a weapon (with its upgrade level and its blood gems) or an armor piece to a hunter in your party and "
         "receive theirs: open the item in the inventory, its menu has a Give entry. Your switch shows it; theirs is their "
         "consent. The giver loses the gear only once the receiver has it (a lost link puts it back, gems included). Never "
         "worn gear, nor the gear the party shares anyway (story and unique weapons, Gascoigne's set ...). In the game: "
         "System > Party Settings > My party: Giving. Default: off (bbport.ini party_give_gear)."),
    ]),
    (1, 1, "Loading", [
        ("check", "party_parallel_follow", "Load with the host",
         "When the host travels with the party to a lamp (or the Hunter's Dream, a headstone, a Hunter's Mark), "
         "your game starts loading the same lamp at once, in parallel with the host's load, behind one loading "
         "screen, and puts you beside the host when it is in. Off: your load starts after the host's (a longer "
         "screen). Anything unusual (a death, a boss fight, a Chalice Dungeon) keeps the old way. Your own setting. "
         "In the game: System > Party Settings > My party: Loading. Default: on (bbport.ini party_parallel_follow)."),
        ("check", "party_settled_drop", "Hold the screen until smooth",
         "The loading screen stays up after a load until the world runs smoothly, in a party and solo (frames under 50 ms "
         "for 1 s without a break, at most 3 s more), so the first heavy frames after a load are not seen as a frozen world. "
         "Your own setting. In the game: System > Party Settings > My party: Loading. Default: on (bbport.ini party_settled_drop)."),
        ("check", "party_load_beside", "Arrive beside the host",
         "When your game follows the host's party travel, its load puts you beside the host itself, so there is no "
         "jump to the host's side right after the loading screen. Off: the load puts you on the host's spot, then a "
         "warp beside it. Your own setting. In the game: System > Party Settings > My party: Loading. Default: on (bbport.ini "
         "party_load_beside)."),
        ("check", "party_nw_direct", "Allow direct connection (lower ping)",
         "Over the Nightwatch VPN, a party member who allows it too is tried directly for 3 s (about 20 probes while "
         "the game stays on the tunnel) and used only if every probe answered and it beats the tunnel by 20 ms or "
         "30 %. The switch happens once, at a loading screen; a direct path that then drops for 2 s goes back to the "
         "tunnel for the session. Party members then see your IP. Your own setting. In the game: System > Party Settings > My "
         "party: Loading. Default: off (bbport.ini party_nw_direct)."),
        ("check", "party_quick_rejoin", "Rejoin in place",
         "Party > Rejoin pressed while you are a guest in the host's world reloads you beside the host with one "
         "loading screen, instead of Leave (a load into your own world) and Rejoin (a second load). For a stuck "
         "or out-of-step game. Your own setting. In the game: System > Party Settings > My party: Loading. Default: on (bbport.ini "
         "party_quick_rejoin)."),
    ]),
]
# Stale bbport.exe guard: a safety net, never a reason for the launcher not to start.
try:
    sys.path.insert(0, str(APP_DIR / "scripts"))
    import bb_guard
except Exception:
    bb_guard = None
try:  # the address mask of every log line this launcher writes or shows (scripts/ipmask.py)
    import ipmask
except Exception:
    ipmask = None
try:  # files written whole or not at all (scripts/safe_write.py); a plain write without it
    import safe_write
except Exception:
    safe_write = None


def write_whole(path, text: str):
    """Writes a settings file whole or not at all: a full drive or a crash halfway leaves the old file."""
    if safe_write is not None:
        safe_write.write_text(path, text)
    else:
        Path(path).write_text(text, encoding="utf-8")
# Support bundle (scripts/support_bundle.py): logs + crash logs + settings, secrets removed.
try:
    import support_bundle
except Exception:
    support_bundle = None

_instance_mutex = []


def load_xml_patches(xml_path: Path = PATCHES_XML):
    """Load all 01.09 eboot.bin patches from Bloodborne.xml into a list of dicts."""
    patches = []
    if not xml_path.is_file():
        return patches
    try:
        tree = ET.parse(xml_path)
        for meta in tree.getroot().iter("Metadata"):
            if meta.get("AppVer") == "01.09" and meta.get("AppElf", "eboot.bin") == "eboot.bin":
                name = meta.get("Name", "").strip()
                if not name or name in WITHHELD_PATCHES:
                    continue
                author = meta.get("Author", "").strip() or "Unknown"
                note = meta.get("Note", "").strip()
                n = name.lower()
                if "resolution patch" in n or "light grid" in n or "optimal 1080p" in n:
                    cat = "Resolutions & Grids"
                elif "fps" in n:
                    cat = "Framerate & Engine"
                elif any(k in n for k in ["debug", "capture", "http"]):
                    cat = "Debug & Tools"
                elif any(k in n for k in ["stealth", "silent", "no dead", "rally", "cheat", "sensitive analog", "unlock game region", "enemy control"]):
                    cat = "Gameplay & Cheats"
                elif any(k in n for k in ["blur", "shadow", "dof", "ssao", "chromatic", "camera", "reflections", "text scale", "physics", "aa"]):
                    cat = "Visuals & Camera"
                else:
                    cat = "Performance & Fixes"

                patches.append({
                    "name": name,
                    "author": author,
                    "note": note,
                    "category": cat,
                })
    except Exception as e:
        print(f"Error loading patches XML: {e}")
    return patches


def decode_line(raw: bytes) -> str:
    """Decode a console line: UTF-8 first, then the system code page."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False), errors="replace")


EBOOT_NAMES = ("eboot.bin", "eboot.elf")  # scripts/eboot_file.py: eboot.bin first


def find_eboot(game_dir):
    """The executable file in a game folder: eboot.bin, else eboot.elf (a raw ELF dump), else None."""
    for name in EBOOT_NAMES:
        if (Path(game_dir) / name).is_file():
            return Path(game_dir) / name
    return None


def resolve_game_dir(target: str):
    """Return the game folder for an eboot.bin / eboot.elf path or a folder path, else None."""
    p = Path(target.strip().strip('"'))
    if p.is_file() and p.name.lower() in EBOOT_NAMES:
        return p.parent
    if p.is_dir() and find_eboot(p) is not None:
        return p
    return None


def party_default_name() -> str:
    """The Windows user name reduced to a valid party name (1-16 of A-Z a-z 0-9 _ -)."""
    name = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    name = re.sub(r"[^A-Za-z0-9_-]", "", name.replace(" ", "_"))[:16]
    return name or "Hunter"


def party_name_ok(name: str) -> bool:
    return bool(PARTY_NAME_RE.match(name or ""))


def party_port(value, default: int = PARTY_DEFAULT_PORT):
    """The port as an int for a number in 1024-65535, `default` for an empty value, else None."""
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    if not text.isdigit():
        return None
    port = int(text)
    return port if 1024 <= port <= 65535 else None


PARTY_BARE_HOST_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z][A-Za-z0-9.-]*)$")


def is_bare_address(text: str) -> bool:
    """True for an IPv4 address (or a host name) without a port: what a friend pastes from a VPN app.
    Party codes (BBP...) and host:port are not bare."""
    t = (text or "").strip()
    if not t or t.upper().startswith(PARTY_CODE_PREFIXES) or not PARTY_BARE_HOST_RE.match(t):
        return False
    if re.fullmatch(r"[\d.]+", t):
        return all(0 <= int(x) <= 255 for x in t.split(".")) and t.count(".") == 3
    return "." in t  # a host name needs a dot (a lone word is a typo)


def ps_quote(text: str) -> str:
    """A PowerShell single-quoted literal (apostrophes doubled)."""
    return "'" + str(text).replace("'", "''") + "'"


FIREWALL_RULE_NAME = "Bloodborne PC port"


def firewall_fix_script(exe: str, port: int, result_file: str) -> str:
    """The elevated PowerShell script of 'Fix firewall issues': remove the game's inbound Block rules, then
    (re)create named inbound Allow rules for the game, UDP and TCP on the party port, Private and Public.
    It writes what it did to result_file (the launcher shows it). Only generated here, run by run_firewall_fix."""
    e, r, p = ps_quote(exe), ps_quote(result_file), int(port)
    return "\r\n".join([
        "$ErrorActionPreference = 'Stop'",
        "$log = New-Object System.Collections.Generic.List[string]",
        "try {",
        f"  $exe = {e}",
        "  $blocks = @(Get-NetFirewallApplicationFilter | Where-Object Program -eq $exe | Get-NetFirewallRule |",
        "    Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' })",
        "  foreach ($b in $blocks) { $log.Add('Removed block rule: ' + $b.DisplayName); $b | Remove-NetFirewallRule }",
        "  if ($blocks.Count -eq 0) { $log.Add('No inbound block rules for the game.') }",
        "  foreach ($proto in 'UDP', 'TCP') {",
        f"    $name = '{FIREWALL_RULE_NAME} ' + $proto + ' {p}'",
        "    Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule",
        f"    New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Program $exe -Protocol $proto -LocalPort {p} -Profile Private,Public | Out-Null",
        "    $log.Add('Added allow rule: ' + $name + ' (Private, Public)')",
        "  }",
        "  $log.Add('OK')",
        "} catch {",
        "  $log.Add('ERROR: ' + $_.Exception.Message)",
        "}",
        f"Set-Content -LiteralPath {r} -Value $log -Encoding UTF8",
        "",
    ])


def run_firewall_fix(exe, port) -> str:
    """Run firewall_fix_script elevated (one UAC prompt, no console window). Returns the report text."""
    import tempfile
    if os.name != "nt":
        return "The firewall fix is for Windows only."
    tmp = Path(tempfile.mkdtemp(prefix="bbfw_"))
    script, result = tmp / "fix.ps1", tmp / "result.txt"
    try:
        script.write_text(firewall_fix_script(str(exe), int(port), str(result)), encoding="utf-8-sig")
        inner = ("Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -ArgumentList "
                 f"'-NoProfile','-ExecutionPolicy','Bypass','-File',{ps_quote(chr(34) + str(script) + chr(34))}")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", inner],
                            capture_output=True, text=True, timeout=180, creationflags=flags)
        if result.is_file():
            return result.read_text(encoding="utf-8-sig").strip()
        if cp.returncode != 0:
            return "Windows did not get the administrator permission (the prompt was declined), so nothing was changed."
        return "The fix ran but wrote no report; nothing was confirmed."
    except Exception as ex:
        return f"The firewall fix could not run: {ex}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def with_party_port(text: str, port=PARTY_DEFAULT_PORT) -> str:
    """The join address with the party port: a bare IP / host gets ':<port>' (the host's party_port,
    9307 by default); an explicit ip:port, a party code or anything else is returned as it was."""
    t = (text or "").strip()
    return f"{t}:{port}" if is_bare_address(t) else t


def host_address_text(ip: str, port) -> str:
    """The address a host copies for a friend: 'ip:port', always with the host's actual party port."""
    return f"{ip}:{party_port(port) or PARTY_DEFAULT_PORT}"


# ---- Party discovery (0.7.5, bbport.ini party_discovery): the Join page's list of parties found.
# The game's host announces itself by UDP broadcast on its VPN / LAN adapters (gpu/shim/net/
# party_discovery.h, same layout as parse_discovery_packet); Tailscale passes no broadcasts, so its
# peers come from `tailscale status --json` instead.
DISCOVERY_PORT = 9308
DISCOVERY_TTL_S = 6.0          # an announcement older than this is gone from the list
DISCOVERY_MAX_ENTRIES = 64     # a flood of ids cannot grow the list further
DISCOVERY_MAX_PER_SEC = 20     # packets per source address per second, the rest is dropped
DISCOVERY_MAX_PACKET = 160


def parse_discovery_packet(data: bytes):
    """A host announcement as a dict (id, port, level, players, max, password, build, name, area), or
    None for anything that is not exactly a version 1 announcement (untrusted input: strict)."""
    if not isinstance(data, (bytes, bytearray)) or not 17 <= len(data) <= DISCOVERY_MAX_PACKET:
        return None
    if data[0] != 0xFA or data[1] != 0x41 or data[2] != 1 or data[3] & ~0x7F:
        return None
    if data[3] & 0x3C and not data[3] & 0x40:  # option bits only with the "options present" bit
        return None
    port = (data[8] << 8) | data[9]
    players, maxp = data[12], data[13]
    if port == 0 or maxp == 0 or maxp > 8 or players > maxp:
        return None
    pos = 14
    strings = []
    for limit in (32, 16, 32):  # build, name, area
        if pos >= len(data):
            return None
        n = data[pos]
        pos += 1
        if n > limit or pos + n > len(data):
            return None
        raw = bytes(data[pos:pos + n])
        if any(c < 0x20 or c >= 0x7F for c in raw):
            return None
        strings.append(raw.decode("ascii"))
        pos += n
    if pos != len(data) or not strings[1]:
        return None
    return {"id": int.from_bytes(data[4:8], "big"), "port": port, "level": (data[10] << 8) | data[11],
            "players": players, "max": maxp, "password": bool(data[3] & 1), "open": bool(data[3] & 2),
            "opts": ({"lamps": bool(data[3] & 4), "headstones": bool(data[3] & 8), "talk": bool(data[3] & 16),
                      "droproll": bool(data[3] & 32)} if data[3] & 0x40 else None),
            "build": strings[0], "name": strings[1], "area": strings[2]}


def parse_discovery_ext(data: bytes):
    """The 0.7.8 extension datagram of a host announcement ([0xfa]['I'][1] id u32 flags u8 area u32 phase u8 ng u8, 14
    bytes) as a dict, or None (untrusted input: strict, same rules as gpu/shim/net/party_discovery.cpp parse_ext)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) != 14:
        return None
    if data[0] != 0xFA or data[1] != 0x49 or data[2] != 1 or data[7] & ~3 or data[12] > 4 or (data[13] > 7 and data[13] != 255):
        return None
    return {"id": int.from_bytes(data[3:7], "big"), "invaders": bool(data[7] & 1), "boss": bool(data[7] & 2),
            "area_id": int.from_bytes(data[8:12], "big"), "phase": data[12], "ng": data[13]}


def parse_discovery_rules(data: bytes):
    """The host's start-up rules datagram ([0xfa]['R'][1] id u32 flags u8 insight u8, 9 bytes; flags bit 0 Guests use
    lamps, 1 Hunter's Mark, 2 Full rewards, 3 Party starts right away, 4 Key items for every player; insight 0 same as
    the host, 1 full, 2 the game's own) as {'id', 'env'}: the BB_PARTY_* values a guest's launch needs so the host's
    join check (party_link identity_mismatch) does not refuse it. None for anything else (untrusted input: strict,
    same rules as gpu/shim/net/party_discovery.cpp parse_rules)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) != 9:
        return None
    if data[0] != 0xFA or data[1] != 0x52 or data[2] != 1 or data[7] & ~31 or data[8] > 2:
        return None
    return {"id": int.from_bytes(data[3:7], "big"), "env": startup_rules_env(data[7], data[8])}


def startup_rules_env(flags: int, insight: int) -> dict:
    """The start-up rule bits (discovery 'R', lobby type 15) as the BB_PARTY_* values of a guest's launch."""
    return {"BB_PARTY_GUEST_LAMPS": "1" if flags & 1 else "0", "BB_PARTY_GUEST_MARK": "1" if flags & 2 else "0",
            "BB_PARTY_FULL_REWARDS": "1" if flags & 4 else "0",
            "BB_PARTY_START": "immediate" if flags & 8 else "prologue_solo",
            "BB_PARTY_ITEMS": "1" if flags & 16 else "0",
            "BB_PARTY_GUEST_INSIGHT": {1: "full", 2: "0"}.get(insight, "parity")}


def party_where_module():
    """scripts/party_where.py (the area / phase / NG words); None when it cannot be loaded."""
    try:
        scripts_dir = str(APP_DIR / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import party_where
        return party_where
    except Exception:  # noqa: BLE001 - a list column never stops the launcher
        return None


def where_words(area_id: int, phase: int, ng: int, boss: bool) -> tuple:
    """(short, long): the Area column text ('Yahar'gul (Blood Moon)') and the 'Currently in: ...' line."""
    pw = party_where_module()
    if not pw:
        return "", ""
    short = pw.where_text(area_id, phase, 255, False)
    return short, pw.currently_in(area_id, phase, ng, boss)


# 0.7.8: the options the host owns (Max players and the hook-deciding party options): a guest starts with the
# host's for that launch instead of being refused at the handshake. Mirrors gpu/shim/party/party_options.cpp.
PARTY_ADOPT_KEYS = {"BB_PARTY_MAX": ("2", "3", "4", "5", "6"), "BB_PARTY_GUEST_LAMPS": ("0", "1"),
                    "BB_PARTY_HEADSTONES": ("0", "1"), "BB_PARTY_GUEST_TALK": ("0", "1"),
                    "BB_PARTY_SHARED_DROP_ROLL": ("0", "1"),
                    # the start-up rules (parse_discovery_rules): the host compares them with every guest's
                    "BB_PARTY_GUEST_MARK": ("0", "1"), "BB_PARTY_FULL_REWARDS": ("0", "1"), "BB_PARTY_ITEMS": ("0", "1"),
                    "BB_PARTY_START": ("immediate", "prologue_solo"), "BB_PARTY_GUEST_INSIGHT": ("parity", "full", "0")}
PARTY_ADOPT_LABELS = {"BB_PARTY_MAX": "Max players", "BB_PARTY_GUEST_LAMPS": "Guest lamps",
                      "BB_PARTY_HEADSTONES": "Headstones", "BB_PARTY_GUEST_TALK": "Guest services",
                      "BB_PARTY_SHARED_DROP_ROLL": "Shared enemy drop roll",
                      "BB_PARTY_GUEST_MARK": "Guests can use Hunter's Mark", "BB_PARTY_FULL_REWARDS": "Full rewards for guests",
                      "BB_PARTY_ITEMS": "Key items for every player", "BB_PARTY_START": "Party starts",
                      "BB_PARTY_GUEST_INSIGHT": "Insight for bosses"}
PARTY_ADOPT_MAX_AGE_S = 2 * 86400


def discovery_adopt_env(entry: dict) -> dict:
    """The host's options of a heard announcement, and its start-up rules when heard ('rules'), as BB_PARTY_*
    values for this launch (only what it tells)."""
    env = {}
    try:
        if 2 <= int(entry.get("max", 0)) <= 6:
            env["BB_PARTY_MAX"] = str(int(entry["max"]))
    except (TypeError, ValueError):
        pass
    opts = entry.get("opts")
    if isinstance(opts, dict):
        for key, name in (("BB_PARTY_GUEST_LAMPS", "lamps"), ("BB_PARTY_HEADSTONES", "headstones"),
                          ("BB_PARTY_GUEST_TALK", "talk"), ("BB_PARTY_SHARED_DROP_ROLL", "droproll")):
            env[key] = "1" if opts.get(name) else "0"
    rules = entry.get("rules")
    if isinstance(rules, dict):
        env.update({k: v for k, v in rules.items() if v in PARTY_ADOPT_KEYS.get(k, ())})
    return env


def parse_party_adopt(text: str) -> dict:
    """party_adopt.txt (written by the game after a refused join): 'BB_PARTY_X=value' lines, only the known
    keys with their allowed values (untrusted input)."""
    out = {}
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        key, _, val = ln.partition("=")
        if val.strip() in PARTY_ADOPT_KEYS.get(key.strip(), ()):
            out[key.strip()] = val.strip()
    return out


def adopt_summary(adopt: dict, base: dict) -> str:
    """'Max players 4 (yours 3), Headstones on (yours off)' for the keys that change something; '' when none."""
    def word(v):
        return {"1": "on", "0": "off", "immediate": "right away", "prologue_solo": "after the prologue",
                "parity": "same as the host", "full": "full bonus"}.get(v, v)
    parts = []
    for key, val in adopt.items():
        mine = base.get(key)
        if mine == val:
            continue
        if key == "BB_PARTY_MAX":
            parts.append(f"Max players {val}" + (f" (yours {mine})" if mine else ""))
        else:
            parts.append(f"{PARTY_ADOPT_LABELS[key]} {word(val)}" + (f" (yours {word(mine)})" if mine else ""))
    return ", ".join(parts)


def discovery_build_matches(host_build: str, my_version: str) -> bool:
    """Same bbport version (the text before the first space: '0.7.5 (abc123)' -> '0.7.5'); the game
    itself compares the whole build when it joins."""
    return (host_build or "").split(" ")[0] == (my_version or "").split(" ")[0]


class DiscoveryBook:
    """The announcements heard, by (source address, id): expire after DISCOVERY_TTL_S, at most
    DISCOVERY_MAX_ENTRIES, at most DISCOVERY_MAX_PER_SEC packets per source. Thread-safe."""

    def __init__(self, own_ips=(), ttl=DISCOVERY_TTL_S):
        self.own_ips = set(own_ips)
        self.ttl = ttl
        self._entries = {}
        self._ext = {}      # (ip, id) -> (seen, extension dict)
        self._rules = {}    # (ip, id) -> (seen, start-up rules env)
        self._rate = {}
        self._lock = threading.Lock()

    def feed(self, data: bytes, ip: str, now: float) -> bool:
        """True when the packet was a valid announcement and was taken into the list."""
        if ip in self.own_ips:
            return False
        with self._lock:
            sec, n = self._rate.get(ip, (int(now), 0))
            if sec != int(now):
                sec, n = int(now), 0
            self._rate[ip] = (sec, n + 1)
            if len(self._rate) > 4 * DISCOVERY_MAX_ENTRIES:
                self._rate = {k: v for k, v in self._rate.items() if v[0] >= int(now) - 1}
            if n >= DISCOVERY_MAX_PER_SEC:
                return False
            if len(data) == 14 and data[:2] == b"\xfaI":   # the 0.7.8 extension: invaders, where the host is
                ext = parse_discovery_ext(data)
                if ext is None:
                    return False
                if (ip, ext["id"]) in self._entries or len(self._ext) < DISCOVERY_MAX_ENTRIES:
                    self._ext[(ip, ext["id"])] = (now, ext)
                return True
            if len(data) == 9 and data[:2] == b"\xfaR":   # the host's start-up rules
                rules = parse_discovery_rules(data)
                if rules is None:
                    return False
                if (ip, rules["id"]) in self._entries or len(self._rules) < DISCOVERY_MAX_ENTRIES:
                    self._rules[(ip, rules["id"])] = (now, rules["env"])
                return True
            info = parse_discovery_packet(data)
            if info is None:
                return False
            key = (ip, info["id"])
            if key not in self._entries and len(self._entries) >= DISCOVERY_MAX_ENTRIES:
                self._expire(now)
                if len(self._entries) >= DISCOVERY_MAX_ENTRIES:
                    return False
            info["ip"] = ip
            info["seen"] = now
            self._entries[key] = info
            return True

    def _expire(self, now: float):
        for key in [k for k, e in self._entries.items() if now - e["seen"] > self.ttl]:
            del self._entries[key]
        for key in [k for k, e in self._ext.items() if now - e[0] > self.ttl or k not in self._entries]:
            del self._ext[key]
        for key in [k for k, e in self._rules.items() if now - e[0] > self.ttl or k not in self._entries]:
            del self._rules[key]

    def snapshot(self, now: float) -> list:
        with self._lock:
            self._expire(now)
            out = []
            for key, e in self._entries.items():
                row = dict(e)
                ext = self._ext.get(key)
                row.update({"invaders": False, "boss": False, "area_id": 0, "phase": 0, "ng": 255})
                if ext:
                    row.update({k: v for k, v in ext[1].items() if k != "id"})
                rules = self._rules.get(key)
                row["rules"] = dict(rules[1]) if rules else None
                out.append(row)
            return sorted(out, key=lambda e: (e["name"].lower(), e["ip"]))


class DiscoveryListener(threading.Thread):
    """Listens on UDP DISCOVERY_PORT (shared with other listeners) and feeds a DiscoveryBook."""

    def __init__(self, book: DiscoveryBook, port: int = DISCOVERY_PORT):
        super().__init__(daemon=True)
        self.book = book
        self.port = port
        self.stop_event = threading.Event()
        self.error = ""

    def run(self):
        import socket
        import time
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", self.port))
            sock.settimeout(0.5)
        except OSError as ex:
            self.error = str(ex)
            return
        with sock:
            while not self.stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(512)
                except socket.timeout:
                    continue
                except OSError:
                    break
                self.book.feed(data, addr[0], time.monotonic())

    def stop(self):
        self.stop_event.set()


def parse_tailscale_status(text: str) -> list:
    """The peers of `tailscale status --json` as [{'name', 'ip', 'online'}], online ones first. Anything
    unexpected gives []."""
    try:
        doc = json.loads(text)
        peers = doc.get("Peer") or {}
        out = []
        for p in peers.values():
            ips = [i for i in (p.get("TailscaleIPs") or []) if isinstance(i, str) and i.count(".") == 3]
            if not ips:
                continue
            name = str(p.get("HostName") or p.get("DNSName") or ips[0]).split(".")[0][:16] or ips[0]
            out.append({"name": name, "ip": ips[0], "online": bool(p.get("Online"))})
        return sorted(out, key=lambda e: (not e["online"], e["name"].lower()))[:DISCOVERY_MAX_ENTRIES]
    except (ValueError, AttributeError, TypeError):
        return []


def tailscale_peers() -> list:
    """Tailscale peers via the CLI; [] without the CLI or when it fails (silently)."""
    exe = shutil.which("tailscale")
    if not exe:
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            cand = Path(os.environ.get(env, "")) / "Tailscale" / "tailscale.exe"
            if os.environ.get(env) and cand.is_file():
                exe = str(cand)
                break
    if not exe:
        return []
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=4, creationflags=flags)
        return parse_tailscale_status(r.stdout) if r.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        return []


def name_filter_module():
    """scripts\namefilter.py (shared with the game, the VPN lobby and Iosefka); None when it cannot be loaded."""
    try:
        scripts_dir = str(APP_DIR / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import namefilter
        return namefilter if namefilter.default_filter() else None
    except Exception:  # noqa: BLE001 - never stop the launcher over a word list
        return None


def shown_party_name(name: str, hide: bool = True) -> str:
    """The name to display for another player: masked ("Hunter 3F2") when it is hateful and `hide` is on
    (bbport.ini party_hide_bad_names, on by default)."""
    if not hide or not name:
        return name
    nf = name_filter_module()
    return nf.masked_name(name) if nf else name


def discovery_rows(found: list, peers: list, my_version: str, hide_bad_names: bool = True) -> list:
    """The Join list's rows: [{'iid', 'name', 'level', 'players', 'area', 'password', 'build', 'address',
    'ok', 'kind'}]. A host of another bbport version is not ok (greyed out); a Tailscale peer
    (kind 'tailscale') is only 'maybe hosting': no details, joined at the default port."""
    rows = []
    seen_ips = set()
    seen_ids = set()
    for e in found:
        seen_ips.add(e["ip"])
        if e["id"] in seen_ids:  # one game announcing on several adapters: listed once
            continue
        seen_ids.add(e["id"])
        short, long_text = where_words(e.get("area_id", 0), e.get("phase", 0), e.get("ng", 255), e.get("boss", False))
        rows.append({"iid": f"{e['ip']}/{e['id']}", "name": shown_party_name(e["name"], hide_bad_names),
                     "level": str(e["level"] or "?"),
                     "players": f"{e['players']}/{e['max']}", "area": short or e["area"] or "-", "where": long_text,
                     "invadable": bool(e.get("invaders")) and e["players"] < e["max"],
                     "password": "yes" if e["password"] else ("open" if e.get("open") else "no"), "build": e["build"],
                     "address": host_address_text(e["ip"], e["port"]), "password_set": e["password"],
                     "ok": discovery_build_matches(e["build"], my_version), "kind": "announce",
                     "adopt": discovery_adopt_env(e)})
    for p in peers:
        if p["ip"] in seen_ips or not p["online"]:
            continue
        rows.append({"iid": f"ts/{p['ip']}", "name": shown_party_name(p["name"], hide_bad_names), "level": "?", "players": "?", "area": "Tailscale", "where": "", "invadable": False,
                     "password": "?", "build": "?", "address": host_address_text(p["ip"], PARTY_DEFAULT_PORT),
                     "password_set": None, "ok": True, "kind": "tailscale"})
    return rows


def discovery_own_ips() -> set:
    """This PC's own IPv4 addresses (a host's own announcements are not listed). BB_PARTY_DISCOVERY_SELF=1
    (tests: two games on one PC) keeps them."""
    if os.environ.get("BB_PARTY_DISCOVERY_SELF") == "1":
        return set()
    import socket
    ips = {"127.0.0.1"}
    try:
        ips.update(i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    return ips


# ---- Nightwatch VPN lobby (0.7.7, bbport.ini party_vpn_lobby, off by default). LAN discovery does not cross
# an OpenVPN tunnel, so hosts on the Nightwatch VPN announce to a small lobby on the VPN server (10.8.0.1,
# UDP 9310; tools/vpn/lobby/nwlobby.py, docs/party/nightwatch_vpn.md) and this list asks it. The lobby gives
# the host's tunnel address to join with; it is kept in the row and NEVER shown or saved.
INVADE_TOOLTIP = ("Invade the selected game as a hostile phantom. Only hosts that turned on Allow invaders show it. "
                  "No password is needed or sent. The host and its guests are told, you fight them, and you go home "
                  "when you die or the host dies.")
INVADE_CONFIRM = ("Invade {name}'s world?\n\nYou join as a hostile phantom: the host and their guests can kill you "
                  "and you can kill them. You go home when you die or when they die. Your own save is not changed by "
                  "the party.")
LOBBY_ADDR = "10.8.0.1"
LOBBY_PORT = 9310
LOBBY_POLL_S = 5.0
LOBBY_MAX_PAGES = 20
LOBBY_MAGIC = b"\xfaL"
LOBBY_FLAG_PASSWORD, LOBBY_FLAG_OWN = 1, 2
LOBBY_FLAG_INVADERS, LOBBY_FLAG_BOSS = 4, 8   # type 9 (extended) rows only
LOBBY_LABEL_RE = re.compile(rb"[a-z0-9@._:+-]{1,255}")   # type 15's mods label (nwlobby.py LABEL_RE)


LOBBY_NET = "10.8.0.0/22"   # 0.7.8: room for 1021 players once the server widens its pool (was /24)


def lobby_tunnel_ip(ips):
    """This PC's Nightwatch tunnel address (10.8.0.0/22 minus the network, the server 10.8.0.1 and the broadcast
    address: 10.8.0.2 - 10.8.3.254) among `ips`, or ''."""
    import ipaddress
    net = ipaddress.ip_network(LOBBY_NET)
    for ip in ips:
        try:
            a = ipaddress.IPv4Address(str(ip))
        except ValueError:
            continue
        if a in net and a not in (net.network_address, net.network_address + 1, net.broadcast_address):
            return ip
    return ""


def lobby_target():
    """((host, port), test) of the lobby. BB_PARTY_VPNLOBBY_ADDR=ip:port (tests) points at another lobby and
    skips the 10.8.0.x address requirement."""
    t = (os.environ.get("BB_PARTY_VPNLOBBY_ADDR") or "").strip()
    if t:
        host, _, port = t.rpartition(":") if ":" in t else (t, "", str(LOBBY_PORT))
        return (host, int(port) if port.isdigit() else LOBBY_PORT), True
    return (LOBBY_ADDR, LOBBY_PORT), False


def lobby_list_request(offset: int = 0, extended: bool = False, rules: bool = False) -> bytes:
    """Type 2 (the v1 list), extended type 8 (rows with the invader flag and where the host is), or with rules
    type 14 (type 8's rows plus the host's mods label and start-up rules)."""
    kind = 14 if rules else 8 if extended else 2
    return LOBBY_MAGIC + bytes([1, kind, (offset >> 8) & 255, offset & 255])


def lobby_parse_reply2(data: bytes):
    """(total, offset, entries) of a type 9 (extended) lobby reply, or None (untrusted input: strict). An entry has the
    type 3 keys plus invaders, boss, area (map id), phase, ng."""
    if not isinstance(data, (bytes, bytearray)) or not 9 <= len(data) <= 1024:
        return None
    if data[:2] != LOBBY_MAGIC or data[2] != 1 or data[3] not in (9, 15):
        return None
    with_rules = data[3] == 15   # type 15: each row is followed by the mods label and the start-up rules
    total, offset, count = (data[4] << 8) | data[5], (data[6] << 8) | data[7], data[8]
    pos = 9
    out = []
    for _ in range(count):
        if pos + 16 > len(data):
            return None
        ip = ".".join(str(b) for b in data[pos:pos + 4])
        port = (data[pos + 4] << 8) | data[pos + 5]
        flags, players, maxp = data[pos + 6], data[pos + 7], data[pos + 8]
        area = int.from_bytes(data[pos + 9:pos + 13], "big")
        phase, ng, n = data[pos + 13], data[pos + 14], data[pos + 15]
        pos += 16
        if (flags & ~15 or port < 1024 or maxp < 1 or maxp > 8 or players > maxp or n == 0 or phase > 4
                or (ng > 7 and ng != 255) or pos + n + 1 > len(data)):
            return None
        try:
            name = bytes(data[pos:pos + n]).decode("utf-8")
        except UnicodeDecodeError:
            return None
        pos += n
        b = data[pos]
        pos += 1
        if pos + b > len(data):
            return None
        raw = bytes(data[pos:pos + b])
        pos += b
        if any(c < 0x20 or c >= 0x7F for c in raw):
            return None
        name = "".join(ch for ch in name if ch.isprintable())[:16]
        if not name:
            return None
        rules = None
        if with_rules:
            if pos >= len(data) or pos + 1 + data[pos] + 2 > len(data):
                return None
            n = data[pos]
            if n and not LOBBY_LABEL_RE.fullmatch(bytes(data[pos + 1:pos + 1 + n])):
                return None
            pos += 1 + n
            rf, ri = data[pos], data[pos + 1]
            pos += 2
            if rf & 0x60 or ri > 2 or (not rf & 0x80 and (rf or ri)):
                return None
            rules = startup_rules_env(rf, ri) if rf & 0x80 else None
        out.append({"ip": ip, "port": port, "password": bool(flags & LOBBY_FLAG_PASSWORD),
                    "own": bool(flags & LOBBY_FLAG_OWN), "invaders": bool(flags & LOBBY_FLAG_INVADERS),
                    "boss": bool(flags & LOBBY_FLAG_BOSS), "players": players, "max": maxp, "area": area,
                    "phase": phase, "ng": ng, "name": name, "build": raw.decode("ascii")})
        if with_rules:
            out[-1]["rules"] = rules   # the BB_PARTY_* values, None when the host sent none
    return (total, offset, out) if pos == len(data) else None


def lobby_parse_reply(data: bytes):
    """(total, offset, entries) of a lobby list reply, or None for anything else (untrusted input: strict).
    An entry: {'ip', 'port', 'password', 'own', 'players', 'max', 'name', 'build'}."""
    if not isinstance(data, (bytes, bytearray)) or not 9 <= len(data) <= 1024:
        return None
    if data[:2] != LOBBY_MAGIC or data[2] != 1 or data[3] != 3:
        return None
    total, offset, count = (data[4] << 8) | data[5], (data[6] << 8) | data[7], data[8]
    pos = 9
    out = []
    for _ in range(count):
        if pos + 10 > len(data):
            return None
        ip = ".".join(str(b) for b in data[pos:pos + 4])
        port = (data[pos + 4] << 8) | data[pos + 5]
        flags, players, maxp, n = data[pos + 6], data[pos + 7], data[pos + 8], data[pos + 9]
        pos += 10
        if flags & ~3 or port < 1024 or maxp < 1 or maxp > 8 or players > maxp or n == 0 or pos + n + 1 > len(data):
            return None
        try:
            name = bytes(data[pos:pos + n]).decode("utf-8")
        except UnicodeDecodeError:
            return None
        pos += n
        b = data[pos]
        pos += 1
        if pos + b > len(data):
            return None
        raw = bytes(data[pos:pos + b])
        pos += b
        if any(c < 0x20 or c >= 0x7F for c in raw):
            return None
        # a hostile lobby cannot put control characters into the UI
        name = "".join(ch for ch in name if ch.isprintable())[:16]
        if not name:
            return None
        out.append({"ip": ip, "port": port, "password": bool(flags & LOBBY_FLAG_PASSWORD),
                    "own": bool(flags & LOBBY_FLAG_OWN), "players": players, "max": maxp, "name": name,
                    "build": raw.decode("ascii")})
    return (total, offset, out) if pos == len(data) else None


def lobby_fetch(target, bind_ip: str = "", timeout: float = 1.0):
    """The lobby's games as a list of entry dicts (all pages), or None when it does not answer."""
    import socket
    entries, offset = [], 0
    # type 14 first (rules), then type 8 (0.7.8 lobbies); a lobby that answers neither gets the v1 type 2 list
    rules, extended = True, True
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            if bind_ip:
                sock.bind((bind_ip, 0))
            for _ in range(LOBBY_MAX_PAGES):
                sock.sendto(lobby_list_request(offset, extended, rules), target)
                try:
                    while True:  # only the lobby's own answer counts
                        data, addr = sock.recvfrom(2048)
                        if addr[0] == target[0] and addr[1] == target[1]:
                            break
                except socket.timeout:
                    if extended and offset == 0:
                        rules, extended = False, rules   # 14 -> 8 -> 2
                        continue
                    raise
                parsed = lobby_parse_reply2(data) if extended else lobby_parse_reply(data)
                if parsed is not None and extended and (data[3] == 15) != rules:
                    parsed = None   # not the reply type asked for
                if parsed is None and extended and offset == 0:
                    rules, extended = False, rules   # an answer we cannot read: ask the older way
                    continue
                if parsed is None or parsed[1] != offset:
                    return None if not entries else entries
                total, _, page = parsed
                entries += page
                offset += len(page)
                if not page or offset >= total:
                    break
    except (OSError, ValueError):
        return None if not entries else entries
    return entries


def lobby_rows(entries: list, my_version: str, hide_bad_names: bool = True) -> list:
    """The lobby list's rows: [{'iid', 'name', 'players', 'password', 'build', 'address', 'ok'}]. Your own game
    is left out. 'address' is for joining only; the UI never shows it."""
    rows = []
    for i, e in enumerate(sorted(entries or [], key=lambda e: (e["name"].lower(), e["ip"]))):
        if e["own"]:
            continue
        short, long_text = where_words(e.get("area", 0), e.get("phase", 0), e.get("ng", 255), e.get("boss", False))
        rows.append({"iid": f"vpn/{i}", "name": shown_party_name(e["name"], hide_bad_names), "players": f"{e['players']}/{e['max']}",
                     "area": short or "-", "where": long_text,
                     "invadable": bool(e.get("invaders")) and e["players"] < e["max"],
                     "password": "yes" if e["password"] else "open", "build": e["build"],
                     "address": host_address_text(e["ip"], e["port"]), "password_set": e["password"],
                     "ok": discovery_build_matches(e["build"], my_version),
                     "adopt": discovery_adopt_env({"max": e["max"], "rules": e.get("rules")})})  # slots and rules
    return rows


def discovery_open_network_warning(mode: str, password: str, vpn_label: str) -> str:
    """A warning for a host without a password over a network strangers can be on (Radmin VPN and
    Hamachi networks may be public); '' when nothing to say."""
    if mode != "host" or (password or "").strip():
        return ""
    if vpn_label in ("Radmin VPN", "Hamachi"):
        return (f"No password over {vpn_label}: anyone in that network can join you. "
                "Public networks can contain strangers: set a Password.")
    return ""


# ---- Host over a VPN (0.7.5): the adapter choice of the game (gpu/shim/net/net_socket.cpp
# vpn_adapter_score), repeated here so the launcher can show the address before the game runs.
VPN_AUTO_RANK = {"Radmin VPN": 4, "Hamachi": 3, "Tailscale": 2, "ZeroTier": 1}
VPN_VIRTUAL_MARKS = ("hyper-v", "vethernet", "wsl", "virtualbox", "vbox", "vmware", "vmnet", "virtual", "docker",
                     "tap-windows", "tap adapter", "tap-", "openvpn", "wintun", "wireguard", "tailscale",
                     "zerotier", "hamachi", "radmin", "nordlynx", "vpn", "anyconnect", "fortinet", "pangp",
                     "loopback", "bluetooth")


def vpn_pref_normalize(pref) -> str:
    """party_vpn: 'auto' (also empty), 'off', or an adapter name (part of it, any case)."""
    t = str(pref or "").strip()
    low = t.lower()
    if low in ("", "auto", "on", "1"):
        return "auto"
    if low in ("off", "0", "none", "no"):
        return "off"
    return t


def vpn_choice_label(pref) -> str:
    """The Host over a VPN combo's text for an ini value."""
    p = vpn_pref_normalize(pref)
    return {"auto": "Auto", "off": "Off"}.get(p, p)


def vpn_choice_pref(label: str) -> str:
    """The ini value for the combo's text."""
    return vpn_pref_normalize(label)


def vpn_kind(name: str, ip: str) -> str:
    """'Radmin VPN' / 'Hamachi' / 'Tailscale' / 'ZeroTier' by the adapter name, else (a virtual adapter)
    by the address range; 'other' for other VPN-like adapters; '' for none."""
    n = (name or "").lower()
    for mark, label in (("radmin", "Radmin VPN"), ("hamachi", "Hamachi"), ("zerotier", "ZeroTier"),
                        ("tailscale", "Tailscale")):
        if mark in n:
            return label
    if not any(m in n for m in VPN_VIRTUAL_MARKS):
        return ""
    try:
        a, b = (int(x) for x in ip.split(".")[:2])
    except ValueError:
        return ""
    if a == 26:
        return "Radmin VPN"
    if a == 25:
        return "Hamachi"
    if a == 100 and 64 <= b <= 127:
        return "Tailscale"
    if any(m in n for m in ("vpn", "tap", "wintun", "wireguard", "nordlynx", "anyconnect", "fortinet", "pangp")):
        return "other"
    return ""


def vpn_usable_ip(ip: str) -> bool:
    return bool(re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip or "")) and not ip.startswith(("127.", "169.254.", "0."))


# ---- Is the VPN really online? (0.7.6) The same evidence as the game (gpu/shim/net/net_socket.cpp
# vpn_decide_online): Windows keeps an overlay VPN's adapter Up with its address while the VPN app is off.
VPN_ONLINE_KINDS = ("Radmin VPN", "Hamachi", "Tailscale", "ZeroTier")


def vpn_state_from_radmin_log(text: str) -> str:
    """'online' / 'offline' / '' from the tail of Radmin VPN's service.log (the last server event wins)."""
    state = ""
    for line in text.splitlines():
        if "Connected to server" in line:
            state = "online"
        elif "Disconnected from server" in line or "Switched Off" in line or "Service starting" in line:
            state = "offline"
    return state


def vpn_state_from_tailscale_json(text: str) -> str:
    m = re.search(r'"BackendState"\s*:\s*"([^"]*)"', text or "")
    if not m:
        return ""
    if m.group(1) == "Running":
        return "online"
    return "offline" if m.group(1) in ("Stopped", "NeedsLogin", "NeedsMachineAuth", "NoState") else ""


def vpn_state_from_zerotier_info(text: str) -> str:
    text = text or ""
    if "200 info" not in text:
        return ""
    if "OFFLINE" in text:
        return "offline"
    return "online" if ("ONLINE" in text or "TUNNELED" in text) else ""


def vpn_decide_online(vendor: str, rx1, rx2, counters_trusted=True) -> bool:
    """True when the VPN is online or cannot be told. vendor: 'online' / 'offline' / '' (the VPN app's own
    status, wins); rx1 / rx2: the adapter's receive counters (bytes, unicast, non-unicast) at two moments
    (None when unknown); counters that did not rise mean offline, unless the user named the adapter."""
    if vendor == "online":
        return True
    if vendor == "offline":
        return False
    if not rx1 or not rx2:
        return True
    if any(b > a for a, b in zip(rx1, rx2)):
        return True
    return not counters_trusted


def vpn_vendor_state(kind: str) -> str:
    """The VPN app's own local status (a file or its CLI talking to its own daemon; no network call)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def run(args):
        try:
            return subprocess.run(args, capture_output=True, text=True, timeout=4, creationflags=flags).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
    try:
        if kind == "Radmin VPN":
            p = Path(os.environ.get("ProgramData", "")) / "Famatech" / "Radmin VPN" / "service.log"
            with open(p, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 64 * 1024))
                raw = fh.read()
            # the log is UTF-16: dropping the zero bytes keeps the ASCII event names, wherever the read began
            return vpn_state_from_radmin_log(raw.replace(b"\x00", b"").decode("utf-8", "replace"))
        if kind == "Tailscale":
            exe = Path(os.environ.get("ProgramFiles", "")) / "Tailscale" / "tailscale.exe"
            return vpn_state_from_tailscale_json(run([str(exe), "status", "--json"])) if exe.is_file() else ""
        if kind == "ZeroTier":
            pf = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles", "")
            bat = Path(pf) / "ZeroTier" / "One" / "zerotier-cli.bat"
            return vpn_state_from_zerotier_info(run(["cmd.exe", "/c", str(bat), "info"])) if bat.is_file() else ""
    except OSError:
        return ""
    return ""


def vpn_adapter_offline(adapter: dict, pref="auto") -> bool:
    """True for an overlay VPN adapter the evidence says is not connected (detect_vpn_adapters fills
    'vendor' and 'rx1' / 'rx2'); False for anything else or without evidence."""
    kind = vpn_kind(adapter.get("name", ""), adapter.get("ip", ""))
    if kind not in VPN_ONLINE_KINDS:
        return False
    return not vpn_decide_online(adapter.get("vendor", ""), adapter.get("rx1"), adapter.get("rx2"),
                                 vpn_pref_normalize(pref) == "auto")


def select_vpn_adapter(adapters: list, pref="auto"):
    """The adapter to host over: {'name', 'ip'} from `adapters` (up adapters with an IPv4), or None.
    auto: the best of Radmin, Hamachi, Tailscale, ZeroTier (a commercial VPN is never taken unasked);
    off: none; else the first whose name contains `pref` (any case). A VPN that is installed but not
    connected is skipped."""
    pref = vpn_pref_normalize(pref)
    if pref == "off":
        return None
    best, best_score = None, -1
    for a in adapters:
        if not vpn_usable_ip(a.get("ip", "")) or vpn_adapter_offline(a, pref):
            continue
        if pref == "auto":
            score = VPN_AUTO_RANK.get(vpn_kind(a.get("name", ""), a["ip"]), -1)
        else:
            score = 0 if pref.lower() in a.get("name", "").lower() else -1
        if score > best_score:
            best, best_score = a, score
    return best


def vpn_is_nightwatch(adapter: dict) -> bool:
    """The Nightwatch OpenVPN tunnel: an OpenVPN-type adapter holding a tunnel player address (10.8.0.2 - 10.8.3.254)."""
    n = str(adapter.get("name", "")).lower()
    m = re.fullmatch(r"10\.8\.([0-3])\.(\d{1,3})", adapter.get("ip", "") or "")
    if not m or not any(k in n for k in ("tap-windows", "openvpn", "wintun", "tun0")):
        return False
    return (int(m.group(1)), int(m.group(2))) not in ((0, 0), (0, 1), (3, 255)) and int(m.group(2)) <= 255


def select_vpn_secondaries(adapters: list, pref, primary) -> list:
    """The other VPNs that are up beside `primary` (auto only; the game's vpn_secondaries): friends on those join
    at their own address. [{'label', 'ip'}]."""
    if not primary or vpn_pref_normalize(pref) != "auto" or os.environ.get("BB_PARTY_VPN_PICK") == "0":
        return []
    out = []
    for a in adapters:
        ip = a.get("ip", "")
        if a is primary or ip == primary.get("ip") or not vpn_usable_ip(ip) or vpn_adapter_offline(a, "auto"):
            continue
        if vpn_is_nightwatch(a):
            out.append({"label": "Nightwatch VPN", "ip": ip})
        elif VPN_AUTO_RANK.get(vpn_kind(a.get("name", ""), ip), -1) >= 0:
            out.append({"label": vpn_adapter_label(a), "ip": ip})
    return out


def vpn_adapter_label(adapter: dict) -> str:
    kind = vpn_kind(adapter.get("name", ""), adapter.get("ip", ""))
    return kind if kind and kind != "other" else str(adapter.get("name", "")).split(" / ")[0]


def detect_vpn_adapters() -> list:
    """The up IPv4 adapters of this PC as [{'name': 'friendly / description', 'ip'}] (Windows; PowerShell,
    about a second: call it from a thread). [] when it cannot be asked."""
    if os.name != "nt":
        return []
    # rx: the adapter's receive counters (bytes, unicast, non-unicast), read twice 2 s apart for an overlay VPN
    # whose app has no status we can read (the evidence of last resort that it is online).
    script = ("function Rx($i){ $x=[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | "
              "Where-Object { $_.Supports([Net.NetworkInformation.NetworkInterfaceComponent]::IPv4) -and "
              "$_.GetIPProperties().GetIPv4Properties().Index -eq $i } | Select-Object -First 1; "
              "if($x){ $s=$x.GetIPv4Statistics(); @([long]$s.BytesReceived,[long]$s.UnicastPacketsReceived,"
              "[long]$s.NonUnicastPacketsReceived) } } "
              "$r=@(Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { $n=$_; "
              "Get-NetIPAddress -InterfaceIndex $n.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
              "ForEach-Object { [pscustomobject]@{name=($n.Name + ' / ' + $n.InterfaceDescription); ip=$_.IPAddress; "
              "idx=$n.ifIndex; rx1=$null; rx2=$null} } }); "
              "if($env:BB_VPN_RX -ne '0'){ $v=@($r | Where-Object { $_.name -match 'radmin|hamachi|zerotier|tailscale' }); "
              "foreach($a in $v){ $a.rx1=Rx $a.idx }; if($v.Count){ Start-Sleep -Seconds 2 }; "
              "foreach($a in $v){ $a.rx2=Rx $a.idx } }; "
              "ConvertTo-Json -Compress -InputObject $r")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=25,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        data = json.loads(out) if out else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    if isinstance(data, dict):
        data = [data]
    found = []
    for d in data:
        if not isinstance(d, dict):
            continue
        a = {"name": str(d.get("name", "")), "ip": str(d.get("ip", ""))}
        kind = vpn_kind(a["name"], a["ip"])
        if kind in VPN_ONLINE_KINDS and os.environ.get("BB_PARTY_VPN_PROBE", "1") != "0":
            a["vendor"] = vpn_vendor_state(kind)
            for key in ("rx1", "rx2"):
                v = d.get(key)
                if isinstance(v, list) and len(v) == 3 and all(isinstance(x, int) for x in v):
                    a[key] = v
        found.append(a)
    return found


def party_code_problem(code: str) -> str:
    """'' when `code` is a party code (BBP3- / BBP2- / BBP1-...) or host:port, else what is wrong with it."""
    code = (code or "").strip()
    if not code:
        return f"enter the party code the host gave you (like {PARTY_CODE_EXAMPLE}) or host:port"
    if code.upper().startswith(PARTY_CODE_PREFIXES):
        if not PARTY_CODE_RE.match(code):
            return f"a party code looks like {PARTY_CODE_EXAMPLE} (0-9 and A-Z without U, in groups)"
        return "" if party_code_flags(code) is not None else "this party code has a typo (checksum mismatch)"
    if is_bare_address(code):
        return ""  # the party port is added
    m = PARTY_HOSTPORT_RE.match(code)
    if m:
        port = int(m.group(2))
        return "" if 1 <= port <= 65535 else "the port after : must be 1-65535"
    return f"not a party code (like {PARTY_CODE_EXAMPLE}) or host:port"


PARTY_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
PARTY_FLAG_LAN, PARTY_FLAG_PASSWORD = 1, 2  # party_code.h kCodeFlagLan / kCodeFlagPasswordRequired


def _crc8(data: bytes) -> int:
    """party_code.h crc8: poly 0x07, init 0."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


# BBP3 check widths 8..12 -> CRC polynomial (party_code.cpp crc_bits)
_CRC_BITS_POLY = {8: 0x07, 9: 0x119, 10: 0x233, 11: 0x385, 12: 0x80F}


def _crc_bits(bits, k: int) -> int:
    """party_code.cpp crc_bits: a k-bit CRC over a bit list, MSB first, init all ones."""
    poly, mask = _CRC_BITS_POLY[k], (1 << k) - 1
    reg = mask
    for b in bits:
        top = ((reg >> (k - 1)) & 1) ^ b
        reg = (reg << 1) & mask
        if top:
            reg ^= poly
    return reg


def _v3_payload_bits(wire: int) -> int:
    """flags(4) | ipv4 32 (LAN: 8) | port 16 (none with flag 8) | secret 48 (password: 32)."""
    return 4 + (8 if wire & PARTY_FLAG_LAN else 32) + (0 if wire & 8 else 16) + (32 if wire & PARTY_FLAG_PASSWORD else 48)


def _v3_symbols(wire: int) -> int:
    return (_v3_payload_bits(wire) + 8 + 4) // 5


def encode_party_code_v3(flags: int, ip, port: int, secret: bytes) -> str:
    """A BBP3 code (party_code.h) - the game writes these; here for tests and examples."""
    wire = (flags & 7) | (8 if port == PARTY_DEFAULT_PORT else 0)
    bits = []

    def put(v, n):
        bits.extend((v >> i) & 1 for i in range(n - 1, -1, -1))

    put(wire, 4)
    for b in (ip[3:] if wire & PARTY_FLAG_LAN else ip):
        put(b, 8)
    if not wire & 8:
        put(port, 16)
    for b in secret[:4 if wire & PARTY_FLAG_PASSWORD else 6]:
        put(b, 8)
    symbols = _v3_symbols(wire)
    k = symbols * 5 - len(bits)
    put(_crc_bits(bits, k), k)
    sym = "".join(PARTY_CODE_ALPHABET[int("".join(map(str, bits[i:i + 5])), 2)] for i in range(0, len(bits), 5))
    return "BBP3" + "".join("-" + sym[i:i + 4] for i in range(0, len(sym), 4))


def _symbols_to_bytes(vals, n):
    """Crockford symbols -> n bytes (zero padding bits), else None."""
    if len(vals) != (n * 8 + 4) // 5:
        return None
    acc = bits = 0
    raw = bytearray()
    for v in vals:
        acc = (acc << 5) | v
        bits += 5
        if bits >= 8:
            raw.append((acc >> (bits - 8)) & 0xFF)
            bits -= 8
    if acc & ((1 << bits) - 1):
        return None
    return bytes(raw)


def party_code_flags(code: str):
    """The flags byte of a valid BBP3 / BBP2 / BBP1 code (checksum checked, as the game decodes it),
    else None (host:port, a typo, empty)."""
    t = (code or "").strip().upper()
    if not t.startswith(PARTY_CODE_PREFIXES):
        return None
    vals = []
    for c in t[4:]:
        if c in "- \t":
            continue
        c = {"I": "1", "L": "1", "O": "0"}.get(c, c)
        if c not in PARTY_CODE_ALPHABET:
            return None
        vals.append(PARTY_CODE_ALPHABET.index(c))
    if t[3] == "3":
        # flags(4) | ipv4 | port | secret | check (party_code.h), bit packed
        if not vals:
            return None
        wire = vals[0] >> 1
        if len(vals) != _v3_symbols(wire):
            return None
        bits = [(v >> i) & 1 for v in vals for i in range(4, -1, -1)]
        payload = _v3_payload_bits(wire)
        k = len(bits) - payload
        check = int("".join(map(str, bits[payload:])), 2)
        if check != _crc_bits(bits[:payload], k):
            return None
        port_ok = wire & 8 or int("".join(map(str, bits[4 + (8 if wire & PARTY_FLAG_LAN else 32):][:16])), 2) != 0
        return wire & 7 if port_ok else None
    if t[3] == "2":
        # flags | ipv4[4] (LAN: last octet) | port[2] (absent with flag 8) | secret[6] | crc8
        if len(vals) < 2:
            return None
        wire = (vals[0] << 3 | vals[1] >> 2) & 0xFF
        size = 1 + (1 if wire & PARTY_FLAG_LAN else 4) + (0 if wire & 8 else 2) + 6 + 1
        raw = _symbols_to_bytes(vals, size)
        if raw is None or _crc8(raw[:-1]) != raw[-1] or wire & ~0x0F:
            return None
        return wire & ~8
    raw = _symbols_to_bytes(vals, 18)
    if raw is None or raw[0] != 1 or _crc16_ccitt(raw[:16]) != (raw[16] << 8 | raw[17]):
        return None
    return raw[1]


def party_password_problem(code: str, password: str) -> str:
    """'' unless the code says the host uses a password and none is entered."""
    flags = party_code_flags(code)
    if flags is not None and flags & PARTY_FLAG_PASSWORD and not (password or "").strip():
        return "This party needs a password"
    return ""


def party_tracing_warning(mode: str, tracing: bool) -> str:
    """The warning for Debug tracing in a party game, or "" (playtest 1: a guest with tracing on
    logged 20 MB per run, hundreds of hang dumps and ran slower)."""
    if not mode or not tracing:
        return ""
    return ("Debug tracing is on (Advanced / Debug): party games run slower with it and write very "
            "large logs. Turn it off unless a developer asked for it.")


def party_user_dir() -> Path:
    """The game's user folder as run.bat finds it: BB_USER_DIR, else <BB_DATA_DIR or launcher dir>\\user."""
    user = os.environ.get("BB_USER_DIR")
    if user:
        return Path(user)
    return Path(os.environ.get("BB_DATA_DIR", str(APP_DIR))) / "user"


# ---- Community Chalice glyphs (bbport.ini chalice_glyphdb, 0.8.1): Noxde's list, fetched on demand ----
# Noxde's "Add dungeons to Bloodborne save" (Nexus mod 121), https://gist.github.com/Noxde/a29f699f4175bf315d9bd4baeebefb66 .
# Only when the checkbox is on: the gist is downloaded from GitHub's API, strictly validated (bad entries dropped) and cached
# in <user dir>/community/chalice_glyphs.json, which the game reads; nothing of it is in the repository or a release. The
# records carry the creators' names: they are never shown, logged or copied (the game's own FormData has none).
GLYPHDB_GIST = "https://api.github.com/gists/a29f699f4175bf315d9bd4baeebefb66"
GLYPHDB_CATEGORIES = ("farming", "equipment", "bloodgems", "testing")
GLYPHDB_RECORD_BYTES = 124  # one altar slot of the save (0x7c bytes)
GLYPHDB_DESC_MAX = 200
GLYPHDB_NAME_AT = 92  # the creator's name field starts here (docs/party/chalice.md 12.1)
GLYPHDB_MAX_AGE_S = 7 * 24 * 3600
GLYPHDB_MAX_BYTES = 4 << 20


def glyphdb_cache_path() -> Path:
    return party_user_dir() / "community" / "chalice_glyphs.json"


def _glyphdb_record(value) -> str:
    """The record as 248 hex digits: a list of 124 byte values ("0x1d" strings or ints), or a hex string. '' if bad."""
    if isinstance(value, str):
        text = value.replace("0x", "").replace(" ", "").replace(",", "")
        return text.lower() if re.fullmatch(r"[0-9a-fA-F]{%d}" % (GLYPHDB_RECORD_BYTES * 2), text) else ""
    if not isinstance(value, list) or len(value) != GLYPHDB_RECORD_BYTES:
        return ""
    out = []
    for item in value:
        if isinstance(item, bool):
            return ""
        if isinstance(item, int):
            number = item
        elif isinstance(item, str) and re.fullmatch(r"0[xX][0-9a-fA-F]{1,2}", item):
            number = int(item, 16)
        else:
            return ""
        if not 0 <= number <= 255:
            return ""
        out.append("%02x" % number)
    return "".join(out)


def glyphdb_validate(dungeons) -> tuple:
    """(cache dict, dropped count) from the gist's dungeons.json (already parsed): {category: [{glyph, bytes, desc}]}.
    An entry stays only with a glyph [a-z0-9]{8,9}, exactly 124 bytes and a description (whitespace folded, control characters removed, cut to 200
    characters with an ellipsis); the cache keeps glyph, category, desc and the record as hex. Never raises."""
    glyphs, dropped, seen = [], 0, set()
    if isinstance(dungeons, dict):
        for cat in GLYPHDB_CATEGORIES:
            rows = dungeons.get(cat)
            for row in rows if isinstance(rows, list) else []:
                is_row = isinstance(row, dict)
                glyph = row.get("glyph") if is_row else None
                desc = row.get("desc") if is_row else None
                rec = _glyphdb_record(row.get("bytes")) if is_row else ""
                glyph = glyph.strip().lower() if isinstance(glyph, str) else ""
                if isinstance(desc, str):  # line breaks / tabs in a description become spaces; other control chars go
                    desc = " ".join("".join(ch if ch.isprintable() or ch.isspace() else "" for ch in desc).split())
                if (not re.fullmatch(r"[a-z0-9]{8,9}", glyph) or glyph in seen or not rec
                        or not isinstance(desc, str) or not desc):
                    dropped += 1
                    continue
                seen.add(glyph)
                # Bytes 92..123 of a record are the creator's name: never kept (the game builds the dungeon without it).
                rec = rec[:GLYPHDB_NAME_AT * 2] + "00" * (GLYPHDB_RECORD_BYTES - GLYPHDB_NAME_AT)
                desc = desc.strip()
                if len(desc) > GLYPHDB_DESC_MAX:  # a long description is cut, the entry stays
                    desc = desc[:GLYPHDB_DESC_MAX - 3].rstrip() + "..."
                glyphs.append({"glyph": glyph, "cat": cat, "desc": desc, "rec": rec})
    return {"version": 1, "glyphs": glyphs}, dropped


def glyphdb_from_gist(text: str) -> tuple:
    """(cache dict, dropped) from the gist API's JSON text; (None, 0) when it is not that document."""
    try:
        doc = json.loads(text)
        content = doc["files"]["dungeons.json"]
        if content.get("truncated") or not isinstance(content.get("content"), str):
            return None, 0
        return glyphdb_validate(json.loads(content["content"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, 0


def glyphdb_fetch(timeout: float = 15.0, opener=None) -> str:
    """The gist API's JSON text (HTTPS, certifi's CA bundle when present, at most 4 MB). Raises OSError / ValueError."""
    import ssl
    import urllib.request
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except Exception:  # certifi missing: the system's certificates
        context = ssl.create_default_context()
    request = urllib.request.Request(GLYPHDB_GIST, headers={"User-Agent": "bbport-launcher",
                                                            "Accept": "application/vnd.github+json"})
    open_url = opener or (lambda req: urllib.request.urlopen(req, timeout=timeout, context=context))
    with open_url(request) as reply:
        data = reply.read(GLYPHDB_MAX_BYTES + 1)
    if len(data) > GLYPHDB_MAX_BYTES:
        raise ValueError("reply too large")
    return data.decode("utf-8")


def glyphdb_write_cache(cache: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cache, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def glyphdb_refresh(force: bool = False, fetch=None, path: Path = None, now: float = None) -> str:
    """Refreshes the cache when it is missing or older than a week (or `force`). Returns a one-line status without any
    list content: 'cached N', 'fresh N', 'offline, cached N', 'offline, none' or 'unusable'. Never raises."""
    import time
    path = path or glyphdb_cache_path()
    now = time.time() if now is None else now

    def cached_count() -> int:
        try:
            return len(json.loads(path.read_text(encoding="utf-8")).get("glyphs", []))
        except (OSError, ValueError, AttributeError):
            return 0

    try:
        if not force and path.is_file() and now - path.stat().st_mtime < GLYPHDB_MAX_AGE_S and cached_count():
            return f"fresh {cached_count()}"
    except OSError:
        pass
    try:
        cache, dropped = glyphdb_from_gist((fetch or glyphdb_fetch)())
    except (OSError, ValueError):
        cache = None
    if cache is None:
        n = cached_count()
        return f"offline, cached {n}" if n else "offline, none"
    if not cache["glyphs"]:
        return "unusable"
    try:
        glyphdb_write_cache(cache, path)
    except OSError:
        return "unusable"
    return f"cached {len(cache['glyphs'])}" + (f" ({dropped} dropped)" if dropped else "")


def parse_party_codes(text: str) -> tuple:
    """(internet, lan) from party_code.txt ("internet=..." / "lan=..." lines; a bare line counts as
    the Internet code). Either may be ''."""
    internet = lan = ""
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if ln.startswith("internet="):
            internet = ln[len("internet="):].strip()
        elif ln.startswith("lan="):
            lan = ln[len("lan="):].strip()
        elif ln and not internet:
            internet = ln
    return internet, lan


def read_party_codes() -> tuple:
    """(internet, lan): the codes the hosting game wrote to <user dir>\\party_code.txt ('' if none)."""
    try:
        text = (party_user_dir() / "party_code.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", ""
    return parse_party_codes(text)


def revoke_party_code(user_dir: Path) -> list:
    """New party code (the Party tab's button, the game not running): forgets the host's code
    secret so the next hosting start makes a new code (party_code.h pick_host_secret): deletes
    party_secret.txt, the old codes in party_code.txt and a crash marker (party_state.json: it
    carries the secret too) and drops party.json's host_secret (the menu flow's copy). Returns
    the names of what it changed."""
    changed = []
    for name in ("party_secret.txt", "party_code.txt", "party_state.json"):
        path = user_dir / name
        try:
            path.unlink()
            changed.append(name)
        except FileNotFoundError:
            pass
        except OSError:
            pass
    flow = user_dir / "party.json"
    try:
        data = json.loads(flow.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and "host_secret" in data:
        del data["host_secret"]
        write_whole(flow, json.dumps(data, indent=2) + "\n")
        changed.append("party.json")
    return changed


def read_party_code() -> str:
    """The code to give friends: the Internet code, else the LAN code ('' if none)."""
    internet, lan = read_party_codes()
    return internet or lan


def party_saves_module():
    """scripts\\party_saves.py: the separate party save folder helpers."""
    scripts_dir = str(APP_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import party_saves
    return party_saves


def party_offline_module():
    """scripts\\party_offline.py: a party character copied to the single-player saves, cleaned."""
    scripts_dir = str(APP_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import party_offline
    return party_offline


def save_editor_module():
    """scripts\\save_editor.py: export a save for a save editor and import it back."""
    scripts_dir = str(APP_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import save_editor
    return save_editor


def party_session_module():
    """scripts\\party_session.py: party session snapshots (Undo last party session, the check after)."""
    scripts_dir = str(APP_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import party_session
    return party_session


PARTY_RENDEZVOUS_TIP = (
    "When a direct connection fails, your address is posted on the public BitTorrent DHT under a key only "
    "your party can compute, so the host finds you and punches through both routers without a guest code. "
    "DHT nodes can see your IP, like with any torrent client. Both the host and the guest must turn it on. "
    "Off: the guest sends the host its guest code (the host uses Add a guest code), or use port forwarding "
    "or a VPN. Also in the game: System > Party Settings > Party network. Default: off (BB_PARTY_RENDEZVOUS=1/0).")


PARTY_MEMBER_RELAY_TIP = (
    "When a guest cannot reach the host directly but can reach another party member, it joins through "
    "that member, who forwards its traffic to the host (the stuck guest pastes the member's guest code, or "
    "both find each other through the DHT option). Only party members (the party code and password are "
    "checked), at most 4 per member; it uses some of the member's upload (~3 KB/s per relayed player in play, "
    "at most 128 KB/s each). "
    "Also in the game: System > Party Settings > Party network. Default: on (BB_PARTY_MEMBER_RELAY=1/0).")
PARTY_IPV6_TIP = (
    "When both PCs have a global IPv6 address, the party link and the game's traffic try IPv6 before any "
    "relay: no NAT in the way, which helps players behind carrier-grade NAT. A host whose IPv4 port is not "
    "open then puts its IPv6 address into the party code (a longer code that shows this PC's IPv6 address: "
    "a temporary privacy address where Windows has one, so the code changes when it does). Also in the game: System > Party Settings > Party "
    "network. Default: off (BB_PARTY_IPV6=1/0).")


PARTY_OPEN_TIP = (
    "Host only, and only without a password. Players on your own LAN or VPN network (Radmin, Tailscale, "
    "ZeroTier, the Nightwatch VPN) can then join with just your address, like 192.168.1.5:9307: no party "
    "code, no password. Anyone on those networks can join, and the party's key is not secret there, so use it "
    "only on networks you trust. Strangers on the internet still cannot join. A password turns this off. "
    "Off by default (bbport.ini party_open; in the game: System > Party Settings > Party access).")


PARTY_OPEN_ANY_LEVEL_TIP = (
    "Host only. An open game (no password, a plain address join) is normally held to the game's co-op level range: a "
    "host at level 100 takes players from 60 to 140. On: any level can join your open game, and none is removed "
    "later. Password and party-code joins never had a range; invaders keep theirs. Your own setting. Off by default "
    "(bbport.ini party_open_any_level, env BB_PARTY_OPEN_ANY_LEVEL; in the game: System > Party Settings > Party access > Any level can join).")


PARTY_MAX_INVADERS_CHOICES = ["1", "2"]
PARTY_MAX_INVADERS_TIP = (
    "Host only, with Allow invaders on: how many invaders may be in your world at once, 1 or 2. They count against Max "
    "players and the game's four player slots (host + guests + invaders). Default 1 (bbport.ini party_max_invaders, env "
    "BB_PARTY_MAX_INVADERS; in the game: System > Party Settings > Party access > Max invaders).")
PARTY_LARGE_TIP = (
    "Offer 5 and 6 players in Max players (the host and four or five others; an invader takes one of the seats). Experimental: "
    "the game was made for 4. 5 players use the game's five seats as they are; 6 patch the game's player tables when it starts "
    "(every player of a 6-player party runs the same patch set: a player who joins a 6-player host gets it for that start). "
    "Games on one PC need about 4 GB of memory each. Off by default (BB_PARTY_LARGE, launcher setting party_large). A player "
    "who joins uses the host's value whatever this says.")
PARTY_INVADERS_TIP = (
    "Host only. Other players can invade your world as a hostile phantom from the public lists (the VPN or LAN lists, "
    "the Nightwatch VPN lobby): they need no password, you and your guests are told, one invader at a time, never in a "
    "boss fight, a loading screen or a cutscene, and never when your party is full (4 players). You can block an "
    "invader for the session from the game. Off by default: nobody can invade you and the lists do not offer your game "
    "for invasions (bbport.ini party_invaders, env BB_PARTY_INVADERS; in the game: System > Party Settings > Party access > Allow invaders).")


def party_open_available(mode: str, password: str) -> bool:
    """Whether the Open party option means anything now: hosting, and no password (the password decides then)."""
    return mode == "host" and not (password or "").strip()


def party_env(s: dict) -> dict:
    """BB_PARTY_* environment from launcher settings; party off unsets every variable."""
    keys = ["BB_PARTY", "BB_PARTY_NAME", "BB_PARTY_PORT", "BB_PARTY_CODE", "BB_PARTY_PASSWORD",
            "BB_PARTY_UPNP", "BB_PARTY_STUN", "BB_PARTY_PUBLIC_ADDR", "BB_PARTY_MAX",
            "BB_PARTY_SEAMLESS", "BB_PARTY_DIRECT_SUMMON", "BB_PARTY_AUTO", "BB_PARTY_SAVE", "BB_PARTY_START",
            "BB_PARTY_GUEST_INSIGHT", "BB_SAVE_BACKUP_MINUTES", "BB_SAVE_BACKUP_KEEP", "BB_PARTY_RENDEZVOUS",
            "BB_PARTY_MEMBER_RELAY", "BB_PARTY_IPV6", "BB_PARTY_VPN", "BB_PARTY_OPEN", "BB_PARTY_INVADERS", "BB_PARTY_MAX_INVADERS", "BB_PARTY_INVADE", "BB_PARTY_LARGE"]
    keys += [env_name for _, env_name, _ in PARTY_SWITCHES]
    # bbport.ini's (unset here, so a stale variable never overrides the ini; BB_PARTY_GUEST_INSIGHT too)
    keys += [env_name for _, env_name, _ in PARTY_INI_SWITCHES]
    env = dict.fromkeys(keys)
    mode = str(s.get("party_mode", "") or "")
    if mode not in ("host", "join"):
        return env
    name = str(s.get("party_name", "") or "").strip()
    port = party_port(s.get("party_port", ""))
    max_players = str(s.get("party_max", "3"))
    stun = str(s.get("party_stun", "") or "").strip()
    public = str(s.get("party_public_addr", "") or "").strip()
    password = str(s.get("party_password", "") or "")
    env["BB_PARTY"] = mode
    env["BB_PARTY_NAME"] = name if party_name_ok(name) else party_default_name()
    env["BB_PARTY_PORT"] = str(port or PARTY_DEFAULT_PORT)
    if mode == "join":
        code = str(s.get("party_code", "") or "").strip()
        code = with_party_port(code)  # a bare IP gets the party port
        env["BB_PARTY_CODE"] = (code.upper() if code.upper().startswith(PARTY_CODE_PREFIXES) else code) or None
    env["BB_PARTY_PASSWORD"] = password or None
    env["BB_PARTY_UPNP"] = "1" if s.get("party_upnp", True) else "0"
    # Hole punching through the public BitTorrent DHT: opt-in (it shares the IP with DHT nodes).
    env["BB_PARTY_RENDEZVOUS"] = "1" if s.get("party_rendezvous", False) else "0"
    # F2 (0.7.1): a member relays for a guest that cannot reach the host (on); IPv6 before any relay (off).
    env["BB_PARTY_MEMBER_RELAY"] = "1" if s.get("party_member_relay", True) else "0"
    env["BB_PARTY_IPV6"] = "1" if s.get("party_ipv6", False) else "0"  # off by default (0.7.1 decision)
    env["BB_PARTY_STUN"] = stun or None  # game default: stun.l.google.com:19302; "off" disables
    env["BB_PARTY_PUBLIC_ADDR"] = (public or None) if mode == "host" else None
    # 0.8.0 (CL-10e56b): 5 players (the engine's seats, invaders included) only with "Large parties" on (off by default).
    large = bool(s.get("party_large", False))
    env["BB_PARTY_MAX"] = max_players if max_players in (PARTY_MAX_CHOICES_LARGE if large else PARTY_MAX_CHOICES) else "3"
    # BB_PARTY_LARGE=1: 5 players (the engine's five seats); =2: 6 players (the 6-seat patch set, docs/party/six_players.md)
    env["BB_PARTY_LARGE"] = "0" if not large else "2" if env["BB_PARTY_MAX"] == "6" else "1"
    env["BB_PARTY_SEAMLESS"] = "1" if s.get("party_seamless", True) else "0"
    env["BB_PARTY_DIRECT_SUMMON"] = "1" if s.get("party_direct_summon", True) else "0"
    env["BB_PARTY_AUTO"] = "1" if s.get("party_auto", True) else "0"
    # Always the party saves (user\savedata_party): co-op sync never touches a single-player save
    # (docs/party/ingame_flow.md); the old "shared" choice is gone.
    env["BB_PARTY_SAVE"] = "separate"
    # The My Party tab's launch options (defaults = the game's defaults, docs/PARTY.md)
    start = str(s.get("party_start", "") or "")
    env["BB_PARTY_START"] = start if start in dict(PARTY_START_CHOICES).values() else PARTY_START_CHOICES[0][1]
    minutes = str(s.get("party_backup_minutes", "10"))
    env["BB_SAVE_BACKUP_MINUTES"] = minutes if minutes in PARTY_BACKUP_MINUTES_CHOICES else "10"
    keep = str(s.get("party_backup_keep", "10"))
    env["BB_SAVE_BACKUP_KEEP"] = keep if keep in PARTY_BACKUP_KEEP_CHOICES else "10"
    for key, env_name, default in PARTY_SWITCHES:
        env[env_name] = "1" if s.get(key, default) else "0"
    return env


def party_log_env(s: dict) -> dict:
    """BB_PARTY_LOG / BB_PARTY_LOG_AREAS from the Advanced tab (None = unset: Normal, every area)."""
    level = str(s.get("party_log_level", "") or "").lower()
    env = {"BB_PARTY_LOG": level if level in ("verbose", "trace") else None, "BB_PARTY_LOG_AREAS": None}
    areas = s.get("party_log_areas")
    known = [key for key, _ in PARTY_LOG_AREAS]
    if env["BB_PARTY_LOG"] and isinstance(areas, list):
        picked = [a for a in known if a in areas]
        if len(picked) < len(known):
            env["BB_PARTY_LOG_AREAS"] = ",".join(picked) if picked else "none"
    return env


# launcher_settings.json window_rev: one-time change of the saved window mode.
#   1 (0.7.4): Borderless became the default; a saved exclusive Fullscreen moves to Borderless once
#              (exclusive fullscreen lost the GPU on laptops with hybrid graphics, especially at
#              Alt+Tab). Fullscreen chosen again after that stays.
WINDOW_REV = 1


def window_mode_setting(s: dict) -> str:
    """The window mode of launcher settings: windowed / borderless / fullscreen (WINDOW_REV)."""
    mode = str(s.get("window_mode") or "").lower()
    if mode not in ("windowed", "borderless", "fullscreen"):
        # Before window_mode (Mrsuss60 e2a647d) only the fullscreen toggle; nothing saved: the default.
        legacy = s.get("feat_fullscreen", s.get("fullscreen"))
        mode = "borderless" if legacy is None else ("fullscreen" if legacy else "windowed")
    if mode == "fullscreen" and int(s.get("window_rev", 0) or 0) < WINDOW_REV:
        mode = "borderless"
    return mode


def migrate_window_mode(s: dict) -> bool:
    """Does the WINDOW_REV change in `s` (launcher settings) once; True when `s` changed."""
    if int(s.get("window_rev", 0) or 0) >= WINDOW_REV:
        return False
    mode = window_mode_setting(s)
    s["window_mode"] = mode
    s["feat_fullscreen"] = mode == "fullscreen"
    s["window_rev"] = WINDOW_REV
    return True


def zstd_files_dir(s: dict) -> Path:
    """The folder of converted game files (bb-zstdpack): the launcher setting zstd_dir, else next to the game folder
    (<game folder>-zstd). Delete it to go back to the original files."""
    custom = str(s.get("zstd_dir", "") or "").strip()
    if custom:
        return Path(custom)
    game = resolve_game_dir(s.get("eboot", "")) if s.get("eboot") else None
    return (game.parent / (game.name + "-zstd")) if game is not None else APP_DIR / "zstd-game"


def zstd_files_summary(folder: Path) -> tuple:
    """(converted file count, finished, bytes) from <folder>/bbzstd.manifest; (0, False, 0) without one."""
    try:
        count, done, size = 0, False, 0
        with open(folder / "bbzstd.manifest", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("F" + chr(9)):
                    parts = line.rstrip().split(chr(9))
                    count += 1
                    size += int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
                elif line.startswith("DONE"):
                    done = True
        return count, done, size
    except OSError:
        return 0, False, 0


def settings_env(s: dict) -> dict:
    """BB_* environment for run.bat from launcher settings (None = unset the variable).

    Shared by the GUI and `launcher.py --write-env` (run.bat started without the launcher).
    Defaults match the GUI's defaults for a missing launcher_settings.json.
    """
    def on(key, default=True):
        return bool(s.get(key, default))

    env = {}
    game_dir = resolve_game_dir(s.get("eboot", "")) if s.get("eboot") else None
    if game_dir is not None:
        env["BB_GAME_DIR"] = str(game_dir)
    fps_choice = str(s.get("fps", "uncap"))
    if fps_choice in FPS_PRESET_VALUES or not fps_choice.isdigit():
        env["BB_FPS"] = fps_choice
        env["BB_FPS_LIMIT"] = None
    else:
        env["BB_FPS"] = "uncap"
        env["BB_FPS_LIMIT"] = fps_choice
    env["BB_MODS_ENABLED"] = "1" if on("mods") else "0"
    # zstd081: converted game files (bb-zstdpack) for faster loads; only a finished conversion is used.
    zdir = zstd_files_dir(s)
    env["BB_ZSTD_DIR"] = str(zdir) if on("zstd_files", False) and zstd_files_summary(zdir)[0] else None
    env["BB_DREAM_MIRROR"] = None if on("dream_mirror") else "0"
    env["BB_LAMP_TRAVEL"] = None if on("lamp_travel") else "0"
    # Game settings (the upscaler, object motion, the HUD, M&K mode, shader options, motion blur
    # resolution, the effect patches) live in bbport.ini only: no BB_* override from the launcher
    # (GAME_SETTING_ENVS; the variables stay for scripts and tests).
    env["BB_OVERLAY"] = None if on("feat_overlay") else "0"
    env["BB_FPS_PATCH"] = None if on("feat_fps_patch") else "0"
    env["BB_FRAME_HOOKS"] = None if on("feat_frame_hooks") else "0"

    # Resolution scaling
    res_choice = s.get("res", RES_CHOICES[0])
    if res_choice not in RES_CHOICES:  # including LEGACY_RES_DEFAULT
        res_choice = RES_CHOICES[0]
    env["BB_RENDER_RES"] = res_choice if on("feat_res_scaling") and res_choice != RES_CHOICES[0] else None

    env["BB_TRACE"] = "1" if on("feat_tracing") else "0"
    env["BB_TIMEOUT"] = str(s.get("timeout", "0")).split()[0]
    env["BB_WATCHDOG"] = None if on("feat_watchdog") else "0"
    env["BB_PREP_WORKERS"] = None if on("feat_draw_prep") else "0"
    # Window mode (Mrsuss60 e2a647d): Windowed / Borderless / Fullscreen; older settings only have
    # the fullscreen toggle. The game reads BB_WINDOW_MODE, BB_FULLSCREEN stays for older builds.
    win_mode = window_mode_setting(s)
    env["BB_WINDOW_MODE"] = win_mode
    env["BB_FULLSCREEN"] = "1" if win_mode == "fullscreen" else "0"
    # Overlay menu toggle on gamepad L3 + R3 (Insert always works)
    env["BB_OVERLAY_PAD"] = "1" if on("feat_overlay_pad", False) else "0"

    # Upstream 0.5: the port's settings as pages of the game's System menu (BB_GAME_MENU=0: off),
    # the online/offline screen skipped by a game patch (scripts/patches.py adds it unless
    # BB_SKIP_NETWORK_CHOICE=0), the monitor (BB_DISPLAY) and gamepad (BB_GAMEPAD) to use.
    env["BB_GAME_MENU"] = None if on("feat_game_menu") else "0"
    env["BB_SKIP_NETWORK_CHOICE"] = "1" if on("feat_skip_network_choice") else "0"
    env["BB_DISPLAY"] = str(s.get("display") or "") or None
    env["BB_GAMEPAD"] = str(s.get("gamepad") or "") or None
    # Background pre-upload of GPU memory into VRAM: "" = run.bat's default (1), "2" full, "0" off.
    preupload = str(s.get("preupload", ""))
    env["BB_PREUPLOAD"] = preupload if preupload in ("0", "2") else None
    # Frame and readback statistics into logs\<time>.frames.csv / .readbacks.csv
    env["BB_SAVE_LOG"] = "1" if on("feat_save_log", False) else "0"
    # Sound timing log for crackle reports: late buffers, underruns, a summary per minute
    env["BB_AUDIO_LOG"] = "1" if on("feat_audio_log", False) else "0"
    # Loading log: one line per load step, and a report when a loading screen stays up for 40 s (stuck load reports).
    # Left unset when off so a BB_LOAD_TRACE the user set by hand still works.
    env["BB_LOAD_TRACE"] = "1" if on("feat_load_log", False) else None
    # Guest CPU savings (ported idea: droogie/bbhost): GX job barrier steal, work-pool node cache. Off by default.
    env["BB_JOB_BARRIER_STEAL"] = "1" if on("feat_job_barrier_steal", False) else "0"
    env["BB_WORKPOOL_NODE_CACHE"] = "1" if on("feat_workpool_node_cache", False) else "0"
    env["BB_BOSS_LOG"] = "1" if on("feat_boss_log", False) else "0"
    # Ludwig's health and party scaling after loads (wipe reports); the peers' network event states (packet 0x31 etc.)
    env["BB_PARTY_BOSS_HP_LOG"] = "1" if on("feat_boss_hp_log", False) else "0"
    env["BB_PARTY_EVENT_SYNC_LOG"] = "1" if on("feat_event_sync_log", False) else "0"
    env["BB_INPUT_LOG"] = "1" if on("feat_input_log", False) else "0"
    # Party network receive gap log: was a peer quiet, or this PC's receive thread late (outage reports)
    env["BB_NET_RXGAP_LOG"] = "1" if on("feat_net_rxgap_log", False) else "0"
    # Party arrival render log for black-world reports: did the 3D scene draw after a party travel
    env["BB_ARRIVAL_LOG"] = "1" if on("feat_arrival_log", False) else "0"
    # Party frame cost log (BB_PARTY_PERF): per-zone cost of the party code, for freeze reports
    env["BB_PARTY_PERF"] = "1" if on("feat_party_perf", False) else "0"
    # GPU crash detail (BB_BREADCRUMBS_TRANSFERS): a device-lost report names the copy that was running
    env["BB_BREADCRUMBS_TRANSFERS"] = "1" if on("feat_gpu_crash_detail", False) else "0"
    # Party spectate camera log: camera resets and jumps while a dead player spectates a boss fight
    # Online-heap watch: which game parts hold the memory of the online code, every 20 s, and each failed request
    env["BB_HEAP_WATCH_LOG"] = "1" if on("feat_heap_watch_log", False) else "0"
    env["BB_PARTY_SPECTATE_LOG"] = "1" if on("feat_spectate_log", False) else "0"
    # Party host-death lock log for frozen-guest reports: the HostDead locks every 0.25 s on a guest
    env["BB_HOSTDEAD_LOG"] = "1" if on("feat_hostdead_log", False) else "0"
    if on("feat_log_stall", False):
        env["BB_LOG_STALL_MS"] = "100"
    # Boot freeze dump: thread states when the game's start stands still for 20 s
    env["BB_BOOT_WATCHDOG"] = "20" if on("feat_boot_watchdog", False) else "0"
    # Mute the game while its window is in the background
    env["BB_MUTE_UNFOCUSED"] = "1" if on("feat_mute_unfocused") else "0"
    # Mouse & keyboard mode (bbport.ini mk_enabled), the performance HUD (show_hud), async shaders
    # (async_pipelines), pipeline libraries (gpl) and the shader indicator (compile_indicator) are
    # game settings: bbport.ini only (INI_FLAG_SETTINGS).
    env["BB_SHADER_PRECOMPILE"] = "1" if on("feat_shader_precompile") else "0"

    # Frame ahead queue (smooth frametimes & bound queue latency: 2 = balanced)
    frames_ahead = str(s.get("frames_ahead", "2"))
    env["BB_FRAMES_AHEAD"] = frames_ahead if frames_ahead in ("1", "2", "3") else "2"

    # Anisotropic filtering (0 = game default, 2/4/8/16 = forced)
    aniso_mapping = {c[0]: c[1] for c in ANISO_CHOICES}
    env["BB_ANISO"] = aniso_mapping.get(s.get("aniso", "16x"), "16")

    # Bloodborne.xml Patches; the ones the game's Effects page switches (EFFECT_PATCHES, model LOD)
    # come from bbport.ini through scripts/patches.py, not from here.
    active_patches = sorted(n for n in s.get("enabled_patches", ["Skip Intro"])
                            if n not in EFFECT_PATCHES and n not in MODEL_LOD_PATCHES)
    env["BB_PATCHES"] = ";".join(active_patches) if active_patches else None

    # Party co-op (BB_PARTY=host|join; off = every BB_PARTY_* unset)
    env.update(party_env(s))
    env.update(party_log_env(s))  # without a party too: user marks (F9) work in solo games
    if env["BB_PARTY"]:
        # The party needs the game's ONLINE title path: scripts/patches.py applies the skip
        # patch's online variant ("Party: Skip Online/Offline Choice (Online)").
        env["BB_SKIP_NETWORK_CHOICE"] = "online"
    return env


def write_env_bat(path: Path, settings_path: Path = SETTINGS_FILE):
    """Write the saved launcher settings as `set` lines for run.bat to `call`."""
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    # run.bat without the launcher after an update: the old launcher values move to bbport.ini once.
    try:
        migrate_ini_rev(bbport_ini_path())
        changed = migrate_settings_to_ini(data, bbport_ini_path()) is not None
        # The window mode's one-time change only in a saved file (none: the default, borderless).
        if settings_path.exists() and migrate_window_mode(data):
            changed = True
        if changed:
            write_whole(settings_path, json.dumps(data, indent=2))
    except OSError:
        pass
    lines = ["@echo off"]
    for key, value in settings_env(data).items():
        value = "" if value is None else value.replace('"', "").replace("%", "%%")
        lines.append(f'set "{key}={value}"')
    # cmd reads batch files in the OEM code page (non-ASCII game paths)
    path.write_text("\r\n".join(lines) + "\r\n", encoding="oem" if os.name == "nt" else "utf-8",
                    errors="replace", newline="")


# Mouse & keyboard tuning in bbport.ini (key: default, low, high), edited by the launcher's dialog
# and the in-game Controls tab; a running game re-reads them when the file changes.
MK_TUNING = {
    "mk_sens_x": (1.0, 0.1, 5.0),
    "mk_sens_y": (1.0, 0.1, 5.0),
    "mk_smoothing": (0.2, 0.0, 0.8),
    "mk_deadzone": (0.05, 0.0, 0.2),
}
# Mouse & keyboard mode's bindings (src/runtime_pad.c; scheme from Mrsuss60/bloodborne_pc_windows_port)
MK_BINDINGS = [
    ("Mouse movement", "Camera (right stick)"),
    ("Left click", "R1: attack"),
    ("Shift + left click", "R2: strong attack"),
    ("Right click", "L2: firearm / left hand"),
    ("Shift + right click", "L1: transform trick weapon"),
    ("Middle click / Q", "R3: lock on / reset camera"),
    ("Mouse side buttons", "L1 (back) / R2 (forward)"),
    ("Mouse wheel", "D-pad up / down: quick items, tools"),
    ("W A S D", "Move (left stick)"),
    ("Space", "Circle: dodge, run (hold)"),
    ("E / Enter", "Cross: interact, confirm"),
    ("R", "Square: use quick item"),
    ("X", "Triangle: use Blood Vial"),
    ("C / Z", "L3"),
    ("Tab / G", "Touchpad: gestures, menus"),
    ("Backspace", "Touchpad right side"),
    ("Esc / F1", "Options: game menu"),
    ("Arrows / 1 2 3 4", "D-pad up / down / left / right"),
    ("I J K L", "Camera (right stick)"),
    ("V / H", "Party: ping / gather the party (host)"),
]


# Frame generation (from Supermedo/bloodborne_pc PR #69 by FIocker): a game setting in bbport.ini
# (frame_generation / fg_backend, also in the in-game menus), applied at the next start. Off by
# default. (label, frame_generation, fg_backend)
FRAME_GENERATION_CHOICES = [
    ("Off", "off", "dlss"),
    ("DLSS FG 2x", "2x", "dlss"),
    ("DLSS FG 3x", "3x", "dlss"),
    ("DLSS FG 4x", "4x", "dlss"),
    ("FSR FG 2x", "2x", "fsr"),
]


# NVIDIA Reflex (same PR): bbport.ini reflex. Auto (default since 0.7.8) = on for an NVIDIA GPU whose driver has
# the extension, off elsewhere. (label, value)
REFLEX_CHOICES = [("Auto", "auto"), ("Off", "off"), ("On", "on"), ("On + Boost", "boost")]
# AMD Anti-Lag 2 (VK_AMD_anti_lag, 0.7.8): bbport.ini anti_lag, Auto = on for an AMD GPU whose driver has it.
ANTI_LAG_CHOICES = [("Auto", "auto"), ("Off", "off"), ("On", "on")]


# Button prompts (from deadinside28/bloodborne_pc 72e5c8ce): bbport.ini prompt_style, a game setting
# (also in game: Mouse & keyboard page, Insert > Controls), live. (label, value)
PROMPT_STYLE_CHOICES = [("Auto", "auto"), ("PlayStation", "playstation"), ("Xbox", "xbox"),
                        ("Nintendo", "nintendo"), ("Keyboard", "keyboard")]


def prompt_style_label(ini: dict) -> str:
    value = str(ini.get("prompt_style", "auto")).strip().lower()
    if value.isdigit() and int(value) < len(PROMPT_STYLE_CHOICES):
        value = PROMPT_STYLE_CHOICES[int(value)][1]
    return next((label for label, v in PROMPT_STYLE_CHOICES if v == value), PROMPT_STYLE_CHOICES[0][0])


# Texture quality (Mrsuss60/bloodborne_pc_windows_port 8841db5b, after deadinside28/bloodborne_pc):
# bbport.ini texture_quality, a game setting (also in game: Textures page, Insert > Effects), next start.
TEXTURE_QUALITY_CHOICES = [("Auto", "auto"), ("Full", "full"), ("Half", "half"), ("Quarter", "quarter")]


def texture_quality_label(ini: dict) -> str:
    value = str(ini.get("texture_quality", "auto")).strip().lower()
    return next((label for label, v in TEXTURE_QUALITY_CHOICES if v == value), TEXTURE_QUALITY_CHOICES[0][0])


def reflex_label(ini: dict) -> str:
    value = str(ini.get("reflex", "auto")).lower()
    value = {"0": "off", "1": "on", "2": "boost"}.get(value, value)
    return next((label for label, v in REFLEX_CHOICES if v == value), REFLEX_CHOICES[0][0])


def anti_lag_label(ini: dict) -> str:
    value = str(ini.get("anti_lag", "auto")).lower()
    value = {"0": "off", "1": "on"}.get(value, value)
    return next((label for label, v in ANTI_LAG_CHOICES if v == value), ANTI_LAG_CHOICES[0][0])


# Native HDR output (docs/party/ERSC_PARITY.md I4): game settings in bbport.ini (hdr,
# hdr_peak_nits, hdr_paper_white; also System > Game Settings > HDR in the game), off by default; on/off applies
# at the next start, the curve live. (label, value)
HDR_PEAK_CHOICES = [("Auto (display)", "auto"), ("400 nits", "400"), ("600 nits", "600"),
                    ("800 nits", "800"), ("1000 nits", "1000"), ("1500 nits", "1500"),
                    ("2000 nits", "2000"), ("4000 nits", "4000")]
HDR_PAPER_WHITE_CHOICES = [("80 nits", "80"), ("100 nits", "100"), ("150 nits", "150"),
                           ("200 nits (default)", "200"), ("250 nits", "250"), ("300 nits", "300"),
                           ("400 nits", "400")]


def hdr_peak_label(ini: dict) -> str:
    value = str(ini.get("hdr_peak_nits", "auto")).strip().lower()
    if value in ("", "0"):
        value = "auto"
    for label, v in HDR_PEAK_CHOICES:
        if v == value:
            return label
    return f"{value} nits" if value.isdigit() else HDR_PEAK_CHOICES[0][0]


def hdr_paper_white_label(ini: dict) -> str:
    value = str(ini.get("hdr_paper_white", "200")).strip()
    for label, v in HDR_PAPER_WHITE_CHOICES:
        if v == value:
            return label
    return f"{value} nits" if value.isdigit() else "200 nits (default)"


def hdr_ini(enabled: bool, peak_label: str, paper_label: str) -> dict:
    """bbport.ini keys of the launcher's HDR options (a custom value from the game menu is kept)."""
    def value_of(label, choices, fallback):
        for name, v in choices:
            if name == label:
                return v
        digits = label.split(" ")[0]
        return digits if digits.isdigit() else fallback
    return {"hdr": "1" if enabled else "0",
            "hdr_peak_nits": value_of(peak_label, HDR_PEAK_CHOICES, "auto"),
            "hdr_paper_white": value_of(paper_label, HDR_PAPER_WHITE_CHOICES, "200")}


def frame_generation_label(ini: dict) -> str:
    """The launcher's choice for bbport.ini's frame_generation / fg_backend (Off when unset)."""
    factor = str(ini.get("frame_generation", "off")).lower().rstrip("x")
    backend = "fsr" if str(ini.get("fg_backend", "dlss")).lower() in ("fsr", "1") else "dlss"
    if factor not in ("2", "3", "4"):
        return FRAME_GENERATION_CHOICES[0][0]
    if backend == "fsr":
        return "FSR FG 2x"
    return f"DLSS FG {factor}x"


def frame_generation_ini(label: str) -> dict:
    for name, factor, backend in FRAME_GENERATION_CHOICES:
        if name == label:
            return {"frame_generation": factor, "fg_backend": backend}
    return {"frame_generation": "off", "fg_backend": "dlss"}


def bbport_ini_path() -> Path:
    """bbport.ini as run.bat finds it: BB_CONFIG, else BB_DATA_DIR (default: the launcher's folder)."""
    if os.environ.get("BB_CONFIG"):
        return Path(os.environ["BB_CONFIG"])
    data_dir = Path(os.environ.get("BB_DATA_DIR") or ".")
    return (data_dir if data_dir.is_absolute() else APP_DIR / data_dir) / "bbport.ini"


def read_ini(path: Path) -> dict:
    values = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def ini_flag(path: Path, key: str, default: bool = True) -> bool:
    """A 0/1 game setting from bbport.ini (party_hud, party_name_tags): `default` when not set."""
    value = read_ini(path).get(key)
    return default if value is None or value == "" else value != "0"


def update_ini(path: Path, values: dict):
    """Sets keys of bbport.ini, keeping its other lines (the game's settings, key.* bindings)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = ["# bbport settings (in-game menu: Insert; L3+R3 with BB_OVERLAY_PAD=1)"]
        values = dict(values)
        values.setdefault("settings_rev", str(INI_SETTINGS_REV))  # a new file: nothing to migrate
    written = set()
    out = []
    for line in lines:
        key, sep, _ = line.partition("=")
        key = key.strip()
        if sep and not line.lstrip().startswith("#") and key in values:
            if key not in written:
                out.append(f"{key}={values[key]}")
                written.add(key)
            continue
        out.append(line)
    out += [f"{key}={value}" for key, value in values.items() if key not in written]
    path.parent.mkdir(parents=True, exist_ok=True)
    write_whole(path, "\n".join(out) + "\n")  # whole or not at all; a failed write leaves no .tmp behind


# ---- Game settings: bbport.ini is their one source of truth ----
# Settings that are also in the game's menus (System pages, Insert overlay) are read from bbport.ini
# when the launcher opens (and again when the game exits or the window gets the focus) and written
# there on change; the launcher sets no BB_* override for them at launch. Launch-only options stay
# in launcher_settings.json.

# Upscaler (bbport.ini upscaler=off|fsr3|fsr4|fsr411|taa|dlss): the game menu's labels and order
# (bbport_game_menu_pages.cpp "Upscaler" row). "Enable upscaler" off writes off.
UPSCALER_CHOICES = [("FSR 3.1", "fsr3"), ("FSR 4", "fsr4"), ("FSR 4.1.1", "fsr411"), ("TAA", "taa"),
                    ("DLSS", "dlss")]
UPSCALER_DEFAULT = "FSR 3.1"


def upscaler_state(ini: dict, remembered: str = "") -> tuple:
    """(enabled, label) for bbport.ini's upscaler; when off, the label is the last choice the
    launcher remembered (launcher_settings.json upscaler_choice), else FSR 3.1."""
    value = str(ini.get("upscaler", "off")).strip().lower()
    for label, name in UPSCALER_CHOICES:
        if name == value:
            return True, label
    return False, remembered if remembered in dict(UPSCALER_CHOICES) else UPSCALER_DEFAULT


def upscaler_ini(enabled: bool, label: str) -> dict:
    return {"upscaler": dict(UPSCALER_CHOICES).get(label, "fsr3") if enabled else "off"}


# 0/1 game settings: (launcher_settings.json key before 0.6.8, bbport.ini key, the game's default
# without the key, the old launch variable)
INI_FLAG_SETTINGS = [
    ("feat_object_motion", "object_motion", False, "BB_OBJECT_MOTION"),
    ("feat_hud", "show_hud", False, "BB_HUD"),
    ("feat_mouse_keyboard", "mk_enabled", False, "BB_MOUSE_KEYBOARD"),
    ("feat_async_pipelines", "async_pipelines", True, "BB_ASYNC_SHADERS"),
    ("feat_gpl", "gpl", False, "BB_GPL"),
    # 0.7.9 (CL-75c935): NaN / Inf pixels written as black, against the bloom white-out flash.
    ("feat_nan_guard", "nan_guard", False, "BB_NAN_GUARD"),
    ("feat_nan_guard_mark", "nan_guard_mark", False, "BB_NAN_GUARD_MARK"),
    ("feat_compile_indicator", "compile_indicator", True, "BB_COMPILE_INDICATOR"),
    ("feat_save_commit_async", "save_commit_async", False, "BB_SAVE_COMMIT_ASYNC"),
    # 0.7.9 (CL-7fc9fe): the log output goes through a background thread, so a slow reader of the game's output
    # (this launcher, an antivirus) cannot freeze the game thread that printed a log line.
    ("feat_log_async", "log_async", True, "BB_LOG_ASYNC"),
    # 0.8.1 (loadux081): shorter loading screens, all on; the game reads them from bbport.ini, the env var =0 turns one off.
    ("feat_fast_loading", "fast_loading", True, "BB_FAST_LOADING"),
    ("feat_fast_fades", "fast_fades", True, "BB_FAST_FADES"),
    ("feat_load_workers", "load_workers", True, "BB_LOAD_WORKERS"),
    # 0.8.1 (NW-019b146): network addresses in the game's log are masked (1.2.3.4 -> 1.2.x.x); this keeps them.
    ("feat_log_raw_ips", "log_raw_ips", False, "BB_LOG_RAW_IPS"),
    # Live FPS clock (Mrsuss60's live FPS patching, a7cbfae6): replaces the frame rate hooks / FPS++ patches.
    ("feat_live_fps", "live_fps", True, "BB_LIVE_FPS"),
    # Keyboard movement ramp (Mrsuss60 94388d59): WASD ease in / out like an analog stick; live in game.
    ("feat_key_ramp", "key_ramp", True, "BB_KEY_RAMP"),
    # 0.7.8 (CL-7ae614): variable refresh rate (G-Sync / FreeSync) off by default, fresh gamepad read on.
    ("feat_vrr", "vrr", False, "BB_VRR"),
    ("feat_pad_fresh", "pad_fresh", True, "BB_PAD_FRESH"),
    ("feat_ll_pacing", "ll_pacing", True, "BB_LL_PACING"),
    # 0.7.8 (CL-916488): the in-game map (Hunter's Atlas by MikeTat1988), OFF by default; needs the map data
    # made from the game's own files (Prepare the map, scripts/map_prepare.py).
    ("feat_map", "map_enabled", False, "BB_MAP"),
    # 0.7.8 (CL-7d51fe): Elden Ring-style Auto HUD (bars and slots hidden while idle), OFF by default
    ("feat_auto_hud", "auto_hide_hud", False, "BB_AUTO_HUD"),
]
# Every BB_* variable the launcher no longer sets because its setting lives in bbport.ini.
GAME_SETTING_ENVS = ["BB_UPSCALER", "BB_VOLUMETRIC_RES"] + [env for *_, env in INI_FLAG_SETTINGS]


def party_max_invaders_text(ini: dict) -> str:
    """bbport.ini party_max_invaders as the My Party tab's combo value: "1" or "2" (1 when unset or anything else)."""
    return "2" if str(ini.get("party_max_invaders", "")).strip() == "2" else "1"


def ini_flag_value(ini: dict, key: str, default: bool) -> bool:
    value = str(ini.get(key, "")).strip()
    return default if value == "" else value != "0"


def party_insight_label(ini: dict) -> str:
    """bbport.ini party_guest_insight (parity / full / 0) as the My Party tab's combo label."""
    value = str(ini.get("party_guest_insight", "")).strip().lower()
    value = "0" if value == "off" else value
    return next((label for label, v in PARTY_INSIGHT_CHOICES if v == value), PARTY_INSIGHT_CHOICES[0][0])


def party_messages_label(ini: dict) -> str:
    """bbport.ini party_messages (all / errors / off, or 0 / 1 / 2) as the My Party tab's combo label."""
    value = str(ini.get("party_messages", "")).strip().lower()
    value = {"0": "all", "1": "errors", "2": "off", "error": "errors", "errors only": "errors"}.get(value, value)
    return next((label for label, v in PARTY_MESSAGES_CHOICES if v == value), PARTY_MESSAGES_CHOICES[0][0])


def party_rules_ini(switches: dict, insight_label: str, messages_label: str = "") -> dict:
    """bbport.ini values for the party gameplay switches ({key: bool}), the Insight combo and (when given)
    the Party messages combo."""
    values = {key: "1" if switches.get(key, default) else "0" for key, _, default in PARTY_INI_SWITCHES}
    values["party_guest_insight"] = dict(PARTY_INSIGHT_CHOICES).get(insight_label, PARTY_INSIGHT_CHOICES[0][1])
    if messages_label:
        values["party_messages"] = dict(PARTY_MESSAGES_CHOICES).get(messages_label, PARTY_MESSAGES_CHOICES[0][1])
    return values


def volumetric_label(ini: dict) -> str:
    """bbport.ini volumetric_res (0/1/2, or game/2x/full as the game also reads) as a launcher label."""
    value = str(ini.get("volumetric_res", "0")).strip().lower()
    value = {"full": "2", "2x": "1", "double": "1", "game": "0", "off": "0"}.get(value, value)
    return next((label for label, v in VOLUMETRIC_CHOICES if v == value), VOLUMETRIC_CHOICES[0][0])


def volumetric_ini(label: str) -> dict:
    return {"volumetric_res": dict(VOLUMETRIC_CHOICES).get(label, "0")}


# Community patches the game's Effects page switches (scripts/patches.py EFFECTS / MODEL_LOD,
# bbport_settings.h Effects): patch name -> (bbport.ini key, the value that applies the patch).
# A missing key is the game's default, which never applies one of these patches.
EFFECT_PATCHES = {
    "Disable Chromatic Aberration": ("effect_chromatic_aberration", "0"),
    "Disable DoF": ("effect_dof", "0"),
    "Disable Motion Blur (perf increase)": ("effect_motion_blur", "0"),
    "Disable SSAO": ("effect_ssao", "0"),
    "Disable AA": ("effect_game_aa", "0"),
    "Disable Dynamic Light Shadows (perf increase)": ("effect_dynamic_shadows", "0"),
    "Enable Screen Space Reflections (READ NOTE)": ("effect_ssr", "1"),
    "Skip Intro": ("skip_intro", "1"),
    "Restore Debug Camera": ("debug_camera", "1"),
    "Restore Debug Menu (READ NOTES)": ("debug_menu", "1"),
}
# "Model LOD 2 (Lowest)" is not offered (WITHHELD_PATCHES): the game then draws nothing for a model
# without a third level of detail, and some map floors have none (the Lecture Building's floor
# showed the background through it). An older settings file that has it gets the Lower patch.
# "Model LOD -2 (Highest)" is not offered either: many objects past their nearest level of detail
# (10-15 m) are then not drawn at all (Central Yharnam's corpses popped in and out); an older
# settings file that has it gets the game's own detail.
MODEL_LOD_PATCHES = {"Model LOD -2 (Highest)": "0", "Model LOD 1 (Lower)": "1", "Model LOD 2 (Lowest)": "1"}
WITHHELD_PATCHES = {"Model LOD 2 (Lowest)", "Model LOD -2 (Highest)"}


def effect_patches_from_ini(ini: dict) -> set:
    names = {name for name, (key, on) in EFFECT_PATCHES.items() if str(ini.get(key, "")).strip() == on}
    lod = str(ini.get("model_lod", "0")).strip()
    names |= {name for name, value in MODEL_LOD_PATCHES.items()
              if value == lod and name not in WITHHELD_PATCHES}
    return names


def effect_patches_ini(names) -> dict:
    """bbport.ini values for the effect patches in `names` (every effect key and model_lod)."""
    values = {key: (on if name in names else ("1" if on == "0" else "0"))
              for name, (key, on) in EFFECT_PATCHES.items()}
    values["model_lod"] = next((v for n, v in MODEL_LOD_PATCHES.items() if n in names and v != "0"), "0")
    return values


# bbport.ini settings_rev: one-time changes of saved game settings, shared with the game
# (bbport_settings.h kSettingsRev; whichever starts first does them, once).
#   1 (0.7.2): party_rot = 0 once (rot became off by default; 0.6.0 - 0.7.1 games wrote their default
#              party_rot=1 at every settings save, chosen or not). A later explicit 1 stays.
#   2 (0.8.2): party_settled_drop = 1 once when it was saved as 0 (it became on by default; every save
#              before wrote the explicit 0). A later explicit 0 stays.
INI_SETTINGS_REV = 2


def migrate_ini_rev(ini_path: Path):
    """bbport.ini's one-time changes (settings_rev). Returns the values written, None when none."""
    if not ini_path.exists():
        return None  # a new bbport.ini starts at the current revision (update_ini, the game)
    ini = read_ini(ini_path)
    try:
        rev = int(str(ini.get("settings_rev", "0")).strip() or 0)
    except ValueError:
        rev = 0
    if rev >= INI_SETTINGS_REV:
        return None
    values = {"settings_rev": str(INI_SETTINGS_REV)}
    if rev < 1:
        values["party_rot"] = "0"
    if rev < 2 and str(ini.get("party_settled_drop", "")).strip() == "0":
        values["party_settled_drop"] = "1"
    update_ini(ini_path, values)
    return values


INI_SYNC_REV = 2  # launcher_settings.json ini_sync_rev: the old launcher values moved to bbport.ini
# 2 (0.7.0): the party gameplay switches (PARTY_INI_SWITCHES) and party_guest_insight.


def migrate_settings_to_ini(s: dict, ini_path: Path):
    """Moves the game settings of a launcher_settings.json from before 0.6.8 into bbport.ini, once.

    A key is written when bbport.ini lacks it, or when the old launcher value overrode the ini at
    every launch (it was what the game ran with); otherwise the ini already held the game's value.
    From then on the ini wins. Returns the values written ({} = none), None when already done."""
    rev = int(s.get("ini_sync_rev", 0) or 0)
    if rev >= INI_SYNC_REV:
        return None
    ini = read_ini(ini_path)
    values = {}
    # Rev 2: the party switches were set (BB_PARTY_*=1/0) at every party launch: a value the old
    # launcher_settings.json holds wins; one it lacks was the game's default.
    for key, _, _ in PARTY_INI_SWITCHES:
        if key in s:
            values[key] = "1" if s.pop(key) else "0"
    insight = s.pop("party_guest_insight", None)
    if insight in dict(PARTY_INSIGHT_CHOICES).values():
        values["party_guest_insight"] = insight
    if rev >= 1:
        if values:
            update_ini(ini_path, values)
        s["ini_sync_rev"] = INI_SYNC_REV
        return values

    def put(key, value, forced):
        if forced or key not in ini:
            values[key] = value

    upscaler_on = bool(s.get("feat_upscaler", True))
    put("upscaler", "fsr3" if upscaler_on else "off", not upscaler_on)  # BB_UPSCALER=off when unchecked
    for old, key, default, env in INI_FLAG_SETTINGS:
        launcher_default = {"feat_object_motion": True}.get(old, default)
        value = bool(s.get(old, launcher_default))
        # BB_OBJECT_MOTION only when off, BB_HUD only when on; the others were always set.
        forced = (not value if env == "BB_OBJECT_MOTION" else value if env == "BB_HUD" else True)
        put(key, "1" if value else "0", forced)
    volumetric = s.get("volumetric_res", VOLUMETRIC_LEGACY_INGAME)
    if volumetric in dict(VOLUMETRIC_CHOICES):
        put("volumetric_res", dict(VOLUMETRIC_CHOICES)[volumetric], True)
    # BB_PATCHES applied a launcher patch whatever the ini said: such a patch is written as on.
    patches = set(s.get("enabled_patches", ["Skip Intro"]))
    for name, (key, on) in EFFECT_PATCHES.items():
        if name in patches:
            values[key] = on
    lod = next((v for n, v in MODEL_LOD_PATCHES.items() if n in patches and v != "0"), None)
    if lod:
        values["model_lod"] = lod
    if values:
        update_ini(ini_path, values)
    s["ini_sync_rev"] = INI_SYNC_REV
    return values


# Shader cache: <user>\cache\<title id>\ (run.bat: BB_USER_DIR or BB_DATA_DIR\user). Pipeline keys
# (.key) and shader sources (.src) do not depend on the GPU; .meta/.spv are built for the GPU in
# profile.bin and are rebuilt from the sources when a cache moves to another GPU.
CACHE_GPU_INDEPENDENT = {".key", ".src"}
CACHE_GPU_SPECIFIC = {".meta", ".spv"}
CACHE_PROFILE = "profile.bin"


def shader_cache_root() -> Path:
    user = os.environ.get("BB_USER_DIR")
    if user:
        return Path(user) / "cache"
    return Path(os.environ.get("BB_DATA_DIR", str(APP_DIR))) / "user" / "cache"


def _cache_name_ok(name: str) -> bool:
    """A plain file or folder name: nothing in an imported archive may leave the cache folder."""
    return bool(name) and name not in (".", "..") and not any(c in name for c in '/\\:')


def export_shader_cache(zip_path: Path, root: Path = None) -> int:
    """Writes every title's shader cache into one .zip; returns the number of files."""
    import zipfile
    root = root or shader_cache_root()
    titles = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for title in titles:
            for f in sorted(title.iterdir()):
                if f.is_file() and (f.suffix in CACHE_GPU_INDEPENDENT | CACHE_GPU_SPECIFIC
                                    or f.name == CACHE_PROFILE):
                    zf.write(f, f"{title.name}/{f.name}")
                    count += 1
    return count


CACHE_DRIVER = ".vkp"   # the driver's own pipeline binaries (VkPipelineCache), one GPU + driver
CACHE_IMPORT_DIR = "cache_import"  # user\cache_import\*.zip: merged at the next launch


def _cache_entries(zf) -> dict:
    """{title: [(entry, file name, gpu label or "")]} of a cache .zip. Two layouts: the launcher's
    export (`<title>/<file>`) and a shared bundle, which keeps the GPU-built part of each GPU in
    its own folder (`gpu/<label>/<title>/<file>`; README and other files at the top are ignored)."""
    entries = {}
    for n in zf.namelist():
        parts = n.split("/")
        if len(parts) == 2:
            title, fname, label = parts[0], parts[1], ""
        elif len(parts) == 4 and parts[0] == "gpu" and _cache_name_ok(parts[1]):
            label, title, fname = parts[1], parts[2], parts[3]
        else:
            continue
        if _cache_name_ok(title) and _cache_name_ok(fname):
            entries.setdefault(title, []).append((n, fname, label))
    return entries


def import_shader_cache(zip_path: Path, root: Path = None) -> dict:
    """Merges a cache .zip into the local cache without overwriting anything. Keys and sources
    are always taken; GPU-built .meta/.spv (and the driver's .vkp) only from the part made for
    the same GPU profile (otherwise the game rebuilds them from the sources before the intro).
    With no local cache yet the first GPU part is taken: the game checks its profile itself and
    rebuilds what does not fit, and loads a .vkp only when its header names this GPU and driver."""
    import zipfile
    root = root or shader_cache_root()
    stats = {"added": 0, "existing": 0, "gpu_skipped": 0, "titles": [], "gpu_used": []}
    with zipfile.ZipFile(zip_path) as zf:
        for title, files in sorted(_cache_entries(zf).items()):
            dest = root / title
            local_profile = dest / CACHE_PROFILE
            local = local_profile.read_bytes() if local_profile.is_file() else None
            labels = sorted({label for _, _, label in files})
            profiles = {label: next((zf.read(n) for n, f, lb in files if f == CACHE_PROFILE and lb == label), None)
                        for label in labels}
            if local is not None:
                usable = [lb for lb in labels if profiles[lb] is not None and profiles[lb] == local]
            else:  # empty cache: the game checks the profile itself
                usable = [lb for lb in labels if profiles[lb] is not None]
            use = usable[0] if usable else None
            if use:
                stats["gpu_used"].append(use)
            dest.mkdir(parents=True, exist_ok=True)
            stats["titles"].append(title)
            for n, fname, label in files:
                suffix = Path(fname).suffix
                if fname == CACHE_PROFILE:
                    if local is None and label == use:
                        local_profile.write_bytes(zf.read(n))
                    continue
                if suffix not in CACHE_GPU_INDEPENDENT | CACHE_GPU_SPECIFIC | {CACHE_DRIVER}:
                    continue
                if suffix in CACHE_GPU_SPECIFIC | {CACHE_DRIVER} and label != use:
                    stats["gpu_skipped"] += 1
                    continue
                target = dest / fname
                if target.exists():
                    stats["existing"] += 1
                    continue
                target.write_bytes(zf.read(n))
                stats["added"] += 1
    return stats


VENDOR_NAMES = {0x10de: "NVIDIA", 0x1002: "AMD", 0x8086: "Intel"}


def driver_version_text(vendor: int, version: int) -> str:
    """The driver version as the vendor writes it (VkPhysicalDeviceProperties.driverVersion)."""
    if vendor == 0x10de:  # NVIDIA: 10.8.8.6 bits
        return f"{version >> 22}.{(version >> 14) & 0xff:02d}"
    if vendor == 0x8086 and os.name == "nt":  # Intel on Windows: 18.14
        return f"{version >> 14}.{version & 0x3fff}"
    return f"{version >> 22}.{(version >> 12) & 0x3ff}.{version & 0xfff}"  # Vulkan's own packing


def gpu_label_from_vkp(name: str) -> str:
    """'vk_pipe_cache_10de_2684_04d4a800.vkp' -> 'NVIDIA_10de-2684_driver_617.42' ('' if not one)."""
    m = re.fullmatch(r"vk_pipe_cache_([0-9a-f]{4})_([0-9a-f]{4})_([0-9a-f]{8})\.vkp", name)
    if not m:
        return ""
    vendor, device, version = (int(g, 16) for g in m.groups())
    return (f"{VENDOR_NAMES.get(vendor, f'vendor{vendor:04x}')}_{vendor:04x}-{device:04x}"
            f"_driver_{driver_version_text(vendor, version)}")


def export_shader_cache_bundle(zip_path: Path, root: Path = None, readme: str = "", label: str = "") -> dict:
    """A cache to share with other PCs: the GPU-independent part (.key, .src) at `<title>/`, this
    GPU's part (.meta, .spv, profile.bin and the driver's .vkp) at `gpu/<label>/<title>/`, and a
    README.txt. import_shader_cache (and the user/cache_import drop folder) reads it. `label`
    defaults to the vendor / device / driver of the .vkp. Returns {"portable", "gpu", "label"}."""
    import zipfile
    root = root or shader_cache_root()
    titles = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    if not label:
        for title in titles:
            label = next((gpu_label_from_vkp(f.name) for f in sorted(title.glob("*" + CACHE_DRIVER))
                          if gpu_label_from_vkp(f.name)), "")
            if label:
                break
    label = label or "this_gpu"
    out = {"portable": 0, "gpu": 0, "label": label}
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        if readme:
            zf.writestr("README.txt", readme)
        for title in titles:
            for f in sorted(title.iterdir()):
                if not f.is_file():
                    continue
                if f.suffix in CACHE_GPU_INDEPENDENT:
                    zf.write(f, f"{title.name}/{f.name}")
                    out["portable"] += 1
                elif f.suffix in CACHE_GPU_SPECIFIC | {CACHE_DRIVER} or f.name == CACHE_PROFILE:
                    zf.write(f, f"gpu/{label}/{title.name}/{f.name}")
                    out["gpu"] += 1
    return out


def cache_import_dir(root: Path = None) -> Path:
    """The drop folder for shared caches: user/cache_import (next to user/cache)."""
    return (root or shader_cache_root()).parent / CACHE_IMPORT_DIR


def import_dropped_caches(root: Path = None, drop: Path = None) -> list:
    """Merges every .zip in the drop folder (cache_import_dir) into the cache and renames it to
    .zip.imported (.zip.bad when it is not a readable cache archive), so each is merged once.
    Returns [(file name, stats or None)]."""
    import zipfile
    root = root or shader_cache_root()
    drop = drop or cache_import_dir(root)
    done = []
    if not drop.is_dir():
        return done
    for z in sorted(drop.glob("*.zip")):
        try:
            stats = import_shader_cache(z, root)
            suffix = ".imported"
        except (OSError, zipfile.BadZipFile):
            stats, suffix = None, ".bad"
        target = z.with_name(z.name + suffix)
        n = 1
        while target.exists():
            target = z.with_name(f"{z.name}{suffix}.{n}")
            n += 1
        try:
            z.rename(target)
        except OSError:
            pass
        done.append((z.name, stats))
    return done


# World warper (gpu/shim/party/world_warper.h): a solo run that warps through every lamp and area
# and plays a little in each, filling the shader cache; at the end the launcher exports the cache.
# It runs on a COPY of the save folder (user\world_warper\savedata), never on the player's saves;
# the shader cache it fills is the player's own (BB_GPU_USER_DIR = the real user folder).
WARPER_DIR = "world_warper"
WARPER_STATE = "world_warper_state.txt"
WARPER_MAX_RESTARTS = 6  # crashes in a row the launcher resumes from (the warper skips a row after 2)


def user_root() -> Path:
    """The user folder run.bat uses (saves, shader cache): BB_USER_DIR, else BB_DATA_DIR\\user."""
    return shader_cache_root().parent


def warper_paths(user: Path = None) -> dict:
    user = user or user_root()
    base = user / WARPER_DIR
    return {"user": user, "base": base, "saves": base / "savedata", "state": base / WARPER_STATE}


def read_warper_progress(state: Path) -> dict:
    """The progress file as the warper writes it: areas done / skipped, areas the game stopped in
    (started without a done) and whether the run finished."""
    out = {"done": 0, "skipped": 0, "started": 0, "finished": False, "new_pipelines": 0}
    try:
        text = state.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    done, skipped, started = set(), set(), set()
    for line in text.splitlines():
        parts = line.split()
        if parts == ["finished"]:
            out["finished"] = True
        elif len(parts) >= 2 and parts[1].isdigit():
            if parts[0] == "done":
                done.add(parts[1])
                if len(parts) >= 3 and parts[2].isdigit():
                    out["new_pipelines"] += int(parts[2])
            elif parts[0] == "skip":
                skipped.add(parts[1])
            elif parts[0] == "start":
                started.add(parts[1])
    out["done"], out["skipped"] = len(done), len(skipped)
    out["started"] = len(started - done - skipped)
    return out


def prepare_warper_saves(paths: dict, fresh: bool) -> int:
    """Copies the player's save folder (user\\savedata) to the warper's own folder; `fresh` starts
    over (the old copy and the progress removed). Returns the number of files copied (0: the
    existing copy is kept: a resume). Raises FileNotFoundError when there is no save to copy.
    Never writes to the player's own savedata."""
    src = paths["user"] / "savedata"
    if not src.is_dir() or not any(p.is_file() for p in src.rglob("*")):
        raise FileNotFoundError(f"no save in {src}")
    base = paths["base"]
    if fresh and base.exists():
        shutil.rmtree(base)
    if paths["saves"].is_dir() and any(p.is_file() for p in paths["saves"].rglob("*")):
        return 0
    base.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, paths["saves"], dirs_exist_ok=True)
    addcont = paths["user"] / "addcont"  # the add-on (The Old Hunters) entitlement, when there is one
    if addcont.is_dir() and not (base / "addcont").exists():
        shutil.copytree(addcont, base / "addcont")
    return sum(1 for p in paths["saves"].rglob("*") if p.is_file())


def warper_env(env: dict, paths: dict, mode: str = "tour") -> dict:
    """The game's environment for a warper run: solo (every party variable dropped), the saves from
    the copy (BB_USER_DIR), the shader cache in the player's own user folder (BB_GPU_USER_DIR), the
    progress file, no time limit."""
    for key in [k for k in env if k.startswith("BB_PARTY")]:
        env.pop(key)
    env["BB_USER_DIR"] = str(paths["base"])
    env["BB_GPU_USER_DIR"] = str(paths["user"])
    env["BB_WORLD_WARPER"] = mode
    env["BB_WORLD_WARPER_STATE"] = str(paths["state"])
    env["BB_TIMEOUT"] = "0"
    env["BB_LAMP_TRAVEL"] = "1"
    return env


LOG_HISTORY = 20  # playtest 1: a guest's restarts pushed the session's logs out


def rotate_launcher_log(keep: int = LOG_HISTORY):
    """Moves the previous session's launcher.log to logs\\launcher_<time>.log (keeping the last
    `keep`), so the log of a session that crashed is still there after the next start."""
    if not LOG_FILE.is_file() or LOG_FILE.stat().st_size == 0:
        return
    logs = APP_DIR / "logs"
    try:
        logs.mkdir(exist_ok=True)
        stamp = datetime.fromtimestamp(LOG_FILE.stat().st_mtime).strftime("%Y%m%d_%H%M%S")
        target = logs / f"launcher_{stamp}.log"
        if not target.exists():
            LOG_FILE.replace(target)
        old = sorted(logs.glob("launcher_*.log"))
        for f in old[:-keep]:
            f.unlink()
    except OSError:
        pass


def new_crash_logs(since) -> bool:
    """A crash log (out\\crash_*.log, or a GPU device-lost report) was written after `since` (a timestamp; None = never)."""
    if since is None:
        return False
    try:
        out = APP_DIR / "out"
        # A GPU device lost writes its own report (vk_breadcrumbs.cpp) before the crash.
        return any(p.stat().st_mtime >= since - 1
                   for pattern in ("crash_*.log", "device_lost_*.log") for p in out.glob(pattern))
    except OSError:
        return False


def descendant_pids(root_pid: int) -> list:
    """Every process started (directly or not) by root_pid, root included (Windows; [root] elsewhere)."""
    if os.name != "nt":
        return [root_pid]
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return [root_pid]
    parent = {}
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parent[e.th32ProcessID] = e.th32ParentProcessID
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    out, todo = [root_pid], [root_pid]
    while todo:
        p = todo.pop()
        for child, par in parent.items():
            if par == p and child not in out and child != p:
                out.append(child)
                todo.append(child)
    return out


def close_windows_of(pids: list) -> int:
    """Posts WM_CLOSE to the visible top-level windows of these processes; how many got it."""
    if os.name != "nt" or not pids:
        return 0
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    want = set(pids)
    hits = []
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in want and u32.IsWindowVisible(hwnd):
            hits.append(hwnd)
        return True

    u32.EnumWindows(proc_t(cb), 0)
    for hwnd in hits:
        u32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: the game shuts down normally (party BYE, UPnP unmap)
    return len(hits)


def stop_tree(proc: subprocess.Popen, timeout: float = 8.0, log=None) -> str:
    """Stops run.bat and the game: WM_CLOSE to the game's window(s) first, so it exits normally
    (party BYE, UPnP mappings removed, the GPU released), then kill_tree after `timeout` seconds
    or when there is no window. Returns "closed", "killed" or "exited"."""
    say = log or (lambda m: None)
    if proc.poll() is not None:
        return "exited"
    sent = close_windows_of(descendant_pids(proc.pid))
    if sent:
        say(f"Stopping: asked the game to close ({sent} window(s)); waiting up to {timeout:.0f} s...")
        try:
            proc.wait(timeout=timeout)
            say("Stopping: the game closed normally.")
            return "closed"
        except subprocess.TimeoutExpired:
            say(f"Stopping: the game did not close in {timeout:.0f} s; force-killing the process tree.")
    else:
        say("Stopping: no game window found; force-killing the process tree.")
    kill_tree(proc)
    return "killed"
def running_instances():
    """bbport.exe processes of this install that are alive (empty when the guard is unavailable)."""
    if bb_guard is None:
        return []
    try:
        return bb_guard.find_instances(APP_DIR / "out")
    except Exception:
        return []


def kill_tree(proc: subprocess.Popen):
    """Kill run.bat and everything it started (bbport.exe included)."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
        # The tree walk misses a bbport.exe orphaned by an in-game restart or a hung crash handler.
        for instance in running_instances():
            bb_guard.terminate(instance.pid)
    else:
        proc.kill()


def gpu_capabilities_lines(option: str) -> list:
    """Output lines of out/bb-gpu-capabilities.exe --displays / --gamepads ([] if unavailable)."""
    if not GPU_CAPS.is_file():
        return []
    try:
        run = subprocess.run([str(GPU_CAPS), option], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=5,
                             creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    return run.stdout.splitlines()


def connected_displays() -> list:
    """(BB_DISPLAY value, label) of the monitors: the name, or the number when names repeat."""
    rows = [line.split("\t") for line in gpu_capabilities_lines("--displays") if line.count("\t") == 2]
    names = [name for name, _, _ in rows]
    return [(name if names.count(name) == 1 else str(number),
             f"{number}: {name} ({size})" + (", primary" if primary == "1" else ""))
            for number, (name, size, primary) in enumerate(rows, 1)]


def connected_gamepads() -> list:
    """(BB_GAMEPAD value = GUID, label = name) of the connected gamepads."""
    return [tuple(line.split("\t", 1)) for line in gpu_capabilities_lines("--gamepads") if "\t" in line]


class Tooltip:
    """Hover help for a Tk/ttk widget: a small dark popup next to the pointer after a short delay."""

    DELAY_MS = 400
    WRAP_PX = 380

    def __init__(self, widget, text: str):
        self.widget = widget
        self.text = text
        self.tip = None
        self.after_id = None
        widget.bind("<Enter>", self.schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def schedule(self, _event=None):
        self.cancel()
        self.after_id = self.widget.after(self.DELAY_MS, self.show)

    def cancel(self):
        if self.after_id is not None:
            try:
                self.widget.after_cancel(self.after_id)
            except tk.TclError:
                pass
            self.after_id = None

    def show(self):
        self.after_id = None
        if self.tip is not None or not self.text:
            return
        try:
            px, py = self.widget.winfo_pointerx(), self.widget.winfo_pointery()
            tip = tk.Toplevel(self.widget)
        except tk.TclError:
            return
        tip.wm_overrideredirect(True)
        try:
            tip.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        border = tk.Frame(tip, bg="#5a4a2a", padx=1, pady=1)
        border.pack()
        tk.Label(border, text=self.text, justify="left", wraplength=self.WRAP_PX,
                 bg="#2b2b2e", fg="#e0e0e0", font=("Segoe UI", 9), padx=9, pady=6).pack()
        tip.update_idletasks()
        w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
        sw, sh = tip.winfo_screenwidth(), tip.winfo_screenheight()
        x, y = px + 14, py + 20
        if x + w > sw - 4:
            x = max(4, sw - w - 4)
        if y + h > sh - 4:
            y = max(4, py - h - 12)
        tip.wm_geometry(f"+{x}+{y}")
        self.tip = tip

    def hide(self, _event=None):
        self.cancel()
        if self.tip is not None:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None
def acquire_single_instance():
    """True for the first launcher of this install; a second window could start a second game."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        name = "Local\\BloodborneLauncher_" + hashlib.md5(str(APP_DIR).lower().encode()).hexdigest()[:12]
        handle = kernel32.CreateMutexW(None, False, name)
        if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return False
        _instance_mutex.append(handle)  # held until the process exits
    except Exception:
        pass
    return True


def launcher_window_identity(root):
    """Own taskbar identity (not grouped under python.exe) and the window icon on Windows.
    By intent from Mrsuss60/bloodborne_pc_windows_port 1cc0678c (SetCurrentProcessExplicitAppUserModelID
    and the window icon), done with ctypes and Tk. The icon is icon.ico beside launcher.py (or in
    launcher/); without such a file the window keeps Tk's icon. Never a reason for the launcher not to start."""
    if os.name != "nt":
        return
    if root is None:  # before the first window exists: the AppUserModelID
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("bbport.Launcher")
        except Exception:
            pass
        return
    try:
        here = Path(__file__).resolve().parent
        for cand in (here / "icon.ico", here / "launcher" / "icon.ico", APP_DIR / "icon.ico"):
            if cand.is_file():
                root.iconbitmap(default=str(cand))
                break
    except Exception:
        pass


class BloodborneLauncher(tk.Tk):
    def __init__(self):
        launcher_window_identity(None)  # the AppUserModelID is set before the first window exists
        super().__init__()
        launcher_window_identity(self)
        self.title(f"Bloodborne PC Launcher {PORT_VERSION}")
        self.geometry("780x760")  # the Party tab is the tallest settings tab
        self.minsize(720, 680)

        self.proc = None
        self.log_fh = None
        self.hidden_count = 0
        self.log_queue = queue.Queue()
        self.report_queue = queue.Queue()  # (bundle, url) from the bundle thread: the question is asked on the UI thread
        self.settings = self.load_settings()
        try:  # the game settings of an older launcher_settings.json move to bbport.ini once
            migrate_ini_rev(bbport_ini_path())  # bbport.ini's one-time changes (rot off, 0.7.2)
            moved = migrate_settings_to_ini(self.settings, bbport_ini_path())
            if moved is not None:
                write_whole(SETTINGS_FILE, json.dumps(self.settings, indent=2))
        except OSError:
            pass
        self.all_xml_patches = load_xml_patches()
        # Effect patches (Skip Intro, Disable Motion Blur, model LOD ...) are game settings: bbport.ini.
        self.enabled_patches = ({n for n in self.settings.get("enabled_patches", ["Skip Intro"])
                                 if n not in EFFECT_PATCHES and n not in MODEL_LOD_PATCHES}
                                | effect_patches_from_ini(read_ini(bbport_ini_path())))

        self.feat_skip_intro = tk.BooleanVar(value="Skip Intro" in self.enabled_patches)
        self.feat_perf_patch = tk.BooleanVar(value="Performance Patch (perf increase)" in self.enabled_patches)
        self.feat_no_blur = tk.BooleanVar(value="Disable Motion Blur (perf increase)" in self.enabled_patches)

        self.build_style()
        self.build_ui()
        # Tall enough for the tallest settings tab when the screen allows (the tabs outgrew a fixed
        # 760); on a smaller screen the tabs are clipped, never the Launch row (build_ui).
        self.update_idletasks()
        req_h = max(t.winfo_reqheight() for t in self._tab_contents)  # the content, not the scroll page
        need = self.winfo_reqheight() - self.notebook.winfo_reqheight() + req_h + 40
        self.geometry(f"780x{max(760, min(need, self.winfo_screenheight() - 80))}")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._ini_stamp = self.ini_stamp()
        self.bind("<FocusIn>", lambda e: self.refresh_game_settings() if e.widget is self else None, add="+")
        self.after(50, self.poll_queue)
        self.log("Ready. Select your eboot.bin and press Launch Bloodborne.")
        self.after(1200, self.check_last_party_session)
        self.start_update_check()

    # ------------------------------------------------------------------ UI
    def build_style(self):
        self.configure(bg="#1a1a1a")
        style = ttk.Style(self)
        style.theme_use("clam")

        bg_dark, bg_card, fg_text = "#1a1a1a", "#252526", "#e0e0e0"
        bg_input = "#1e1e1e"
        accent, accent_hover = "#990000", "#b30000"

        style.configure(".", background=bg_dark, foreground=fg_text, font=("Segoe UI", 10))
        style.configure("TLabel", background=bg_dark, foreground=fg_text)
        style.configure("Card.TFrame", background=bg_card, relief="flat")
        style.configure("Card.TLabel", background=bg_card, foreground=fg_text)
        style.configure("Card.TCheckbutton", background=bg_card, foreground=fg_text)
        style.configure("Header.TLabel", font=("Segoe UI", 16, "bold"), foreground="#c5a059", background=bg_dark)
        style.configure("SubHeader.TLabel", font=("Segoe UI", 9), foreground="#888888", background=bg_dark)
        style.configure("Section.TLabel", font=("Segoe UI", 8, "bold"), foreground="#c5a059", background=bg_card)
        style.configure("Hint.TLabel", font=("Segoe UI", 8), foreground="#888888", background=bg_card)
        # The parties list (party discovery)
        style.configure("Treeview", background=bg_input, fieldbackground=bg_input, foreground=fg_text,
                        rowheight=22, borderwidth=0)
        style.configure("Treeview.Heading", background="#2a2a2c", foreground="#c5a059", font=("Segoe UI", 8, "bold"))
        style.map("Treeview", background=[("selected", accent)], foreground=[("selected", "#ffffff")])
        style.map("Card.TCheckbutton", background=[("active", "#2d2d30")],
                  foreground=[("disabled", "#666666")])

        # Settings notebook: dark tabs, the selected one joins the card below it
        style.configure("TNotebook", background=bg_dark, borderwidth=0, tabmargins=(0, 0, 0, 0),
                        bordercolor="#3e3e42", lightcolor=bg_card, darkcolor=bg_card)
        style.configure("TNotebook.Tab", background="#2a2a2c", foreground="#9a9a9a", padding=(8, 5),
                        font=("Segoe UI", 9), bordercolor="#3e3e42", lightcolor="#2a2a2c",
                        darkcolor="#2a2a2c", focuscolor=bg_card)
        style.map("TNotebook.Tab",
                  background=[("selected", bg_card), ("active", "#333336")],
                  foreground=[("selected", "#c5a059"), ("active", fg_text)],
                  lightcolor=[("selected", accent)],
                  focuscolor=[("selected", bg_card)],
                  expand=[("selected", (1, 1, 1, 0))])

        # Path Entry styling
        style.configure("TEntry",
                        fieldbackground=bg_input,
                        foreground="#ffffff",
                        insertcolor="#ffffff",
                        bordercolor="#3e3e42",
                        lightcolor="#3e3e42",
                        darkcolor="#3e3e42")
        style.map("TEntry",
                  fieldbackground=[("disabled", "#2a2a2c"), ("readonly", "#202022")],
                  foreground=[("disabled", "#666666")])
        style.map("Card.TLabel", foreground=[("disabled", "#666666")])

        # Combobox styling
        style.configure("TCombobox",
                        fieldbackground=bg_input,
                        background="#333333",
                        foreground="#ffffff",
                        arrowcolor="#ffffff",
                        bordercolor="#3e3e42",
                        lightcolor="#3e3e42",
                        darkcolor="#3e3e42")
        style.map("TCombobox",
                  fieldbackground=[("readonly", bg_input)],
                  foreground=[("readonly", "#ffffff")],
                  selectbackground=[("readonly", bg_input)],
                  selectforeground=[("readonly", "#ffffff")])

        # Style the dropdown popdown listbox via Tk option database
        self.option_add("*TCombobox*Listbox.background", bg_input)
        self.option_add("*TCombobox*Listbox.foreground", "#ffffff")
        self.option_add("*TCombobox*Listbox.selectBackground", accent)
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

        style.configure("Action.TButton", font=("Segoe UI", 11, "bold"),
                        background=accent, foreground="white", borderwidth=0)
        style.map("Action.TButton",
                  background=[("disabled", "#4a2a2a"), ("active", accent_hover)],
                  foreground=[("disabled", "#888888")])

        style.configure("Secondary.TButton", font=("Segoe UI", 9),
                        background="#3a3a3c", foreground="white", borderwidth=0)
        style.map("Secondary.TButton",
                  background=[("disabled", "#2a2a2c"), ("active", "#4a4a4c")],
                  foreground=[("disabled", "#777777")])

    def build_ui(self):
        main = ttk.Frame(self, padding=(16, 12, 16, 12))
        main.pack(fill="both", expand=True)

        ttk.Label(main, text="BLOODBORNE PC", style="Header.TLabel").pack(anchor="w")
        ttk.Label(main, text="Native Windows Port (bbport) Launcher",
                  style="SubHeader.TLabel").pack(anchor="w", pady=(0, 8))
        # Update notice (scripts/update_check.py): packed here once a newer release is known.
        self.update_label = tk.Label(main, text="", fg="#c5a059", bg="#1a1a1a", cursor="hand2",
                                     font=("Segoe UI", 10, "underline"), anchor="w")
        self._update_anchor = main.winfo_children()[-2]

        # eboot.bin selection
        card = ttk.Frame(main, style="Card.TFrame", padding=12)
        card.pack(fill="x", pady=(0, 8))
        ttk.Label(card, text="Game Executable (eboot.bin or eboot.elf):", style="Card.TLabel",
                  font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 5))

        select_frame = ttk.Frame(card, style="Card.TFrame")
        select_frame.pack(fill="x")

        initial_path = self.settings.get("eboot", "")
        if not initial_path or not Path(initial_path).exists():
            initial_path = ""
            if find_eboot(DEFAULT_GAME) is not None:
                initial_path = str(find_eboot(DEFAULT_GAME))
            elif DEFAULT_GAME.exists():
                initial_path = str(DEFAULT_GAME)

        self.eboot_var = tk.StringVar(value=initial_path)
        eboot_entry = ttk.Entry(select_frame, textvariable=self.eboot_var, font=("Consolas", 10))
        eboot_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        browse_btn = ttk.Button(select_frame, text="Browse...", style="Secondary.TButton",
                                command=self.browse_eboot)
        browse_btn.pack(side="right")
        eboot_tip = ("The game's eboot.bin (or eboot.elf), or the folder that contains it: Bloodborne (any retail region) with "
                     "update 1.09 merged. The folder is passed to run.bat as BB_GAME_DIR.")
        Tooltip(eboot_entry, eboot_tip)
        Tooltip(browse_btn, "Pick the game's eboot.bin. " + eboot_tip.split(": ", 1)[1])

        # ---- setting variables
        fps = self.settings.get("fps", "uncap")
        res = self.settings.get("res", RES_CHOICES[0])
        timeout_val = str(self.settings.get("timeout", "0"))
        if timeout_val not in [c.split()[0] for c in TIMEOUT_CHOICES]:
            matching_choice = "0 (no limit)"
        else:
            matching_choice = next((c for c in TIMEOUT_CHOICES if c.startswith(timeout_val + " ") or c == timeout_val), TIMEOUT_CHOICES[0])

        aniso = self.settings.get("aniso", "16x")
        if aniso not in [c[0] for c in ANISO_CHOICES]:
            aniso = "16x"

        self.fps_var = tk.StringVar(value=fps if fps in FPS_CHOICES else "uncap")
        self.res_var = tk.StringVar(value=res if res in RES_CHOICES else RES_CHOICES[0])
        self.timeout_var = tk.StringVar(value=matching_choice)
        self.aniso_var = tk.StringVar(value=aniso)
        self.volumetric_var = tk.StringVar(value=volumetric_label(read_ini(bbport_ini_path())))
        self.aniso_desc_var = tk.StringVar()

        # Monitor (BB_DISPLAY) and controller (BB_GAMEPAD), listed by bb-gpu-capabilities.exe
        saved_display = str(self.settings.get("display", "") or "")
        self.display_choices = [(DEFAULT_DISPLAY, "")] + [(label, value) for value, label in connected_displays()]
        if saved_display and saved_display not in [v for _, v in self.display_choices]:
            self.display_choices.append((f"{saved_display} (saved)", saved_display))
        self.display_var = tk.StringVar(value=next(
            (label for label, value in self.display_choices if value == saved_display), DEFAULT_DISPLAY))

        saved_gamepad = str(self.settings.get("gamepad", "") or "")
        self.gamepad_choices = [(DEFAULT_GAMEPAD, "")] + [(name, guid) for guid, name in connected_gamepads()]
        if saved_gamepad and saved_gamepad not in [v for _, v in self.gamepad_choices]:
            name = self.settings.get("gamepad_name") or saved_gamepad
            self.gamepad_choices.append((f"{name} (not connected)", saved_gamepad))
        self.gamepad_var = tk.StringVar(value=next(
            (label for label, value in self.gamepad_choices if value == saved_gamepad), DEFAULT_GAMEPAD))

        preupload = str(self.settings.get("preupload", ""))
        self.preupload_var = tk.StringVar(value=next(
            (label for label, value in PREUPLOAD_CHOICES if value == preupload), PREUPLOAD_CHOICES[0][0]))

        frames_ahead = str(self.settings.get("frames_ahead", "2"))
        self.frames_ahead_var = tk.StringVar(value=next(
            (label for label, value in FRAMES_AHEAD_CHOICES if value == frames_ahead), FRAMES_AHEAD_CHOICES[0][0]))

        # Game settings from bbport.ini (refresh_game_settings re-reads them)
        _ini = read_ini(bbport_ini_path())
        _up_on, _up_label = upscaler_state(_ini, str(self.settings.get("upscaler_choice", "")))
        self.feat_upscaler = tk.BooleanVar(value=_up_on)
        self.upscaler_var = tk.StringVar(value=_up_label)
        self.ini_flag_vars = {key: tk.BooleanVar(value=ini_flag_value(_ini, key, default))
                              for _, key, default, _ in INI_FLAG_SETTINGS}
        self.feat_object_motion = self.ini_flag_vars["object_motion"]
        self.feat_overlay = tk.BooleanVar(value=self.settings.get("feat_overlay", True))
        self.feat_fps_patch = tk.BooleanVar(value=self.settings.get("feat_fps_patch", True))
        self.feat_frame_hooks = tk.BooleanVar(value=self.settings.get("feat_frame_hooks", True))
        self.feat_mods = tk.BooleanVar(value=self.settings.get("mods", True))
        self.feat_dream_mirror = tk.BooleanVar(value=self.settings.get("dream_mirror", True))
        self.feat_lamp_travel = tk.BooleanVar(value=self.settings.get("lamp_travel", True))
        self.feat_res_scaling = tk.BooleanVar(value=self.settings.get("feat_res_scaling", True))
        # Off by default since 0.6.1 (playtest 1: a guest on the old default "on" got 20 MB logs and
        # false hang dumps); settings saved before that ("tracing_rev" missing) are switched off once.
        self.feat_tracing = tk.BooleanVar(value=self.settings.get("tracing_rev", 0) >= 1
                                          and self.settings.get("feat_tracing", False))
        self.feat_watchdog = tk.BooleanVar(value=self.settings.get("feat_watchdog", True))
        self.feat_draw_prep = tk.BooleanVar(value=self.settings.get("feat_draw_prep", True))
        self.feat_fullscreen = tk.BooleanVar(  # "fullscreen": key of the upstream launcher toggle (PR #39)
            value=self.settings.get("feat_fullscreen", self.settings.get("fullscreen", False)))
        # Borderless by default since 0.7.4; a saved Fullscreen moves to Borderless once (WINDOW_REV).
        self.window_mode_var = tk.StringVar(value=window_mode_setting(self.settings).capitalize())
        self.feat_overlay_pad = tk.BooleanVar(value=self.settings.get("feat_overlay_pad", False))
        self.feat_game_menu = tk.BooleanVar(value=self.settings.get("feat_game_menu", True))
        self.feat_skip_network_choice = tk.BooleanVar(value=self.settings.get("feat_skip_network_choice", True))
        self.feat_save_log = tk.BooleanVar(value=self.settings.get("feat_save_log", False))
        self.feat_audio_log = tk.BooleanVar(value=self.settings.get("feat_audio_log", False))
        self.feat_load_log = tk.BooleanVar(value=self.settings.get("feat_load_log", False))
        self.feat_job_barrier_steal = tk.BooleanVar(value=self.settings.get("feat_job_barrier_steal", False))
        self.feat_workpool_node_cache = tk.BooleanVar(value=self.settings.get("feat_workpool_node_cache", False))
        self.feat_boss_log = tk.BooleanVar(value=self.settings.get("feat_boss_log", False))
        self.feat_boss_hp_log = tk.BooleanVar(value=self.settings.get("feat_boss_hp_log", False))
        self.feat_event_sync_log = tk.BooleanVar(value=self.settings.get("feat_event_sync_log", False))
        self.feat_input_log = tk.BooleanVar(value=self.settings.get("feat_input_log", False))
        self.feat_net_rxgap_log = tk.BooleanVar(value=self.settings.get("feat_net_rxgap_log", False))
        self.feat_arrival_log = tk.BooleanVar(value=self.settings.get("feat_arrival_log", False))
        self.feat_party_perf = tk.BooleanVar(value=self.settings.get("feat_party_perf", False))
        self.feat_gpu_crash_detail = tk.BooleanVar(value=self.settings.get("feat_gpu_crash_detail", False))
        self.feat_heap_watch_log = tk.BooleanVar(value=self.settings.get("feat_heap_watch_log", False))
        self.feat_spectate_log = tk.BooleanVar(value=self.settings.get("feat_spectate_log", False))
        self.feat_hostdead_log = tk.BooleanVar(value=self.settings.get("feat_hostdead_log", False))
        self.feat_log_stall = tk.BooleanVar(value=self.settings.get("feat_log_stall", False))
        self.feat_boot_watchdog = tk.BooleanVar(value=self.settings.get("feat_boot_watchdog", False))
        _lvl = str(self.settings.get("party_log_level", "") or "")
        self.party_log_level_var = tk.StringVar(
            value=next((label for label, v in PARTY_LOG_LEVELS if v == _lvl), PARTY_LOG_LEVELS[0][0]))
        _areas = self.settings.get("party_log_areas")
        self.party_log_area_vars = {key: tk.BooleanVar(value=not isinstance(_areas, list) or key in _areas)
                                    for key, _ in PARTY_LOG_AREAS}
        self.auto_support_bundle = tk.BooleanVar(value=self.settings.get("auto_support_bundle", True))
        self.check_updates = tk.BooleanVar(value=self.settings.get("check_updates", True))
        self.feat_mute_unfocused = tk.BooleanVar(value=self.settings.get("feat_mute_unfocused", True))
        self.feat_async_shaders = self.ini_flag_vars["async_pipelines"]
        self.feat_gpl = self.ini_flag_vars["gpl"]
        self.feat_nan_guard = self.ini_flag_vars["nan_guard"]
        self.feat_nan_guard_mark = self.ini_flag_vars["nan_guard_mark"]
        self.feat_compile_indicator = self.ini_flag_vars["compile_indicator"]
        self.feat_save_commit_async = self.ini_flag_vars["save_commit_async"]
        self.feat_log_async = self.ini_flag_vars["log_async"]
        self.feat_fast_loading = self.ini_flag_vars["fast_loading"]
        self.feat_fast_fades = self.ini_flag_vars["fast_fades"]
        self.feat_load_workers = self.ini_flag_vars["load_workers"]
        self.feat_log_raw_ips = self.ini_flag_vars["log_raw_ips"]
        self.feat_live_fps = self.ini_flag_vars["live_fps"]
        self.feat_shader_precompile = tk.BooleanVar(value=self.settings.get("feat_shader_precompile", True))
        self.feat_hud = self.ini_flag_vars["show_hud"]
        self.feat_mouse_keyboard = self.ini_flag_vars["mk_enabled"]
        self.feat_key_ramp = self.ini_flag_vars["key_ramp"]
        self.feat_vrr = self.ini_flag_vars["vrr"]
        self.feat_pad_fresh = self.ini_flag_vars["pad_fresh"]
        self.feat_ll_pacing = self.ini_flag_vars["ll_pacing"]
        self.feat_map = self.ini_flag_vars["map_enabled"]
        self.feat_auto_hud = self.ini_flag_vars["auto_hide_hud"]
        self.map_status_var = tk.StringVar(value="")
        self._map_busy = False
        self.feat_zstd_files = tk.BooleanVar(value=bool(self.settings.get("zstd_files", False)))
        self.zstd_status_var = tk.StringVar(value="")
        self._zstd_busy = False

        # Party co-op (BB_PARTY_*)
        party_mode = str(self.settings.get("party_mode", "") or "")
        self.party_mode_var = tk.StringVar(value=next(
            (label for label, value in PARTY_MODES if value == party_mode), PARTY_MODES[0][0]))
        self.party_name_var = tk.StringVar(value=str(self.settings.get("party_name") or party_default_name()))
        party_max = str(self.settings.get("party_max", "3"))
        self.party_large = tk.BooleanVar(value=bool(self.settings.get("party_large", False)))
        self.party_max_var = tk.StringVar(value=party_max if party_max in (
            PARTY_MAX_CHOICES_LARGE if self.party_large.get() else PARTY_MAX_CHOICES) else "3")
        self.party_auto = tk.BooleanVar(value=self.settings.get("party_auto", True))
        self.party_seamless = tk.BooleanVar(value=self.settings.get("party_seamless", True))
        self.party_direct_summon = tk.BooleanVar(value=self.settings.get("party_direct_summon", True))
        # Party HUD: a game setting (bbport.ini party_hud, also in the game's menus), not a launch
        # option: read from and written to bbport.ini directly.
        self.frame_generation_var = tk.StringVar(value=frame_generation_label(read_ini(bbport_ini_path())))
        self.reflex_var = tk.StringVar(value=reflex_label(read_ini(bbport_ini_path())))
        self.anti_lag_var = tk.StringVar(value=anti_lag_label(read_ini(bbport_ini_path())))
        self.prompt_style_var = tk.StringVar(value=prompt_style_label(read_ini(bbport_ini_path())))
        self.texture_quality_var = tk.StringVar(value=texture_quality_label(read_ini(bbport_ini_path())))
        # HDR output: game settings too (bbport.ini hdr / hdr_peak_nits / hdr_paper_white).
        _ini = read_ini(bbport_ini_path())
        self.hdr_var = tk.BooleanVar(value=str(_ini.get("hdr", "0")).strip() not in ("", "0"))
        self.hdr_peak_var = tk.StringVar(value=hdr_peak_label(_ini))
        self.hdr_paper_var = tk.StringVar(value=hdr_paper_white_label(_ini))
        self.party_hud = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_hud"))
        self.party_name_tags = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_name_tags"))
        # Companions without the phantom glow: a game setting (bbport.ini party_glow_off, default on).
        self.party_glow_off = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_glow_off"))
        # Shared NPC dialogue: a game setting (bbport.ini party_npc_talk, also in the game's menus).
        self.party_npc_talk = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_npc_talk"))
        # Pings (I2): game settings (bbport.ini party_pings on, party_through_walls off by default).
        self.party_pings = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_pings"))
        self.party_hud_ping = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_hud_ping"))
        self.party_through_walls = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_through_walls", False))
        # Party text chat (bbport.ini party_chat off by default, party_chat_receive on).
        self.party_chat = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_chat", False))
        self.party_chat_receive = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_chat_receive", True))
        self.party_name_colours = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_name_colours", False))
        self.party_look_sync = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_look_sync", False))
        # 0.8.1 seamless join (My party: Loading): a guest's parallel load on party travel, the settled screen drop.
        self.party_parallel_follow = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_parallel_follow", True))
        self.party_settled_drop = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_settled_drop", True))
        self.party_load_beside = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_load_beside", True))
        self.party_nw_direct = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_nw_direct", False))
        self.party_quick_rejoin = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_quick_rejoin", True))
        self.party_map_marks = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_map_marks", False))
        self.party_cheat_watch = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_cheat_watch", False))
        # The marker on the own lost-echoes bloodstain (bbport.ini party_stain_marker, off by default).
        self.party_stain_marker = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_stain_marker", False))
        # I1 friendly fire / PvP: a host rule (bbport.ini party_friendly_fire, off by default).
        self.party_friendly_fire = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_friendly_fire", False))
        # Shared lamps (statsaudit finding 5): a host rule (bbport.ini party_share_lamps, on by default).
        self.party_share_lamps = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_share_lamps", True))
        # 0.7.2: a joining guest's own lamps in the host's world, a host rule (party_guests_bring_lamps, off).
        self.party_guests_bring_lamps = tk.BooleanVar(
            value=ini_flag(bbport_ini_path(), "party_guests_bring_lamps", False))
        # 0.7.3: join/leave notices and guests using lamps (game settings, also in the game's menus)
        self.party_toasts = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_toasts"))
        self.party_hide_bad_names = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_hide_bad_names", True))
        self.party_conn_warnings = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_conn_warnings"))
        self.party_item_notices = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_item_notices"))
        self.party_give_items = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_give_items", False))
        self.party_give_gear = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_give_gear", False))
        self.party_splitscreen = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_splitscreen", False))
        self.party_stay = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_stay", False))
        self.party_guest_lamps = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_guest_lamps"))
        # The Party Rules / My Party checkboxes that are one bbport.ini key each (PARTY_INI_FLAGS)
        self.party_flag_vars = {key: getattr(self, key) for key, _ in PARTY_INI_FLAGS}
        self.party_separate_save = tk.BooleanVar(value=self.settings.get("party_separate_save", True))
        self.party_port_var = tk.StringVar(value=str(self.settings.get("party_port", PARTY_DEFAULT_PORT)))
        self.party_upnp = tk.BooleanVar(value=self.settings.get("party_upnp", True))
        self.party_rendezvous = tk.BooleanVar(value=bool(self.settings.get("party_rendezvous", False)))
        self.party_member_relay = tk.BooleanVar(value=bool(self.settings.get("party_member_relay", True)))
        self.vpn_adapters = []  # detect_vpn_adapters(), filled by a thread (refresh_vpn)
        self.party_vpn_var = tk.StringVar(value=vpn_choice_label(read_ini(bbport_ini_path()).get("party_vpn", "auto")))
        self.party_vpn_addr_var = tk.StringVar(value="")
        # 0.7.5 party discovery (bbport.ini party_discovery, also System > Party Settings > Party network): the Join list
        self.party_discovery = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_discovery"))
        self.discovery_book = DiscoveryBook(own_ips=discovery_own_ips())
        self.discovery_listener = None
        self.discovery_peers = []
        self.discovery_rows = {}
        self.discovery_warn_var = tk.StringVar(value="")
        # 0.7.7 Nightwatch VPN lobby (bbport.ini party_vpn_lobby, off by default)
        self.party_vpn_lobby = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_vpn_lobby", False))
        self.vpn_lobby_entries = []
        self.vpn_lobby_rows = {}
        self.vpn_lobby_info_var = tk.StringVar(value="")
        self.vpn_lobby_where_var = tk.StringVar(value="")
        self.discovery_where_var = tk.StringVar(value="")
        self._invade_launch = False
        self._vpn_lobby_busy = False
        self._vpn_join_addr = ""
        self._adopt_env = {}
        self._vpn_join_needs_password = True
        # 0.7.8 open party (bbport.ini party_open, off by default): a host without a password also takes plain-address joins
        self.party_open = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_open", False))
        # 0.7.8 (CL-4cc63c): the host lets others invade from the public lists (bbport.ini party_invaders, off by default)
        self.party_invaders = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_invaders", False))
        # 0.7.9: open joins skip the co-op level range (bbport.ini party_open_any_level, off by default)
        self.party_open_any_level = tk.BooleanVar(value=ini_flag(bbport_ini_path(), "party_open_any_level", False))
        # 0.7.9 (CL-7e748c): how many invaders at once, 1 or 2 (bbport.ini party_max_invaders, default 1)
        self.party_max_invaders_var = tk.StringVar(value=party_max_invaders_text(read_ini(bbport_ini_path())))
        self.party_vpn_info_var = tk.StringVar(value="Looking for a VPN adapter...")
        self.party_port_suffix_var = tk.StringVar(value="")
        self.party_ipv6 = tk.BooleanVar(value=bool(self.settings.get("party_ipv6", False)))
        self.party_public_var = tk.StringVar(value=str(self.settings.get("party_public_addr", "") or ""))
        self.party_stun_var = tk.StringVar(value=str(self.settings.get("party_stun", PARTY_DEFAULT_STUN) or ""))
        self.party_password_var = tk.StringVar(value=str(self.settings.get("party_password", "") or ""))
        self.party_code_var = tk.StringVar(value=str(self.settings.get("party_code", "") or ""))
        _internet, _lan = read_party_codes()
        self.party_host_code_var = tk.StringVar(value=_internet)
        self.party_lan_code_var = tk.StringVar(value=_lan)
        self.party_status_var = tk.StringVar()
        self.party_test_running = False
        # The Party Rules / My Party tabs (PARTY_SWITCHES, start mode, guest Insight, backups)
        self.party_switch_vars = {key: tk.BooleanVar(value=bool(self.settings.get(key, default)))
                                  for key, _, default in PARTY_SWITCHES}
        # The party gameplay switches and the guest Insight: game settings (bbport.ini), also on the
        # game's System pages; read again with the other game settings (refresh_game_settings).
        self.party_switch_vars.update({key: tk.BooleanVar(value=ini_flag_value(_ini, key, default))
                                       for key, _, default in PARTY_INI_SWITCHES})

        def combo_label(choices, key):
            value = str(self.settings.get(key, "") or "")
            return next((label for label, v in choices if v == value), choices[0][0])
        self.party_start_var = tk.StringVar(value=combo_label(PARTY_START_CHOICES, "party_start"))
        self.party_insight_var = tk.StringVar(value=party_insight_label(_ini))
        self.party_messages_var = tk.StringVar(value=party_messages_label(_ini))
        minutes = str(self.settings.get("party_backup_minutes", "10"))
        self.party_backup_minutes_var = tk.StringVar(
            value=minutes if minutes in PARTY_BACKUP_MINUTES_CHOICES else "10")
        keep = str(self.settings.get("party_backup_keep", "10"))
        self.party_backup_keep_var = tk.StringVar(value=keep if keep in PARTY_BACKUP_KEEP_CHOICES else "10")

        # ---- presets row
        preset_row = ttk.Frame(main)
        preset_row.pack(fill="x", pady=(0, 4))
        ttk.Label(preset_row, text="Settings", font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Label(preset_row, text="hover over any option for details",
                  style="SubHeader.TLabel").pack(side="left", padx=(8, 0))
        vanilla_btn = ttk.Button(preset_row, text="Vanilla mode", style="Secondary.TButton",
                                 command=self.set_vanilla_mode)
        vanilla_btn.pack(side="right", padx=(6, 0))
        everything_btn = ttk.Button(preset_row, text="Everything on", style="Secondary.TButton",
                                    command=self.set_everything_on)
        everything_btn.pack(side="right")
        Tooltip(vanilla_btn, "Preset: turns the port's optional features off (upscaler, object motion, overlay, "
                             "FPS patch, mods, resolution scaling, tracing, watchdog, draw prep workers, async "
                             "shaders, GPL, performance HUD, mouse & keyboard controls, party mode), sets "
                             "30 FPS, anisotropic filtering Off and disables all XML patches. Saved "
                             "immediately.")
        Tooltip(everything_btn, "Preset: turns the features back on (including async shaders and GPL; not Debug tracing), sets "
                                "Uncap FPS and 16x anisotropic filtering, and enables the recommended patches "
                                "(Skip Intro, Performance Patch, Disable Motion Blur). The performance HUD, "
                                "mouse & keyboard controls and the Party tab are preferences and stay as "
                                "they are. Saved immediately.")

        # ---- settings notebook
        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill="x", pady=(0, 8))

        # 1. Display
        tab = self._tab("Display")
        sec = self._section(tab, 0, "Resolution & window")
        self._check(sec, "Resolution scaling", self.feat_res_scaling,
                    "Lets the render resolution below override the game. Off = native 1080p rendering. "
                    "Default: on (BB_RENDER_RES).",
                    command=self.update_res_scaling_state)
        self.res_combo = self._combo(
            sec, "Render resolution:", self.res_var, RES_CHOICES,
            "From in-game menu (recommended): the in-game Output resolution and the upscaler preset "
            "(DLSS / FSR quality levels) decide the render size, and changes are kept. A fixed value "
            "here renders the 3D scene at exactly that size for the whole session and overrides the "
            "in-game preset (BB_RENDER_RES).",
            width=18, indent=True)
        self._combo(sec, "Window mode:", self.window_mode_var, WINDOW_MODE_CHOICES,
                    "Borderless (default): a frameless window covering the monitor (quick Alt+Tab). "
                    "Windowed: a normal window with title bar. Fullscreen: exclusive fullscreen at the "
                    "desktop's display mode (the driver may present with less latency); it can crash on "
                    "laptops with hybrid graphics (GPU device lost), especially at Alt+Tab. Alt+Enter "
                    "toggles fullscreen in game (BB_WINDOW_MODE).", width=12)
        self._combo(sec, "Monitor:", self.display_var, [c[0] for c in self.display_choices],
                    "Which monitor the game opens on. The list comes from bb-gpu-capabilities; "
                    "Primary (default) uses the main monitor (BB_DISPLAY).", width=24)

        sec = self._section(tab, 1, "Frame rate")
        self._combo(sec, "Frame rate target:", self.fps_var, FPS_CHOICES,
                    "Target frame rate: uncap, 60, 90, 120, 144, or 30 (the game's native rate). Above 30 needs the "
                    "FPS patch. Default: uncap (BB_FPS).", width=10)
        self._check(sec, "FPS patch (Uncap / 60 / 90)", self.feat_fps_patch,
                    "Lets the game run above 30 FPS at the chosen target, with physics and movement "
                    "speeds kept correct. Off = the game stays at 30 FPS. Default: on (BB_FPS_PATCH).")
        self._check(sec, "Live FPS clock", self.feat_live_fps,
                    "Mrsuss60's live FPS patching: an in-engine clock and a measured delta time instead of "
                    "the frame rate hooks and the FPS++ patches; the target above (60 / 90 / 120 / 144 / uncap) "
                    "can also be changed in the game's System menu (Live FPS) without a restart. While it is on "
                    "the FPS++ patches, Sprint Fix and the Performance Patch are left out (they write the "
                    "same timers), and the hooks setting below does not apply. Needs the 1.09 eboot, "
                    "otherwise the game keeps a static 60 FPS. Not used at 30. Party: each player may use "
                    "any frame rate. Default: on (bbport.ini live_fps, BB_LIVE_FPS).",
                    command=self.on_live_fps_toggle)
        self._check(sec, "Frame rate by game hooks", self.feat_frame_hooks,
                    "On: the frame rate is freed by hooks in the game's code (deadinside's 0.6-pre1): every "
                    "frame-tied timer, damping and speed follows the real frame time (no sprint dropping to "
                    "a walk above 90 FPS, physics timers at the right speed). Off: the community FPS++ "
                    "patches as before; with the hooks on, a patch that changes the same code or constants "
                    "(e.g. an FPS patch from the patches folder) is left out, with a line in the log. "
                    "Default: on (BB_FRAME_HOOKS).")
        self._combo(sec, "Frames ahead:", self.frames_ahead_var, [c[0] for c in FRAMES_AHEAD_CHOICES],
                    "How many frames the GPU thread may queue ahead of the display. 1 = least input lag, "
                    "2 = smoother frame times (default), 3 = smoothest but more lag (BB_FRAMES_AHEAD).",
                    width=20)
        self._check(sec, "Performance HUD (F11)", self.feat_hud,
                    "In-game overlay with FPS, frame time and a frame-time graph, VRAM, GPU, CPU and RAM "
                    "load. F11 shows or hides it at any time; its corner, size and metrics are in the "
                    "in-game menu (Insert > Display). A game setting (bbport.ini show_hud): F11 and the "
                    "in-game menu change the same switch. Default: off.",
                    command=lambda: self.save_game_settings("show_hud"))

        # 2. Graphics
        tab = self._tab("Graphics")
        sec = self._section(tab, 0, "Image quality")
        upscaler_tip = ("Temporal upscaling and anti-aliasing; off = none. FSR 3.1 runs on every GPU, TAA "
                        "is the lightest. FSR 4 and FSR 4.1.1 need a GPU that runs their shaders, DLSS an "
                        "NVIDIA RTX GPU and NVIDIA's library (below). The launcher cannot check the GPU, "
                        "so every choice is listed: at start the game checks and uses FSR 3.1 instead of "
                        "one this GPU lacks (its menu then greys that choice out). A game setting "
                        "(bbport.ini upscaler; in game: System > Game Settings > Display and the Insert overlay), used "
                        "at the next start. Default: on, FSR 3.1.")
        up_row = ttk.Frame(sec, style="Card.TFrame")
        up_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=2)
        sec.next_row += 1
        up_cb = ttk.Checkbutton(up_row, text="Enable upscaler", variable=self.feat_upscaler,
                                style="Card.TCheckbutton", command=self.save_upscaler)
        up_cb.pack(side="left", padx=(0, 8))
        self.upscaler_combo = ttk.Combobox(up_row, textvariable=self.upscaler_var, state="readonly",
                                           values=[c[0] for c in UPSCALER_CHOICES], width=10)
        self.upscaler_combo.pack(side="left")
        self.upscaler_combo.bind("<<ComboboxSelected>>", lambda e: self.save_upscaler())
        for widget in (up_cb, self.upscaler_combo):
            Tooltip(widget, upscaler_tip)
        self.update_upscaler_state()
        self._check(sec, "Object motion vectors", self.feat_object_motion,
                    "Exact motion vectors for animated characters and objects, so the upscaler smears less "
                    "on moving things. Small GPU cost. A game setting (bbport.ini object_motion; in game: "
                    "System > Game Settings > Upscaler > Character motion), used at the next start.",
                    command=lambda: self.save_game_settings("object_motion"))
        aniso_tip = ("Sharper textures at grazing angles (floors, roads). "
                     + "; ".join(f"{label}: {desc[0].lower() + desc[1:]}" for label, _, desc in ANISO_CHOICES)
                     + ". Very small cost. Default: 16x (BB_ANISO).")
        self.aniso_combo = self._combo(sec, "Anisotropic filtering:", self.aniso_var,
                                       [c[0] for c in ANISO_CHOICES], aniso_tip, width=10)
        self.aniso_combo.bind("<<ComboboxSelected>>", lambda e: self.update_aniso_desc())
        self.aniso_desc_lbl = ttk.Label(sec, textvariable=self.aniso_desc_var, style="Hint.TLabel")
        self.aniso_desc_lbl.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(0, 2))
        sec.next_row += 1
        self.update_aniso_desc()
        volumetric_combo = self._combo(
            sec, "Motion blur resolution:", self.volumetric_var, [c[0] for c in VOLUMETRIC_CHOICES],
            "Resolution of the game's motion blur buffers (half resolution in the game): 2x pixels / "
            "Full resolution give the blur of moving characters finer edges, some GPU cost. Smoke and "
            "mist are full resolution already. A game setting (bbport.ini volumetric_res; in game: "
            "System > Game Settings > Display).", width=18)
        volumetric_combo.bind("<<ComboboxSelected>>", lambda e: self.save_game_settings("volumetric_res"))
        # Upstream 0.51: NVIDIA's DLSS library chosen by the player (vk_dlss.cpp looks in
        # <user>/dlss first, then next to bbport.exe; the bridge bbport_dlss.dll stays next to it).
        dlss_row = ttk.Frame(sec, style="Card.TFrame")
        dlss_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=3)
        sec.next_row += 1
        dlss_tip = ("DLSS (NVIDIA RTX) needs NVIDIA's nvngx_dlss.dll. A newer one (from a game or "
                    "NVIDIA's DLSS SDK) can be chosen here: it is copied to user\\dlss and used instead "
                    "of the one next to bbport.exe. Remove goes back to that one.")
        # Label and the buttons, the short status on its own line under the buttons: the buttons
        # never move whatever the status says (a long status once pushed them off the card at the
        # minimum width); the long explanation is in the tooltip.
        lbl = ttk.Label(dlss_row, text="DLSS library:", style="Card.TLabel")
        lbl.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.dlss_choose_btn = ttk.Button(dlss_row, text="Choose...", style="Secondary.TButton",
                                          command=self.choose_dlss_dll)
        self.dlss_choose_btn.grid(row=0, column=1, sticky="w", padx=(0, 4))
        self.dlss_remove_btn = ttk.Button(dlss_row, text="Remove", style="Secondary.TButton",
                                          command=self.remove_dlss_dll)
        self.dlss_remove_btn.grid(row=0, column=2, sticky="w")
        self.dlss_var = tk.StringVar()
        self.dlss_status_lbl = ttk.Label(dlss_row, textvariable=self.dlss_var, style="Hint.TLabel",
                                         wraplength=220, justify="left")
        self.dlss_status_lbl.grid(row=1, column=1, columnspan=3, sticky="w", pady=(2, 0))
        dlss_row.columnconfigure(3, weight=1)  # extra width of the status goes here, not to the buttons
        self.dlss_base_tip = dlss_tip
        self.dlss_tips = [Tooltip(widget, dlss_tip)
                          for widget in (lbl, self.dlss_choose_btn, self.dlss_remove_btn, self.dlss_status_lbl)]
        self.update_dlss_status()
        fg_tip = ("Generated frames between the rendered ones: smoother motion on a high refresh "
                  "display, slightly more input lag. DLSS FG needs an RTX 40 or 50 series GPU and "
                  "NVIDIA's nvngx_dlssg.dll (bundled; or chosen above); FSR FG (2x) runs on most GPUs. "
                  "The HUD is taken from the rendered frame. Without support the game presents "
                  "normally and says why in its menu and log. A game setting (bbport.ini "
                  "frame_generation / fg_backend, also in the in-game menu), used at the next start. "
                  "Default: Off.")
        fg_combo = self._combo(sec, "Frame generation:", self.frame_generation_var,
                               [c[0] for c in FRAME_GENERATION_CHOICES], fg_tip, width=14)
        fg_combo.bind("<<ComboboxSelected>>", lambda e: self.save_frame_generation())
        reflex_tip = ("NVIDIA's low-latency mode (VK_NV_low_latency2): the driver paces the game so "
                      "frames queue less; Boost also keeps the GPU clocks up. NVIDIA GPUs with a "
                      "current driver; elsewhere it stays off. Auto turns it on for an NVIDIA GPU whose driver "
                      "has it. A game setting (bbport.ini reflex, also in the in-game menu), used at the next "
                      "start. Default: Auto.")
        reflex_combo = self._combo(sec, "NVIDIA Reflex:", self.reflex_var, [c[0] for c in REFLEX_CHOICES],
                                   reflex_tip, width=14)
        reflex_combo.bind("<<ComboboxSelected>>", lambda e: self.save_frame_generation())
        anti_lag_tip = ("AMD's low-latency mode (VK_AMD_anti_lag, Anti-Lag 2): the driver paces the CPU so the "
                        "game reads input as late as the GPU allows. AMD GPUs with a current driver. Auto turns "
                        "it on for an AMD GPU whose driver has it. A game setting (bbport.ini anti_lag, also in "
                        "the in-game menu: System > Game Settings > Latency), used at the next start. Default: Auto.")
        anti_lag_combo = self._combo(sec, "AMD Anti-Lag 2:", self.anti_lag_var, [c[0] for c in ANTI_LAG_CHOICES],
                                     anti_lag_tip, width=14)
        anti_lag_combo.bind("<<ComboboxSelected>>", lambda e: self.save_frame_generation())
        self._check(sec, "Variable refresh rate (G-Sync / FreeSync)", self.feat_vrr,
                    "For a G-Sync or FreeSync display: presents are not synced to vblank, so the display refreshes "
                    "when a frame arrives, and the frame rate is held just under the display's refresh "
                    "(60 -> 59, 120 -> 116, 144 -> 138) so nothing tears at the top. With Live FPS the target "
                    "above that runs at the cap. Off by default: a game cannot tell whether VRR is on. A game "
                    "setting (bbport.ini vrr, also System > Game Settings > Latency), used at the next start.",
                    command=lambda: self.save_game_settings("vrr"))
        self._check(sec, "Low-latency frame pacing", self.feat_ll_pacing,
                    "The game starts a frame only when at most one finished frame is still waiting for the "
                    "display. Without it frames pile up (up to 3 frames, 48 ms at 60 FPS) and the controls "
                    "feel late. Frame rate and game speed are unchanged. A game setting (bbport.ini "
                    "ll_pacing, also System > Game Settings > Latency), live. Default: on.",
                    command=lambda: self.save_game_settings("ll_pacing"))
        self._check(sec, "Fresh gamepad read", self.feat_pad_fresh,
                    "The gamepad is read from the device at the moment the game asks for it instead of up to "
                    "2 ms earlier. A game setting (bbport.ini pad_fresh, also System > Game Settings > Latency), live. "
                    "Default: on.",
                    command=lambda: self.save_game_settings("pad_fresh"))
        texture_combo = self._combo(
            sec, "Texture quality:", self.texture_quality_var, [c[0] for c in TEXTURE_QUALITY_CHOICES],
            "Loads big block-compressed textures (512x512 and up, with 3+ mip levels) without their largest "
            "mip levels: Half uses about a quarter of the video memory for those textures, Quarter about a "
            "sixteenth, at a softer close-up. Never touches render targets or depth. Auto (default): Half on "
            "cards with 3 GB of video memory or less, Full on bigger ones. A game setting (bbport.ini "
            "texture_quality, BB_TEXTURE_QUALITY; also in game: Textures page), used at the next start.",
            width=14)
        texture_combo.bind("<<ComboboxSelected>>", lambda e: self.save_texture_quality())
        self._check(sec, "HDR output (HDR10)", self.hdr_var,
                    "An HDR10 picture (PQ, Rec.2020) for an HDR display: the game's SDR picture keeps its "
                    "mid-tones at paper white and only its highlights are expanded towards the peak. Needs "
                    "HDR on in Windows (Settings > Display > Use HDR); without it the game stays SDR. "
                    "Works with every upscaler and frame generation. Peak, paper white, highlights, "
                    "saturation and a calibration pattern are in the game's System > Game Settings > HDR. A game setting "
                    "(bbport.ini hdr, BB_HDR), used at the next start. Default: off.",
                    command=self.save_hdr)
        hdr_peak = self._combo(sec, "HDR peak brightness:", self.hdr_peak_var,
                               [c[0] for c in HDR_PEAK_CHOICES],
                               "The brightest the HDR picture gets. Auto: what the display reports to "
                               "Windows (1000 nits when it reports nothing). Fine-tune it with the "
                               "calibration pattern in System > Game Settings > HDR (bbport.ini hdr_peak_nits, "
                               "BB_HDR_PEAK).", width=18, indent=True)
        hdr_peak.bind("<<ComboboxSelected>>", lambda e: self.save_hdr())
        hdr_paper = self._combo(sec, "HDR paper white:", self.hdr_paper_var,
                                [c[0] for c in HDR_PAPER_WHITE_CHOICES],
                                "Brightness of the picture's mid-tones and of the port's menus and HUD "
                                "under HDR. 200 nits by default; lower in a dark room (bbport.ini "
                                "hdr_paper_white, BB_HDR_PAPER_WHITE).", width=18, indent=True)
        hdr_paper.bind("<<ComboboxSelected>>", lambda e: self.save_hdr())

        sec = self._section(tab, 1, "Streaming & effects")
        self._combo(sec, "VRAM pre-upload:", self.preupload_var, [c[0] for c in PREUPLOAD_CHOICES],
                    "Uploads game memory into VRAM in the background, so there are fewer stutters when new "
                    "areas stream in. Normal = default; Full = everything (~3 GB more VRAM, 12 GB+ GPU); "
                    "Off = upload on demand (BB_PREUPLOAD).", width=30)
        self._check(sec, "Disable Motion Blur", self.feat_no_blur,
                    "Game patch by Kyo: removes the motion blur effect (and its velocity-map pass), a small "
                    "performance gain. Same as the 'Disable Motion Blur (perf increase)' XML patch and "
                    "the in-game Effects page's Motion blur switch (bbport.ini effect_motion_blur).",
                    command=self.on_quick_patch_toggle)

        # 3. Performance & Shaders
        tab = self._tab("Performance & Shaders")
        sec = self._section(tab, 0, "Performance")
        self.perf_patch_check = self._check(sec, "Performance Patch (Kyo)", self.feat_perf_patch,
                    "Game patch by Kyo: changes some of the game's debug parameters for better performance; "
                    "may slightly affect some visuals. Same as the 'Performance Patch (perf increase)' XML patch.",
                    command=self.on_quick_patch_toggle)
        self.update_live_fps_locks()
        self._check(sec, "GPU draw prep workers", self.feat_draw_prep,
                    "Prepares draw calls on parallel worker threads to take load off the GPU thread. "
                    "Default: on (BB_PREP_WORKERS).")
        self._check(sec, "Job barrier steal (CPU)", self.feat_job_barrier_steal,
                    "The main thread keeps taking render jobs from the worker threads while it waits for them "
                    "instead of spinning. Saves CPU time per frame on weak or busy CPUs when the game is "
                    "CPU-bound; no measurable change when the GPU is the limit. Idea from droogie/bbhost. "
                    "Restart required. Default: off (BB_JOB_BARRIER_STEAL).")
        self._check(sec, "Work-pool node cache (CPU)", self.feat_workpool_node_cache,
                    "Each worker pool keeps its freed job-list nodes instead of returning them to the "
                    "engine's heap, which cuts lock waits between the worker threads. Idea from "
                    "droogie/bbhost. Restart required. Default: off (BB_WORKPOOL_NODE_CACHE).")

        sec = self._section(tab, 1, "Shader compilation")
        self._check(sec, "Async shader compilation", self.feat_async_shaders,
                    "Compiles a new pipeline of a pass drawn every frame in the background and skips drawing "
                    "that object for a frame or two instead of stuttering; brief pop-in is possible. Loading "
                    "screens, one-time renders, the final frame, the UI and compute work are never skipped. "
                    "A game setting (bbport.ini async_pipelines; in game: System > Game Settings > Shaders > Async "
                    "shaders, live). Default: on.",
                    command=lambda: self.save_game_settings("async_pipelines"))
        self._check(sec, "Graphics pipeline library (GPL)", self.feat_gpl,
                    "Compiles shader parts ahead of time (startup and loading screens) and links them quickly "
                    "at draw time. Needs driver support (NVIDIA/AMD; falls back automatically). Restart "
                    "required. A game setting (bbport.ini gpl; in game: System > Game Settings > Shaders > Pipeline "
                    "libraries). Default: off.",
                    command=lambda: self.save_game_settings("gpl"))
        self._check(sec, "NaN guard (white flash from bloom)", self.feat_nan_guard,
                    "Pixel shaders write black instead of a NaN / Inf colour, so one bad pixel cannot be "
                    "spread by bloom into a white-out frame (seen for a frame or two in the Forbidden "
                    "Woods). Costs nothing measurable. Shaders are built again once. A game setting "
                    "(bbport.ini nan_guard; in game: System > Game Settings > Advanced: Shaders > NaN guard). Restart required. "
                    "Default: off.",
                    command=lambda: self.save_game_settings("nan_guard"))
        self._check(sec, "Precompile shaders at startup", self.feat_shader_precompile,
                    "Before the intro logos, builds every pipeline in the shader cache (and rebuilds the "
                    "cache for a new GPU) with a progress screen, so areas already in the cache never "
                    "stutter. Slow only the first time; later launches are quick. Esc skips. "
                    "Default: on (BB_SHADER_PRECOMPILE).")
        self._check(sec, "Shader compile progress indicator", self.feat_compile_indicator,
                    "Shows 'Compiling shaders: NN%' in a corner while new shaders compile, only on loading "
                    "screens and the main menu, never during gameplay. A game setting (bbport.ini "
                    "compile_indicator, also in the in-game menu). Default: on.",
                    command=lambda: self.save_game_settings("compile_indicator"))
        cache_row = ttk.Frame(sec, style="Card.TFrame")
        cache_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(6, 2))
        sec.next_row += 1
        export_btn = ttk.Button(cache_row, text="Export shader cache...", style="Secondary.TButton",
                                command=self.export_cache)
        export_btn.pack(side="left", padx=(0, 6))
        import_btn = ttk.Button(cache_row, text="Import shader cache...", style="Secondary.TButton",
                                command=self.import_cache)
        import_btn.pack(side="left")
        Tooltip(export_btn, "Saves your shader cache (user\\cache) as one .zip to share. It works on any "
                            "GPU: the game rebuilds it for the other GPU before the intro. It is made from "
                            "the game's shaders, so share it only with people who own the game.")
        Tooltip(import_btn, "Merges a shader cache .zip from another player into yours (nothing is "
                            "overwritten). With 'Precompile shaders at startup' on, everything in it is "
                            "built before the intro on the next launch.")

        # 4. Game
        tab = self._tab("Game")
        sec = self._section(tab, 0, "Startup")
        self._check(sec, "Skip Intro & Logos", self.feat_skip_intro,
                    "Game patch by illusion: skips the intro logo screens at startup. Same as the "
                    "'Skip Intro' XML patch and the in-game Effects page's Skip intros (bbport.ini "
                    "skip_intro). Default: on.",
                    command=self.on_quick_patch_toggle)
        self._check(sec, "Skip online/offline choice", self.feat_skip_network_choice,
                    "Skips the screen that asks whether to play online or offline at startup (game patch). "
                    "With party mode on (Party tab) the game always takes the online path instead. "
                    "Default: on (BB_SKIP_NETWORK_CHOICE).")

        sec = self._section(tab, 1, "Menus, mods & patches")
        self._check(sec, "Settings in game's System menu", self.feat_game_menu,
                    "Adds all of the port's settings as pages of the game's own System menu (Display, Effects, "
                    "Upscaler, Performance HUD, Mouse & keyboard, Game patches, Party ...). Off leaves the "
                    "game's menu untouched (the overlay, Insert, still has them). Default: on (BB_GAME_MENU).")
        self._check(sec, "Enable mods folder (mods/)", self.feat_mods,
                    "Loads loose-file mods from the mods\\ folder (switches and load order in mods.json); the "
                    "original game files are not modified. Default: on (BB_MODS_ENABLED).")
        self._check(sec, "Hunter's Dream mirror: change appearance", self.feat_dream_mirror,
                    "The mirror in the Hunter's Dream workshop opens the appearance editor (the developers' "
                    "unfinished 'Put on Disguise', restored as in bbhost). Each party member edits their own "
                    "hunter; every player in a party needs the same setting (party mod check). "
                    "Default: on (BB_DREAM_MIRROR).")
        self._check(sec, "Direct lamp travel", self.feat_lamp_travel,
                    "A lamp offers travel to the Hunter's Dream or straight to any other lamp you have lit "
                    "(the headstones' list, in the game's own travel menu): one loading screen instead of two. "
                    "In a party it is a normal party travel. Off: lamps only return to the Hunter's Dream, as "
                    "in the original game. Default: on (BB_LAMP_TRAVEL).")
        patches_btn = ttk.Button(sec, text="⚙  All XML Patches...", style="Secondary.TButton",
                                 command=self.open_patches_dialog)
        patches_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(6, 2))
        sec.next_row += 1
        Tooltip(patches_btn, "Browse, search and enable any of the community patches from "
                             "patches\\Bloodborne.xml (game version 1.09). The quick patch boxes in these tabs "
                             "stay in sync (BB_PATCHES).")

        # 5. Input & Audio
        tab = self._tab("Input & Audio")
        sec = self._section(tab, 0, "Controller & overlay")
        self._combo(sec, "Controller:", self.gamepad_var, [c[0] for c in self.gamepad_choices],
                    "Which gamepad the game uses. The list comes from bb-gpu-capabilities; Any (default) "
                    "uses whichever controller is connected (BB_GAMEPAD).", width=24)
        self._check(sec, "In-game overlay menu", self.feat_overlay,
                    "The port's overlay menu (Insert key) with the display settings plus the advanced "
                    "options, usable with gamepad, keyboard and mouse. Default: on (BB_OVERLAY).")
        self._check(sec, "Overlay menu on L3 + R3", self.feat_overlay_pad,
                    "Also opens the overlay menu by clicking both sticks (L3 + R3) on the gamepad. "
                    "The Insert key always works. Default: off (BB_OVERLAY_PAD).")
        self._check(sec, "Mouse & keyboard controls", self.feat_mouse_keyboard,
                    "PC-style controls: the mouse turns the camera (captured while playing), left click "
                    "R1, Shift+left R2, right click L2, Shift+right L1, middle click lock-on; Space "
                    "dodge, E interact, R item, X Blood Vial... (full list in the settings dialog). "
                    "Replaces the classic keyboard layout while on; a gamepad keeps working. Can be "
                    "switched in game (Insert > Controls). A game setting (bbport.ini mk_enabled). "
                    "Default: off.",
                    command=lambda: self.save_game_settings("mk_enabled"))
        self._check(sec, "Keyboard stick ramp", self.feat_key_ramp,
                    "WASD movement eases in over 70 ms and out over 45 ms like a thumb on an analog stick, "
                    "instead of jumping to full speed (after Mrsuss60/bloodborne_pc_windows_port 94388d59). "
                    "Only keyboard movement; a gamepad is untouched. Also in game (Insert > Controls). "
                    "A game setting (bbport.ini key_ramp). Default: on.",
                    command=lambda: self.save_game_settings("key_ramp"))
        self._check(sec, "Auto-hide HUD", self.feat_auto_hud,
                    "Like Elden Ring's HUD: Auto. The game's bars, item slots and echoes counter fade out while "
                    "nothing happens and come back on damage, stamina use, a fight, a lock-on, an item or weapon "
                    "change or a menu; the boss bar and prompts stay. Also in game (System > Game Settings > Game HUD). "
                    "A game setting (bbport.ini auto_hide_hud). Default: off.",
                    command=lambda: self.save_game_settings("auto_hide_hud"))
        self._check(sec, "In-game map (Hunter's Atlas)", self.feat_map,
                    "Press M (or hold L1 + R1 + Start on a gamepad) in the game for a map of the area you are in: "
                    "its floors, the lit lamps, you and your party; click a lamp to travel to it (the party travel "
                    "rules apply). The map is made from YOUR game files once (button below); nothing of it is "
                    "shipped. By MikeTat1988 (Hunter's Atlas, GPL-2.0-or-later). Also in game (Insert > Controls, "
                    "System > Game Settings > Map). A game setting (bbport.ini map_enabled). Default: off.",
                    command=self.on_map_toggle)
        map_row = ttk.Frame(sec, style="Card.TFrame")
        map_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(0, 4), padx=(22, 0))
        sec.next_row += 1
        self.map_btn = ttk.Button(map_row, text="Prepare the map", style="Secondary.TButton",
                                  command=lambda: self.prepare_map(force=True))
        self.map_btn.grid(row=0, column=0, sticky="w")
        ttk.Label(map_row, textvariable=self.map_status_var, style="Card.TLabel").grid(row=0, column=1, padx=8)
        Tooltip(self.map_btn, "Reads your game folder once (about 10 minutes, the game files are only read) and "
                              "writes the map data to user\\map. Needs the map generator (the map_generator "
                              "folder of the release). Redo it after the game files change.")
        self.refresh_map_status()
        self._check(sec, "Faster loading: use converted game files", self.feat_zstd_files,
                    "Loading screens get shorter: the map data in your game folder is stored with zlib; the button "
                    "below makes a copy of those files with zstd, which decodes about twice as fast, in a separate "
                    "folder. Your game folder is never changed and the original files stay what the party "
                    "compares. Only the files the converter listed are used, and only while the original is "
                    "unchanged (a mod that replaces a file wins). To go back, turn this off or delete the folder. "
                    "Restart required. Default: off.",
                    command=self.on_zstd_toggle)
        zstd_row = ttk.Frame(sec, style="Card.TFrame")
        zstd_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(0, 4), padx=(22, 0))
        sec.next_row += 1
        self.zstd_btn = ttk.Button(zstd_row, text="Convert game files for faster loading"+chr(10)+"(one-time, about 14 GB extra)",
                                   style="Secondary.TButton", command=self.convert_zstd_files)
        self.zstd_btn.grid(row=0, column=0, sticky="w")
        ttk.Label(zstd_row, textvariable=self.zstd_status_var, style="Card.TLabel").grid(row=1, column=0, sticky="w")
        Tooltip(self.zstd_btn, "Reads your game folder once and writes the converted files to a folder next to it "
                               "(<game folder>-zstd). About 5 to 15 minutes depending on the CPU; needs about "
                               "14 GB of free space on that drive. Resumable: start it again after an interruption. "
                               "Every converted file is checked against the original. Turns the option above on "
                               "when it is done.")
        self.refresh_zstd_status()
        prompt_combo = self._combo(
            sec, "Button prompts:", self.prompt_style_var, [c[0] for c in PROMPT_STYLE_CHOICES],
            "The icons in the game's button prompts and key guides. Auto (default): keys after "
            "keyboard or mouse input, the gamepad's own buttons after gamepad input (PlayStation pads "
            "keep the game's icons; Switch-style pads get Nintendo letters, others Xbox letters). "
            "Pick Nintendo for a pad with Nintendo-printed buttons that reports as an Xbox pad (e.g. "
            "an 8BitDo in X-input mode): only the letters change, the bottom button still confirms "
            "and then shows B. Also in game (Insert > Controls); bbport.ini prompt_style, "
            "BB_PROMPT_STYLE.", width=14)
        prompt_combo.bind("<<ComboboxSelected>>", lambda e: self.save_prompt_style())
        mk_btn = ttk.Button(sec, text="Mouse & keyboard settings...", style="Secondary.TButton",
                            command=self.open_mk_dialog)
        mk_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(4, 2))
        sec.next_row += 1
        Tooltip(mk_btn, "Mouse sensitivity, inverted look, smoothing and dead zone, and the list of "
                        "key bindings. Saved to bbport.ini (mk_* keys); a running game picks the "
                        "changes up within a second.")

        sec = self._section(tab, 1, "Audio")
        self._check(sec, "Mute when in background", self.feat_mute_unfocused,
                    "Mutes the game while its window is not focused (e.g. after Alt+Tab). "
                    "Default: on (BB_MUTE_UNFOCUSED).")

        # 6. Party (co-op over the Internet / LAN, BB_PARTY_*)
        self.build_party_tab()
        self.build_party_settings_tab(PARTY_RULES_TAB_TITLE, PARTY_RULES_TAB_INTRO, PARTY_RULES_TAB)
        self.build_party_settings_tab(MY_PARTY_TAB_TITLE, MY_PARTY_TAB_INTRO, MY_PARTY_TAB)


        # 7. Advanced / Debug
        tab = self._tab("Advanced / Debug")
        sec = self._section(tab, 0, "Diagnostics")
        self._check(sec, "Debug tracing (heartbeat/hang dump)", self.feat_tracing,
                    "Diagnostic tracing for bug reports: a once-a-second heartbeat (frames and GPU submits per "
                    "second) and hang dumps with thread states and main-thread samples in out\\. Cheap: no "
                    "measurable fps cost. Default: off (BB_TRACE). The slow full import log is separate: "
                    "BB_TRACE_IMPORTS=1.")
        self._check(sec, "Save frame stats to logs\\", self.feat_save_log,
                    "Writes frame and readback statistics to logs\\<time>.frames.csv / .readbacks.csv for "
                    "performance analysis. Default: off (BB_SAVE_LOG).")
        self._check(sec, "Audio log (crackling sound)", self.feat_audio_log,
                    "Logs late sound buffers, sound dropouts and a sound timing summary once a minute, "
                    "for crackling or popping reports. At most one line a second. Default: off (BB_AUDIO_LOG).")
        self._check(sec, "Loading log (stuck loading screen)", self.feat_load_log,
                    "Logs each step of every map load and, when a loading screen stays up for 40 seconds, a "
                    "report of what the load is waiting for (the game's load steps, the file loader threads, "
                    "the map blocks, the files it keeps opening), for reports of an endless loading screen. "
                    "Costs a few log lines per load. Default: off (BB_LOAD_TRACE).")
        self._check(sec, "Input log (stuck or lost button)", self.feat_input_log,
                    "Logs mouse button presses and releases (mouse & keyboard mode) and the repairs of a button "
                    "left held, for reports of R1 or another button that sticks or does nothing. Default: off (BB_INPUT_LOG).")
        self._check(sec, "Boss log (stuck or ignoring bosses)", self.feat_boss_log,
                    "Logs a boss's position, animation, health and the nearest player every 10 s while a boss bar "
                    "is up, for reports of a boss that stands still or ignores a player in a party. The "
                    "\"may be stuck\" line is always logged. Default: off (BB_BOSS_LOG).")
        self._check(sec, "Boss health log (Ludwig after a wipe)", self.feat_boss_hp_log,
                    "Logs Ludwig's health, maximum health and the party's boss scaling whenever they change, after "
                    "every load, for reports of his second-half scene or a \"Prey Slaughtered\" banner with him alive "
                    "after a party wipe. Default: off (BB_PARTY_BOSS_HP_LOG).")
        self._check(sec, "Event sync log (party boss events)", self.feat_event_sync_log,
                    "Logs the event states other players send to this game (boss phases, doors, bell events), at "
                    "most 600 lines of each kind, for reports of a scene or fight that started on its own in a "
                    "party. Default: off (BB_PARTY_EVENT_SYNC_LOG).")
        self._check(sec, "Network receive gap log (co-op outages)", self.feat_net_rxgap_log,
                    "For reports of \"connection unstable\" or outage lines in a party: when a player's game "
                    "traffic was silent for 2 s or more, whether this PC's receive thread ran on time "
                    "meanwhile and whether the other players kept arriving, plus a summary once a minute. "
                    "At most 20 lines a minute. Default: off (BB_NET_RXGAP_LOG).")
        self._check(sec, "Party arrival render log (black world)", self.feat_arrival_log,
                    "After each party travel or join load: whether the 3D world drew, where the camera is "
                    "and the video memory state, 3 s and 10 s after arriving. Two lines per arrival. "
                    "Default: off (BB_ARRIVAL_LOG).")
        self._check(sec, "Party frame cost log (freezes in a party)", self.feat_party_perf,
                    "For reports of freezes or stutter in a party: every 10 s, how long the party code took per "
                    "frame (typical and worst), by part, plus any single step over 1 ms. Use with the frame "
                    "stats of the game log. Default: off (BB_PARTY_PERF).")
        self._check(sec, "GPU crash detail (transfers)", self.feat_gpu_crash_detail,
                    "For reports of a GPU crash (device lost): the crash report in out\\device_lost_*.log "
                    "also names the buffer copy, fill, image upload or clear that was running, with its "
                    "target and size. Costs a little GPU time on every copy. Default: off "
                    "(BB_BREADCRUMBS_TRANSFERS).")
        self._check(sec, "Online memory watch (crash)", self.feat_heap_watch_log,
                    "Every 20 s: which parts of the game hold the memory the online code uses (server "
                    "requests, the other players' character sync), and each request that fails. For reports of "
                    "a crash with the game's own 'Transaction failed' panic. Default: off (BB_HEAP_WATCH_LOG).")
        self._check(sec, "Party spectate camera log", self.feat_spectate_log,
                    "While a dead player watches a boss fight: camera resets per minute and the largest "
                    "camera jump and turn between frames, one line every 10 s. Default: off "
                    "(BB_PARTY_SPECTATE_LOG).")
        self._check(sec, "Party host-death lock log (guest frozen)", self.feat_hostdead_log,
                    "On a guest, from the host's death until the next load: four lines a second with the "
                    "game's host-death locks, the left stick and how far your character moved. For reports of "
                    "a guest that cannot move or open menus after the host died. Default: off (BB_HOSTDEAD_LOG).")
        self._check(sec, "Boot freeze dump (stuck before the title)", self.feat_boot_watchdog,
                    "Until the first world load: when the game's start stands still for 20 s (no frames, "
                    "or the title's party Continue stops), writes every game thread's state and stack to "
                    "out\boot_hang_<time>.log and the log. For reports of a game that stays on a gray or "
                    "black screen at start. Default: off (BB_BOOT_WATCHDOG).")

        self._check(sec, "NaN guard: mark bad pixels (diagnostic)", self.feat_nan_guard_mark,
                    "With the NaN guard on, a NaN / Inf pixel is drawn magenta-ish instead of black, so a "
                    "screenshot shows where the white flash started. Diagnostic. Shaders are built again "
                    "once. A game setting (bbport.ini nan_guard_mark). Restart required. Default: off.",
                    command=lambda: self.save_game_settings("nan_guard_mark"))
        self._check(sec, "Faster loading screens: no frame wait", self.feat_fast_loading,
                    "While a loading screen is up the game does not wait for the frame rate limit between steps "
                    "(the loading screen still animates at about 60 frames per second). Not at 30 FPS and not "
                    "during cutscenes. A game setting (bbport.ini fast_loading; BB_FAST_LOADING=0 turns it off). "
                    "Restart required. Default: on.",
                    command=lambda: self.save_game_settings("fast_loading"))
        self._check(sec, "Faster loading screens: quicker fades", self.feat_fast_fades,
                    "The fade to black and back that goes with a map load runs twice as fast (at any frame rate). "
                    "A game setting (bbport.ini fast_fades; BB_FAST_FADES=0 turns it off). Restart required. "
                    "Default: on.",
                    command=lambda: self.save_game_settings("fast_fades"))
        self._check(sec, "Faster loading: 4 loading threads", self.feat_load_workers,
                    "The game unpacks its map files on 3 threads; with this on, a PC with 6 or more logical CPUs "
                    "uses 4. A game setting (bbport.ini load_workers; BB_LOAD_WORKERS=0 turns it off, "
                    "BB_LOAD_WORKERS=N sets the number). Restart required. Default: on.",
                    command=lambda: self.save_game_settings("load_workers"))
        self._check(sec, "Log output through a background thread", self.feat_log_async,
                    "The game's log lines are handed to a background thread that writes them to this launcher "
                    "(or the log file), so a slow reader cannot freeze the game for seconds. A game setting "
                    "(bbport.ini log_async; BB_LOG_ASYNC=0 turns it off). Restart required. Default: on.",
                    command=lambda: self.save_game_settings("log_async"))
        self._check(sec, "Keep network addresses in the log (diagnostic)", self.feat_log_raw_ips,
                    "Off (default): every IP address in the game's log and in this launcher's log is hidden "
                    "(1.2.3.4 becomes 1.2.x.x; IPv6 keeps its first two groups), so a log can be posted. On: "
                    "the real addresses are logged, for a network problem that cannot be told from the masked "
                    "ones. The net doctor then also tells two PCs on the same home network apart. A game "
                    "setting (bbport.ini log_raw_ips; BB_LOG_RAW_IPS=1). Restart required. Default: off.",
                    command=lambda: self.save_game_settings("log_raw_ips"))
        self._check(sec, "Log output stall report (game freezes)", self.feat_log_stall,
                    "Logs a line when the reader of the game's output (this launcher, a log file) took "
                    "100 ms or more to accept a block of log lines. For reports of freezes of a few seconds. "
                    "Default: off (BB_LOG_STALL_MS).")
        self._check(sec, "Background save writes (experimental)", self.feat_save_commit_async,
                    "May reduce the freezes of a few seconds some guests see when the game saves. Closing a save file hands the flush to disk and the rename to a background thread, so a slow "
                    "or synced save folder cannot freeze the game for seconds. Experimental. A game setting "
                    "(bbport.ini save_commit_async; BB_SAVE_COMMIT_ASYNC=1 also forces it). Restart "
                    "required. Default: off.",
                    command=lambda: self.save_game_settings("save_commit_async"))

        sec = self._section(tab, 1, "Watchdog")
        self._check(sec, "Watchdog", self.feat_watchdog,
                    "Watches the game for freezes (no frames presented) and writes a hang dump with the "
                    "thread stacks when it hangs. Default: on (BB_WATCHDOG).")
        self._combo(sec, "Timeout (s):", self.timeout_var, TIMEOUT_CHOICES,
                    "Ends the game automatically after this many seconds (for testing). "
                    "0 = no limit, the default (BB_TIMEOUT).", width=12, indent=True)

        # Party logging (docs/party/logging.md): BB_PARTY_LOG / BB_PARTY_LOG_AREAS
        sec = self._section(tab, 0, "Party logging", row=1)
        self._combo(sec, "Level:", self.party_log_level_var, [label for label, _ in PARTY_LOG_LEVELS],
                    "Normal: the usual party log (no extra cost). Verbose: every party line gets a tag that "
                    "lines up the host's and the guests' logs (run id, slot, seconds since start, the shared "
                    "party clock, local time), a state snapshot every 10 s and events for loads, deaths, "
                    "dialogs, prompts, item boxes and every message between the games. Trace: verbose plus "
                    "message contents. Use the same level on every PC (BB_PARTY_LOG).", width=12)
        for key, label in PARTY_LOG_AREAS:
            self._check(sec, label, self.party_log_area_vars[key],
                        f"Verbose / Trace: log the '{key}' area (BB_PARTY_LOG_AREAS). All on = everything.")

        sec = self._section(tab, 1, "Support", row=1)
        self._check(sec, "Save a support bundle after a crash", self.auto_support_bundle,
                    "When the game ends with an error, the launcher writes logs\\support_<time>.zip "
                    "(the same as the button below). Default: on.")
        self._check(sec, "Tell me when a new version is out", self.check_updates,
                    "At start, asks GitHub (at most every 6 hours, 3 s timeout, nothing sent about you) "
                    "whether a newer bbport release exists and shows a line with its link. Every PC in a "
                    "party needs the same version. Default: on.", command=self.save_settings)
        btn = ttk.Button(sec, text="Save support bundle...", style="Secondary.TButton",
                         command=self.save_support_bundle)
        btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(6, 2))
        sec.next_row += 1
        Tooltip(btn, "One zip to send with a bug report: this launcher's logs (the last sessions), crash and "
                     "hang logs, summary.log, bbport.ini, the launcher settings and info.txt (version, build, "
                     "CPU, GPU). Passwords, party codes, tokens, IP addresses and your Windows user name are "
                     "removed; saves, game files and shader caches are never included.")
        ttk.Label(sec, text="In game: F9 (or Party tab > Mark an issue) writes\n"
                            "=== USER MARK n === into every player's log.",
                  style="Card.TLabel", justify="left").grid(row=sec.next_row, column=0, columnspan=2,
                                                            sticky="w", pady=(4, 0))
        sec.next_row += 1

        sec = self._section(tab, 0, "Shader cache builder", row=2)
        self.warper_btn = ttk.Button(sec, text="Build shader cache (world warper)...", style="Secondary.TButton",
                                     command=self.build_shader_cache_warper)
        self.warper_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        Tooltip(self.warper_btn,
                "Starts the game in a test mode that travels through every lamp and area by itself (about "
                "70 areas, one loading screen each), looks round, walks, uses the weapons and items and "
                "fights a few enemies in each, so the shader cache holds what those areas need: later "
                "play stutters less. Takes about an hour; Stop cancels (pressing this again resumes). "
                "It plays on a COPY of your save folder (user\\world_warper): your own saves are never "
                "changed. At the end the shader cache is exported as one .zip - made from the game's "
                "shaders, so share it only with people who own the game.")
        ttk.Label(sec, text="Long run (about an hour) on a copy of your save;\n"
                            "exports the shader cache .zip at the end.",
                  style="Card.TLabel", justify="left").grid(row=sec.next_row, column=0, columnspan=2,
                                                            sticky="w", pady=(2, 0))
        sec.next_row += 1

        self.update_res_scaling_state()
        self.update_party_state()
        self.notebook.bind("<<NotebookTabChanged>>", lambda e: self.refresh_party_code(), add="+")

        # Launch, log and log buttons: packed before the notebook, so a window shorter than the
        # content clips the settings tabs and then shrinks the log, never the Launch button.
        bottom = ttk.Frame(main)
        bottom.pack(side="bottom", fill="both", expand=True, before=self.notebook)

        # launch / stop
        action = ttk.Frame(bottom)
        action.pack(fill="x", pady=(0, 8))
        self.launch_btn = ttk.Button(action, text="▶  LAUNCH BLOODBORNE", style="Action.TButton",
                                     command=self.launch_game)
        self.launch_btn.pack(side="left", fill="x", expand=True, ipady=8)
        self.stop_btn = ttk.Button(action, text="■  Stop", style="Secondary.TButton",
                                   command=self.stop_game, state="disabled")
        self.stop_btn.pack(side="right", padx=(10, 0), ipady=8)
        Tooltip(self.launch_btn, "Saves the settings, checks the game files and the build "
                                 "(bbport.exe, run.bat, patches) and starts the game through run.bat. "
                                 "Its output appears in the log below and in launcher.log.")
        Tooltip(self.stop_btn, "Stops the running game and everything run.bat started.")

        # log header
        log_header = ttk.Frame(bottom)
        log_header.pack(fill="x")
        ttk.Label(log_header, text="Launcher Log:", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.hide_vk_var = tk.BooleanVar(value=self.settings.get("hide_vk", True))
        hide_vk_cb = ttk.Checkbutton(log_header, text="Hide Vulkan warnings", variable=self.hide_vk_var)
        hide_vk_cb.pack(side="right")
        Tooltip(hide_vk_cb, "Hides the noisy Vulkan instance warnings in this panel; "
                            "launcher.log still gets the full output.")

        # bottom button bar
        bar = ttk.Frame(bottom)
        bar.pack(side="bottom", fill="x", pady=(6, 0))
        for text, command, tip, padx in (
                ("✓ Verify Setup", self.manual_verify_setup,
                 "Checks the game folder (eboot.bin, version 1.09), the compiled bbport.exe, run.bat, "
                 "the patch script and the Vulkan runtime without launching.", 0),
                ("Copy log", self.copy_log, "Copies the log panel's text to the clipboard.", 6),
                ("Clear", self.clear_log, "Clears the log panel (launcher.log is kept).", 0),
                ("Open launcher.log", self.open_log_file,
                 "Opens the full log of the last launch in your text editor.", 6)):
            btn = ttk.Button(bar, text=text, style="Secondary.TButton", command=command)
            btn.pack(side="left", padx=padx)
            Tooltip(btn, tip)
        reset_btn = ttk.Button(bar, text="Reset shader cache", style="Secondary.TButton",
                               command=self.reset_shader_cache)
        reset_btn.pack(side="right")
        Tooltip(reset_btn, "Deletes the shader cache (only while the game is closed). Use it when an area "
                "is drawn wrong on this PC; the shaders are compiled again while you play.")

        # log text + scrollbar
        log_frame = ttk.Frame(bottom)
        log_frame.pack(fill="both", expand=True, pady=(2, 0))
        self.log_text = tk.Text(log_frame, height=3, bg="#111111", fg="#a0a0a0", insertbackground="white",
                                font=("Consolas", 9), relief="flat", wrap="word")
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

    # Settings tab helpers: a tab holds two side-by-side sections; a section is a grid of
    # checkboxes (full width) and label + combobox rows, each with a tooltip.
    def _tab(self, title: str) -> ttk.Frame:
        """A settings tab. Its content scrolls (scrollbar + mouse wheel) when the window is shorter
        than the tab, e.g. at high Windows display scaling (#41). Returns the content frame; the
        notebook page is `tab.page` (for notebook.select)."""
        page = ttk.Frame(self.notebook, style="Card.TFrame")
        canvas = tk.Canvas(page, bg="#252526", highlightthickness=0, borderwidth=0)
        vscroll = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vscroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        tab = ttk.Frame(canvas, style="Card.TFrame", padding=(14, 10, 14, 12))
        tab.columnconfigure(0, weight=1, uniform="sections")
        tab.columnconfigure(1, weight=1, uniform="sections")
        tab.page = page
        page.content = tab
        self._tab_contents = getattr(self, "_tab_contents", []) + [tab]
        item = canvas.create_window(0, 0, window=tab, anchor="nw")

        def refit(_event=None):
            need = tab.winfo_reqheight()
            if int(canvas.cget("height")) != need:
                canvas.configure(height=need)  # the notebook asks for the whole tab when there is room
            canvas.itemconfigure(item, width=canvas.winfo_width())
            canvas.configure(scrollregion=(0, 0, 0, need))
            short = canvas.winfo_height() > 1 and canvas.winfo_height() < need
            if short and not vscroll.winfo_ismapped():
                vscroll.pack(side="right", fill="y", before=canvas)
            elif not short and vscroll.winfo_ismapped():
                vscroll.pack_forget()
                canvas.yview_moveto(0)

        def wheel(event):
            if vscroll.winfo_ismapped():
                canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

        tab.bind("<Configure>", refit, add="+")
        canvas.bind("<Configure>", refit, add="+")
        page.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", wheel), add="+")
        page.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"), add="+")
        self.notebook.add(page, text=title)
        return tab

    def _section(self, tab, column: int, title: str, row: int = 0) -> ttk.Frame:
        sec = ttk.Frame(tab, style="Card.TFrame")
        sec.grid(row=row, column=column, sticky="nw", padx=(0, 16) if column == 0 else 0,
                 pady=(12 if row else 0, 0))
        ttk.Label(sec, text=title.upper(), style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        sec.next_row = 1
        return sec

    def _check(self, sec, text, var, tip, command=None):
        cb = ttk.Checkbutton(sec, text=text, variable=var, style="Card.TCheckbutton", command=command)
        cb.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=2)
        sec.next_row += 1
        Tooltip(cb, tip)
        return cb

    def _combo(self, sec, text, var, values, tip, width=16, indent=False):
        lbl = ttk.Label(sec, text=text, style="Card.TLabel")
        lbl.grid(row=sec.next_row, column=0, sticky="w", pady=3, padx=(22 if indent else 0, 8))
        combo = ttk.Combobox(sec, textvariable=var, values=values, state="readonly", width=width)
        combo.grid(row=sec.next_row, column=1, sticky="w", pady=3)
        sec.next_row += 1
        Tooltip(lbl, tip)
        Tooltip(combo, tip)
        return combo

    def _entry(self, sec, text, var, tip, width=22, show=None, button=None):
        """Label + text entry row (optionally with a small button after the entry)."""
        lbl = ttk.Label(sec, text=text, style="Card.TLabel")
        lbl.grid(row=sec.next_row, column=0, sticky="w", pady=3, padx=(0, 8))
        holder = ttk.Frame(sec, style="Card.TFrame")
        holder.grid(row=sec.next_row, column=1, sticky="w", pady=3)
        entry = ttk.Entry(holder, textvariable=var, width=width, show=show or "")
        entry.pack(side="left")
        btn = None
        if button is not None:
            btn_text, command, btn_tip = button
            btn = ttk.Button(holder, text=btn_text, style="Secondary.TButton", command=command, width=10)
            btn.pack(side="left", padx=(6, 0))
            Tooltip(btn, btn_tip)
        sec.next_row += 1
        Tooltip(lbl, tip)
        Tooltip(entry, tip)
        return lbl, entry, btn, holder

    # ------------------------------------------------------------- party
    def open_save_editor(self):
        """The Save editor window (scripts/saveedit): edits a character save after an automatic backup."""
        win = getattr(self, "saveedit_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            return
        try:
            scripts_dir = str(APP_DIR / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            from saveedit import ui as saveedit_ui
        except Exception as ex:  # a missing or broken module only removes the editor
            messagebox.showerror("Save editor", f"scripts/saveedit is missing or broken: {ex}")
            return

        def game_dir():
            text = self.eboot_var.get().strip()
            return resolve_game_dir(text) if text else None

        def update_party(user, slot, data):
            save_editor_module()._update_party_characters(user, slot, data)

        win = self.saveedit_win = tk.Toplevel(self)
        win.title("Save editor")
        win.configure(bg=self.cget("bg"))
        win.geometry("780x900")
        tab = saveedit_ui.SaveEditorTab(win, party_user_dir, game_dir, lambda: party_user_dir() / "cache",
                                        running_instances, lambda m: self.log(m), update_party)
        tab.pack(fill="both", expand=True)
        self.saveedit_tab = tab
        tab.refresh_slots()

    def build_party_tab(self):
        tab = self.party_tab = self._tab("Party")
        sec = self._section(tab, 0, "Party")
        mode_tip = ("Play the game together with friends (co-op). Host a party: your game is the party's "
                    "host and the launcher shows a party code to give to your friends. Join a party: "
                    "enter the host's code. Off: the game starts single-player; a party game can then "
                    "be started or joined in the game itself (title screen: Party, after New Game, or "
                    "System > Party Settings > Party; it restarts into party mode on its own and remembers the host "
                    "address and password in user\\party.json). Party mode uses the game's online "
                    "title path and always the party saves. Default: Off (BB_PARTY=host|join, unset = off).")
        self.party_mode_combo = self._combo(sec, "Mode:", self.party_mode_var, [m[0] for m in PARTY_MODES],
                                            mode_tip, width=16)
        self.party_mode_combo.bind("<<ComboboxSelected>>", lambda e: self.on_party_change())
        name_lbl, self.party_name_entry, _, _ = self._entry(
            sec, "Your name:", self.party_name_var,
            "The name the others see for you: 1-16 letters, digits, _ or -. It is also your online ID "
            "in the game. Default: your Windows user name (BB_PARTY_NAME).", width=18)
        max_tip = ("Most players in the party, you included: 2, 3 (the game's normal co-op limit) or 4 "
                   "(experimental: the game was not made for 4 players, expect issues). The host's value "
                   "applies to the whole party: a player who joins uses the host's, whatever this says "
                   "(the Join list starts the game with it; your own setting is only used when you host). "
                   "Default: 3 (BB_PARTY_MAX).")
        self.party_max_combo = self._combo(sec, "Max players:", self.party_max_var,
                                           PARTY_MAX_CHOICES_LARGE if self.party_large.get() else PARTY_MAX_CHOICES,
                                           max_tip, width=6)
        self.party_large_cb = self._check(sec, "Large parties: offer 5 and 6 players (experimental)", self.party_large,
                                          PARTY_LARGE_TIP, command=self.on_party_large_toggle)
        auto_cb = self._check(sec, "Automatic summoning", self.party_auto,
                              "The party members are summoned into the host's world automatically (no "
                              "bells, no Insight needed) and come back after a death or a boss. Off: use "
                              "the Beckoning / Small Resonant Bells yourself. Default: on (BB_PARTY_AUTO).",
                              command=self.save_settings)
        seamless_cb = self._check(sec, "Seamless party rules", self.party_seamless,
                                  "Party rules instead of the game's co-op rules: bells work anywhere "
                                  "(also after the area's boss is dead), the session survives boss kills, "
                                  "and guests keep full HP instead of 70%. The host's setting counts. "
                                  "Default: on (BB_PARTY_SEAMLESS).",
                                  command=self.save_settings)
        dsummon_cb = self._check(sec, "Direct summon", self.party_direct_summon,
                                 "The host hands its world straight to a ready companion's game, so the "
                                 "summon starts within seconds instead of waiting for bell signs (the bell "
                                 "signs stay as the fallback). Default: on (BB_PARTY_DIRECT_SUMMON).",
                                 command=self.save_settings)
        self.party_separate_save.set(True)
        save_cb = self._check(sec, "Separate party saves (always)", self.party_separate_save,
                              "Party play always uses its own save folder (user\\savedata_party), so your "
                              "single-player save (user\\savedata) is never touched by a party session. "
                              "The first time, the launcher offers to copy your single-player save. The "
                              "game backs up the party save at every party start and every 10 minutes "
                              "(user\\save_backups, newest 10 kept, both changeable in the My Party tab; "
                              "README.txt there explains restoring). Party games can also be started in "
                              "the game: System > Party Settings > Party on the title screen (or Party after New Game).",
                              command=self.save_settings)
        save_cb.configure(state="disabled")
        copy_btn = ttk.Button(sec, text="Copy single-player save to party save", style="Secondary.TButton",
                              command=self.copy_solo_save_to_party)
        copy_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(4, 2))
        sec.next_row += 1
        Tooltip(copy_btn, "Copies user\\savedata (your single-player characters) to user\\savedata_party, "
                          "the folder party sessions with separate saves play from. Your single-player "
                          "save is only read. An existing party save is backed up to "
                          "user\\save_backups\\savedata_party first.")
        undo_btn = ttk.Button(sec, text="Undo last party session", style="Secondary.TButton",
                              command=self.undo_last_party_session)
        undo_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        Tooltip(undo_btn, "Puts your saves back as they were right before your last party session "
                          "(host or guest): the game copies user\\savedata and user\\savedata_party to "
                          "user\\save_backups\\party_sessions at every party start. You see what will be "
                          "replaced before anything changes, and your current saves are copied there "
                          "first, so the undo can be undone the same way.")
        edit_btn = ttk.Button(sec, text="Save editor...", style="Secondary.TButton", command=self.open_save_editor)
        edit_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        Tooltip(edit_btn, "Edit a single-player or party character: stats, Echoes, Insight, items, bosses, lamps. "
                          "A backup of the whole save folder is made before every write (Backups... restores it); "
                          "nothing is written while the game runs.")
        offline_btn = ttk.Button(sec, text="Copy party character to offline...", style="Secondary.TButton",
                                 command=self.copy_party_character_to_offline)
        offline_btn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        Tooltip(offline_btn, "Copies a party character (user\\savedata_party) into a single-player slot "
                             "(user\\savedata) so it also plays without the party: the summoned-guest body type "
                             "and the host's Chalice Dungeon left in the network slot are removed in the copy. "
                             "The party save is only read; the single-player folder is backed up to "
                             "user\\save_backups\\savedata first, and a slot that holds a character is only "
                             "replaced after you agree.")
        editor_row = ttk.Frame(sec, style="Card.TFrame")
        editor_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        export_btn = ttk.Button(editor_row, text="Export for save editor...", style="Secondary.TButton",
                                command=self.export_for_save_editor)
        export_btn.pack(side="left")
        import_btn = ttk.Button(editor_row, text="Import from save editor...", style="Secondary.TButton",
                                command=self.import_from_save_editor)
        import_btn.pack(side="left", padx=(6, 0))
        Tooltip(export_btn, "Copies a character (single-player or party save, any slot) to a folder you pick, "
                            "in a form save editors can open. A save last made as a guest in another world "
                            "is fixed up in the copy only; your save is not changed. Edit that copy, then "
                            "use Import from save editor.")
        Tooltip(import_btn, "Puts an edited export back into the save slot it came from. Your current "
                            "saves are backed up to user\\save_backups first, and what the export fixed "
                            "up for the editor is put back as the game wrote it, so party progress stays.")
        # The party guide and (developer checkout) the local test in one row (the party's settings:
        # the Party Rules and My Party tabs)
        tools_row = ttk.Frame(sec, style="Card.TFrame")
        tools_row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(6, 2))
        sec.next_row += 1
        help_btn = ttk.Button(tools_row, text="Party help", style="Secondary.TButton",
                              command=self.show_party_help)
        help_btn.pack(side="left")
        Tooltip(help_btn, PARTY_HELP_SHORT)
        self.party_test_btn = None
        if MP_INSTANCES.is_file():
            self.party_test_btn = ttk.Button(tools_row, text="Local test", style="Secondary.TButton",
                                             command=self.run_party_local_test)
            self.party_test_btn.pack(side="left", padx=(6, 0))
            Tooltip(self.party_test_btn, "Developer test: runs tools\\mp\\instances.py setup --count 2, "
                                         "then run --count 2 --seconds 300 (two game instances on this "
                                         "PC, side by side, for 5 minutes). Its output appears in the "
                                         "log below. Needs a built game (out\\bbport.exe).")

        sec = self._section(tab, 1, "Connection")
        port_tip = ("UDP/TCP port of the party on this PC (1024-65535). The host's friends connect to it; "
                    "forward it in your router if UPnP cannot open it. Default: 9307 (BB_PARTY_PORT).")
        port_lbl = ttk.Label(sec, text="Port:", style="Card.TLabel")
        port_lbl.grid(row=sec.next_row, column=0, sticky="w", pady=3, padx=(0, 8))
        port_row = ttk.Frame(sec, style="Card.TFrame")
        port_row.grid(row=sec.next_row, column=1, sticky="w", pady=3)
        sec.next_row += 1
        self.party_port_entry = ttk.Entry(port_row, textvariable=self.party_port_var, width=7)
        self.party_port_entry.pack(side="left")
        upnp_cb = ttk.Checkbutton(port_row, text="UPnP", variable=self.party_upnp, style="Card.TCheckbutton",
                                  command=self.save_settings)
        upnp_cb.pack(side="left", padx=(10, 0))
        Tooltip(port_lbl, port_tip)
        Tooltip(self.party_port_entry, port_tip)
        Tooltip(upnp_cb, "Asks your router (UPnP) to open the party port while the game runs, so friends "
                         "can connect without manual port forwarding. Harmless when the router does not "
                         "support it. Default: on (BB_PARTY_UPNP=1/0).")
        rdv_cb = self._check(sec, "Find each other through the public DHT (shares your IP)", self.party_rendezvous,
                             PARTY_RENDEZVOUS_TIP, command=self.save_settings)
        relay_cb = self._check(sec, "Relay for party members that cannot reach the host", self.party_member_relay,
                               PARTY_MEMBER_RELAY_TIP, command=self.save_settings)
        ipv6_cb = self._check(sec, "Use IPv6 when both PCs have it", self.party_ipv6, PARTY_IPV6_TIP,
                              command=self.save_settings)
        vpn_tip = ("Host: put your VPN address (Radmin VPN, Hamachi, ZeroTier, Tailscale) into the party "
                   "code, so friends in the same VPN network join with it. Auto (default): when such an "
                   "adapter is up; otherwise nothing changes. Off: never. Or pick one adapter by name. "
                   "The host's choice, read when the game starts. Also in the game: System > Party Settings > Party "
                   "network. bbport.ini party_vpn=auto|off|<adapter name>, BB_PARTY_VPN.")
        vpn_lbl = ttk.Label(sec, text="Host over a VPN:", style="Card.TLabel")
        vpn_lbl.grid(row=sec.next_row, column=0, sticky="w", pady=3, padx=(0, 8))
        vpn_row = ttk.Frame(sec, style="Card.TFrame")
        vpn_row.grid(row=sec.next_row, column=1, sticky="w", pady=3)
        sec.next_row += 1
        self.party_vpn_combo = ttk.Combobox(vpn_row, textvariable=self.party_vpn_var, values=["Auto", "Off"],
                                            state="readonly", width=24)
        self.party_vpn_combo.pack(side="left")
        self.party_vpn_combo.bind("<<ComboboxSelected>>", lambda e: self.on_vpn_change())
        Tooltip(vpn_lbl, vpn_tip)
        Tooltip(self.party_vpn_combo, vpn_tip)
        vpn_addr_lbl, self.party_vpn_addr_entry, vpn_copy_btn, _ = self._entry(
            sec, "VPN address\n(friends in your VPN):", self.party_vpn_addr_var,
            "Your address in the VPN network with the party port, like 26.12.34.56:9307. Copy it and send it "
            "to a friend in the same VPN: they paste it as the party code (the port is added if they leave "
            "it out). The LAN code holds the same address while the game hosts.",
            width=20, button=("Copy", self.copy_vpn_address, "Copies the VPN address and the party port."))
        self.party_vpn_addr_entry.state(["readonly"])
        self.party_vpn_info_lbl = ttk.Label(sec, textvariable=self.party_vpn_info_var, style="Hint.TLabel",
                                            wraplength=340, justify="left")
        self.party_vpn_info_lbl.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(0, 2))
        sec.next_row += 1
        public_lbl, self.party_public_entry, _, _ = self._entry(
            sec, "Public address:", self.party_public_var,
            "Host only: the address put into the party code. Empty (recommended) = found automatically "
            "through the STUN server. Set it for a fixed IP / DNS name or a VPN address, e.g. "
            "203.0.113.5 or 203.0.113.5:9307 (BB_PARTY_PUBLIC_ADDR).")
        stun_lbl, self.party_stun_entry, _, _ = self._entry(
            sec, "STUN server:", self.party_stun_var,
            "Server (host:port) that tells the game its public Internet address for the party code and "
            "connections. 'off' = no STUN (LAN / VPN / fixed public address only). Empty = the default "
            f"{PARTY_DEFAULT_STUN} (BB_PARTY_STUN).")
        pw_lbl, self.party_password_entry, _, _ = self._entry(
            sec, "Password:", self.party_password_var,
            "Optional extra password: the host and every member must enter the same one. The party code "
            "already contains a secret; a password also keeps out people who get hold of the code, and "
            f"makes the code 3 characters shorter (like {PARTY_CODE_EXAMPLE}). Pick one that "
            "is not easy to guess: it then carries the party's protection. Setting or removing it "
            "gives the host a new party code (once): send friends the new one. "
            "Stored in launcher_settings.json. Default: none (BB_PARTY_PASSWORD).", show="*")
        open_cb = self._check(sec, "Open party: no password, join by address (LAN/VPN)", self.party_open,
                              PARTY_OPEN_TIP, command=self.on_party_open_toggle)
        self.party_open_any_level_cb = self._check(sec, "Any level can join my open game", self.party_open_any_level,
                                                   PARTY_OPEN_ANY_LEVEL_TIP, command=self.on_party_open_any_level_toggle)
        self.party_invaders_cb = self._check(sec, "Allow invaders (listed games)", self.party_invaders, PARTY_INVADERS_TIP,
                                             command=self.on_party_invaders_toggle)
        self.party_max_invaders_combo = self._combo(sec, "Max invaders:", self.party_max_invaders_var, PARTY_MAX_INVADERS_CHOICES,
                                                    PARTY_MAX_INVADERS_TIP, width=6)
        self.party_max_invaders_combo.bind("<<ComboboxSelected>>", lambda _e: self.on_party_max_invaders_change())
        code_tip = (f"The code the host gave you, like {PARTY_CODE_EXAMPLE} (letters are not "
                    "case-sensitive; I, L and O count as 1, 1 and 0), or the host's address as host:port "
                    "(LAN, VPN, port forwarding). Older BBP2- / BBP1- codes work too. (BB_PARTY_CODE)")
        code_lbl, self.party_code_entry, paste_btn, _ = self._entry(
            sec, "Party code:", self.party_code_var, code_tip, width=20,
            button=("Paste", self.paste_party_code, "Pastes the party code from the clipboard."))
        self.party_port_suffix = ttk.Label(self.party_code_entry.master, textvariable=self.party_port_suffix_var,
                                           style="Hint.TLabel")
        self.party_port_suffix.pack(side="left", padx=(4, 0), before=paste_btn)
        Tooltip(self.party_port_suffix, "The party port that is added to a bare address (like 26.12.34.56). "
                                        "Type host:port to use another port.")
        host_tip = (f"Your party code for friends elsewhere, like {PARTY_CODE_EXAMPLE} (3 characters "
                    "longer without a password); they paste it with Join a party. It appears after the "
                    "game starts hosting (user\\party_code.txt). Players on your own network can use it "
                    "too: the game then finds you on the LAN.")
        host_lbl, self.party_host_code_entry, copy_btn, host_holder = self._entry(
            sec, "Internet code\n(friends elsewhere):", self.party_host_code_var, host_tip, width=20,
            button=("Copy", self.copy_party_code, "Copies the Internet code to the clipboard."))
        self.party_host_code_entry.state(["readonly"])
        new_code_btn = ttk.Button(host_holder, text="New code", style="Secondary.TButton",
                                  command=self.new_party_code, width=10)
        new_code_btn.pack(side="left", padx=(6, 0))
        Tooltip(new_code_btn, "Your party code stays the same every time you host, so friends can keep "
                              "it. New code makes a new one (the old one stops working; friends need the "
                              "new code). While the game hosts, use System > Party Settings > Party mode > New party code in "
                              "the game instead. Setting or removing a password also gives a new code "
                              "once.")
        lan_tip = (f"Your party code for players on the same network (same router), like "
                   f"{PARTY_LAN_CODE_EXAMPLE}. Use it when the "
                   "Internet code does not work at home: most routers cannot reach their own public "
                   "address.")
        lan_lbl, self.party_lan_code_entry, lan_copy_btn, _ = self._entry(
            sec, "LAN code\n(same network):", self.party_lan_code_var, lan_tip, width=20,
            button=("Copy", self.copy_lan_code, "Copies the LAN code to the clipboard."))
        self.party_lan_code_entry.state(["readonly"])
        self.party_join_row = [code_lbl, self.party_code_entry.master]
        self.party_host_row = [host_lbl, self.party_host_code_entry.master,
                               lan_lbl, self.party_lan_code_entry.master]
        self.party_status_lbl = ttk.Label(sec, textvariable=self.party_status_var, style="Hint.TLabel",
                                          wraplength=340, justify="left")
        self.party_status_lbl.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 0))
        sec.next_row += 1

        # Fields enabled in each mode: on (host or join), host only, join only
        # (the Party Rules and My Party tabs stay editable in every mode: a party can also be started
        # in the game)
        self.party_widgets_on = [name_lbl, self.party_name_entry, self.party_max_combo, auto_cb, seamless_cb,
                                 dsummon_cb, save_cb,
                                 port_lbl, self.party_port_entry, upnp_cb, rdv_cb, relay_cb, ipv6_cb, stun_lbl,
                                 self.party_stun_entry,
                                 pw_lbl, self.party_password_entry]
        self.party_widgets_host = [vpn_lbl, self.party_vpn_combo, vpn_addr_lbl, self.party_vpn_addr_entry,
                                   vpn_copy_btn, public_lbl, open_cb, self.party_public_entry,
                                   host_lbl, self.party_host_code_entry, copy_btn, new_code_btn,
                                   lan_lbl, self.party_lan_code_entry, lan_copy_btn]
        self.party_widgets_join = [code_lbl, self.party_code_entry, paste_btn]
        self.party_open_cb = open_cb
        for var in (self.party_name_var, self.party_port_var, self.party_code_var, self.party_password_var,
                    self.feat_tracing):
            var.trace_add("write", lambda *a: self.update_party_hints())
        self.party_password_var.trace_add("write", lambda *a: self.update_party_open_state())
        self.party_port_var.trace_add("write", lambda *a: self.update_vpn_address())
        self.party_code_var.trace_add("write", lambda *a: self.update_port_suffix())
        self.update_port_suffix()
        self.refresh_vpn()
        self.build_discovery_section(tab)
        self.build_vpn_lobby_section(tab)
        self.after(2000, self.party_code_tick)

    def build_party_settings_tab(self, title: str, intro: str, sections: list) -> ttk.Frame:
        """A party settings tab from its table (PARTY_RULES_TAB / MY_PARTY_TAB): the intro line, then
        each column's sections top to bottom. Every change is saved at once: a PARTY_SWITCHES /
        PARTY_INI_SWITCHES key or a combo with the party rules (save_party_rules), a PARTY_INI_FLAGS
        key on its own (save_party_flag)."""
        tab = self._tab(title)
        ttk.Label(tab, text=intro, style="Hint.TLabel", wraplength=700, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        holders = {}
        dependents = {}  # key -> the checkboxes greyed while that key's checkbox is off
        checks = {}

        def save_rules():
            self.save_settings()
            self.save_party_rules()

        def changed(key):
            self.update_party_dependents()
            if key == "chalice_glyphdb" and self.party_switch_vars[key].get():
                self.start_glyphdb_fetch()
            if key in self.party_flag_vars:
                self.save_party_flag(key)
            else:
                save_rules()

        for column, _, section_title, rows in sorted(sections, key=lambda s: (s[0], s[1])):
            holder = holders.get(column)
            if holder is None:
                holder = holders[column] = ttk.Frame(tab, style="Card.TFrame")
                holder.grid(row=1, column=column, sticky="nw", padx=(0, 16) if column == 0 else 0)
                holder.count = 0
            sec = self._section(holder, 0, section_title, row=holder.count)
            sec.grid_configure(padx=0)
            holder.count += 1
            for row in rows:
                if row[0] == "combo":
                    _, attr, label, choices, tip, width = row
                    combo = self._combo(sec, label, getattr(self, attr), choices, tip, width=width)
                    combo.bind("<<ComboboxSelected>>", lambda e: save_rules())
                    continue
                _, key, label, tip, *needs = row
                var = self.party_flag_vars.get(key) or self.party_switch_vars[key]
                cb = self._check(sec, label, var, tip, command=lambda k=key: changed(k))
                checks[key] = (cb, var)
                if needs:
                    dependents.setdefault(needs[0], []).append(cb)
        self.party_dependents = getattr(self, "party_dependents", []) + [
            (key, cb) for key, cbs in dependents.items() for cb in cbs]
        self.update_party_dependents()
        tab.party_checks = checks  # tests/test_launcher_party_tabs.py
        self.party_settings_tabs = getattr(self, "party_settings_tabs", {})
        self.party_settings_tabs[title] = tab
        return tab

    def start_glyphdb_fetch(self):
        """Noxde's community glyph list (glyphdb_refresh): only with the checkbox on, in the background, never blocking
        or failing the launcher; the log gets a count, never the list."""
        if not self.party_switch_vars["chalice_glyphdb"].get() or getattr(self, "_glyphdb_busy", False):
            return
        self._glyphdb_busy = True

        def work():
            try:
                status = glyphdb_refresh()
            except Exception as ex:  # a launcher must never fail on this
                status = f"failed ({type(ex).__name__})"
            self._glyphdb_busy = False
            try:
                self.after(0, lambda: self.log(f"Community Chalice glyphs: {status}"))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def update_party_dependents(self):
        """Greys a party checkbox whose `needs` checkbox is off (Also NPC quests, the rot cleanses ...)."""
        for key, cb in getattr(self, "party_dependents", []):
            var = self.party_flag_vars.get(key) or self.party_switch_vars[key]
            cb.state(["!disabled"] if var.get() else ["disabled"])

    def party_mode(self) -> str:
        return dict(PARTY_MODES).get(self.party_mode_var.get(), "")

    # ---- game settings in bbport.ini (the launcher keeps no copy) ----
    def update_upscaler_state(self):
        if hasattr(self, "upscaler_combo"):
            self.upscaler_combo.config(state="readonly" if self.feat_upscaler.get() else "disabled")

    def save_upscaler(self):
        """Enable upscaler + the choice: bbport.ini upscaler (off when unchecked); the choice is
        remembered for re-enabling (launcher_settings.json upscaler_choice)."""
        self.update_upscaler_state()
        self.save_game_settings("upscaler")
        self.save_settings()

    def game_settings_ini(self) -> dict:
        """Every game setting the launcher shows, as bbport.ini values."""
        values = upscaler_ini(self.feat_upscaler.get(), self.upscaler_var.get())
        values.update({key: "1" if var.get() else "0" for key, var in self.ini_flag_vars.items()})
        values.update(volumetric_ini(self.volumetric_var.get()))
        values.update(effect_patches_ini(self.enabled_patches))
        return values

    def save_game_settings(self, *keys):
        """Writes these game settings (all when none given; "effects" = the effect patches) to
        bbport.ini, keeping its other keys."""
        values = self.game_settings_ini()
        if keys:
            wanted = set(keys)
            if "effects" in wanted:
                wanted |= set(effect_patches_ini(()))
            values = {k: v for k, v in values.items() if k in wanted}
        try:
            update_ini(bbport_ini_path(), values)
        except OSError as ex:
            self.log(f"[SETTINGS] Could not save to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    @staticmethod
    def ini_stamp():
        try:
            st = bbport_ini_path().stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def refresh_game_settings(self, force=False):
        """Re-reads the game settings from bbport.ini (after the game exits; on focus when the file
        changed), so the launcher shows what was chosen in the game's menus."""
        stamp = self.ini_stamp()
        if not force and stamp == getattr(self, "_ini_stamp", None):
            return
        self._ini_stamp = stamp
        ini = read_ini(bbport_ini_path())
        enabled, label = upscaler_state(ini, self.upscaler_var.get())
        self.feat_upscaler.set(enabled)
        self.upscaler_var.set(label)
        self.update_upscaler_state()
        for _, key, default, _ in INI_FLAG_SETTINGS:
            self.ini_flag_vars[key].set(ini_flag_value(ini, key, default))
        self.update_live_fps_locks()
        self.volumetric_var.set(volumetric_label(ini))
        self.enabled_patches = ({n for n in self.enabled_patches
                                 if n not in EFFECT_PATCHES and n not in MODEL_LOD_PATCHES}
                                | effect_patches_from_ini(ini))
        self.sync_quick_patch_vars()
        self.frame_generation_var.set(frame_generation_label(ini))
        self.reflex_var.set(reflex_label(ini))
        self.anti_lag_var.set(anti_lag_label(ini))
        self.prompt_style_var.set(prompt_style_label(ini))
        self.texture_quality_var.set(texture_quality_label(ini))
        if hasattr(self, "party_vpn_combo"):
            self.party_vpn_var.set(vpn_choice_label(ini.get("party_vpn", "auto")))
            self.update_vpn_address()
        self.hdr_var.set(str(ini.get("hdr", "0")).strip() not in ("", "0"))
        self.hdr_peak_var.set(hdr_peak_label(ini))
        self.hdr_paper_var.set(hdr_paper_white_label(ini))
        for key, default in PARTY_INI_FLAGS:
            self.party_flag_vars[key].set(ini_flag_value(ini, key, default))
        for key, _, default in PARTY_INI_SWITCHES:
            self.party_switch_vars[key].set(ini_flag_value(ini, key, default))
        self.party_insight_var.set(party_insight_label(ini))
        self.party_messages_var.set(party_messages_label(ini))
        self.update_party_dependents()
        if hasattr(self, "discovery_tree"):
            self.party_discovery.set(ini_flag_value(ini, "party_discovery", True))
            self.on_discovery_toggle(save=False)
        if hasattr(self, "vpn_lobby_tree"):
            self.party_vpn_lobby.set(ini_flag_value(ini, "party_vpn_lobby", False))
        if hasattr(self, "party_open_cb"):
            self.party_open.set(ini_flag_value(ini, "party_open", False))
        if hasattr(self, "party_open_any_level_cb"):
            self.party_open_any_level.set(ini_flag_value(ini, "party_open_any_level", False))
        if hasattr(self, "party_invaders_cb"):
            self.party_invaders.set(ini_flag_value(ini, "party_invaders", False))
        if hasattr(self, "party_max_invaders_combo"):
            self.party_max_invaders_var.set(party_max_invaders_text(ini))

    def on_live_fps_toggle(self):
        """Live FPS clock: written at once (bbport.ini live_fps); the patches it replaces are locked out."""
        try:
            update_ini(bbport_ini_path(), {"live_fps": "1" if self.feat_live_fps.get() else "0"})
        except OSError as ex:
            self.log(f"[GRAPHICS] Could not save the Live FPS setting to bbport.ini: {ex}")
        self.update_live_fps_locks()

    def update_live_fps_locks(self):
        """With Live FPS on, the Performance Patch (it writes the live clock's timers) is greyed out and
        off, like the FPS++ presets in the backend (scripts/patches.py LIVE_FPS_CONFLICTS)."""
        live = bool(self.feat_live_fps.get())
        perf = getattr(self, "perf_patch_check", None)
        if live and "Performance Patch (perf increase)" in self.enabled_patches:
            self.enabled_patches.discard("Performance Patch (perf increase)")
            self.feat_perf_patch.set(False)
            msg = ("[LIVE FPS] Live FPS is on: the Performance Patch writes the same timers and is turned off "
                   "(turn Live FPS off in Graphics > Frame rate to use it again).")
            try:
                self.log(msg)
            except Exception:
                print(msg)
        if perf is not None:
            perf.configure(state="disabled" if live else "normal")

    def save_frame_generation(self):
        """The Frame generation choice: bbport.ini frame_generation / fg_backend (next start)."""
        try:
            values = frame_generation_ini(self.frame_generation_var.get())
            values["reflex"] = dict(REFLEX_CHOICES).get(self.reflex_var.get(), "auto")
            values["anti_lag"] = dict(ANTI_LAG_CHOICES).get(self.anti_lag_var.get(), "auto")
            update_ini(bbport_ini_path(), values)
        except OSError as ex:
            self.log(f"[GRAPHICS] Could not save the frame generation setting to bbport.ini: {ex}")

    def save_texture_quality(self):
        """The Texture quality choice: bbport.ini texture_quality (next start)."""
        try:
            update_ini(bbport_ini_path(),
                       {"texture_quality": dict(TEXTURE_QUALITY_CHOICES).get(self.texture_quality_var.get(), "auto")})
        except OSError as ex:
            self.log(f"[GRAPHICS] Could not save the texture quality setting to bbport.ini: {ex}")

    # ---- In-game map data (scripts/map_prepare.py) ----
    def map_prepare_args(self):
        game = resolve_game_dir(self.eboot_var.get()) if self.eboot_var.get().strip() else None
        py = Path(sys.executable)
        if py.name.lower() == "pythonw.exe" and (py.parent / "python.exe").exists():
            py = py.parent / "python.exe"
        out = Path(os.environ.get("BB_MAP_DIR") or (party_user_dir() / "map"))
        return py, game, out

    def refresh_map_status(self):
        """The Prepare the map line: ready, missing, or running."""
        if self._map_busy:
            return
        try:
            _, game, out = self.map_prepare_args()
            stamp = out / "map.stamp"
            if game is not None and stamp.is_file():
                text = "Map data ready."
            elif stamp.is_file():
                text = "Map data present."
            else:
                text = "Not prepared yet."
        except Exception:  # noqa: BLE001 - only a status line
            text = ""
        self.map_status_var.set(text)

    def on_map_toggle(self):
        """The In-game map checkbox: bbport.ini map_enabled at once; the first time on, the data is made."""
        self.save_game_settings("map_enabled")
        if self.feat_map.get():
            self.prepare_map(force=False)

    def prepare_map(self, force: bool):
        """Runs scripts/map_prepare.py (Hunter's Atlas's generator on the game's files, then the baker) in the
        background; a line of progress in the status label, the outcome in the log."""
        if self._map_busy:
            return
        py, game, out = self.map_prepare_args()
        if game is None:
            if force:
                messagebox.showinfo("Prepare the map", "Select the game folder (eboot.bin) first.")
            return
        script = APP_DIR / "scripts" / "map_prepare.py"
        if not script.is_file():
            self.log("[MAP] scripts\\map_prepare.py is missing.")
            return
        cmd = [str(py), "-I", str(script), "--game-dir", str(game), "--out-dir", str(out)]
        if force:
            cmd.append("--force")
        self._map_busy = True
        self.map_btn.configure(state="disabled")
        self.map_status_var.set("Starting...")
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        if os.environ.get("BB_MAP_PYTHON"):
            env["BB_MAP_PYTHON"] = os.environ["BB_MAP_PYTHON"]

        def work():
            code, last_error, done = -1, "", False
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", env=env, cwd=str(APP_DIR),
                                        creationflags=flags)
                for line in proc.stdout:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("stage") == "error":
                        last_error = str(msg.get("message", ""))
                    elif "progress" in msg:
                        text = f"{msg['progress']}%  {msg.get('stage', '')}"
                        self.after(0, lambda t=text: self.map_status_var.set(t))
                    if msg.get("stage") == "done":
                        done = True
                code = proc.wait()
            except OSError as ex:
                last_error = str(ex)

            def finish():
                self._map_busy = False
                self.map_btn.configure(state="normal")
                if code in (0, 3) and (done or code == 3):
                    self.log("[MAP] The map data is ready." if code == 0 else "[MAP] The map data is current.")
                else:
                    self.log(f"[MAP] The map could not be prepared: {last_error or 'exit code %d' % code}")
                self.refresh_map_status()
            self.after(0, finish)

        threading.Thread(target=work, daemon=True).start()

    def refresh_zstd_status(self):
        """The Faster loading line: converted files and size, or not converted."""
        if self._zstd_busy:
            return
        try:
            count, done, size = zstd_files_summary(zstd_files_dir(self.current_settings()))
        except Exception:  # noqa: BLE001 - only a status line
            count, done, size = 0, False, 0
        if not count:
            text = "Not converted yet."
        else:
            text = "%d files converted (%.1f GB)%s." % (count, size / 1073741824.0, "" if done else ", not finished")
        self.zstd_status_var.set(text)

    def on_zstd_toggle(self):
        self.save_settings()
        if self.feat_zstd_files.get() and not zstd_files_summary(zstd_files_dir(self.current_settings()))[0]:
            self.feat_zstd_files.set(False)
            messagebox.showinfo("Faster loading", "Convert the game files first (the button below the option).")
            self.save_settings()

    def convert_zstd_files(self):
        """Runs out/bb-zstdpack.exe convert, then verify, in the background; one line of progress in the status
        label, the outcome in the log. Turns the option on when it finished cleanly."""
        if self._zstd_busy:
            return
        game = resolve_game_dir(self.eboot_var.get()) if self.eboot_var.get().strip() else None
        if game is None:
            messagebox.showinfo("Convert game files", "Select the game folder (eboot.bin) first.")
            return
        if not ZSTDPACK.is_file():
            self.log("[ZSTD] out/bb-zstdpack.exe is missing.")
            return
        out = zstd_files_dir(self.current_settings())
        self._zstd_busy = True
        self.zstd_btn.configure(state="disabled")
        self.zstd_status_var.set("Starting...")
        self.log("[ZSTD] Converting the game files to %s" % out)

        def run(cmd):
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace", creationflags=flags)
            tail = ""
            for line in proc.stdout:  # text mode: a progress line ends with a carriage return, read as a line end
                line = line.strip()
                if not line:
                    continue
                tail = line
                if line.startswith(("Progress", "Verified")):
                    self.after(0, lambda t=line: self.zstd_status_var.set(t))
                else:
                    self.after(0, lambda t=line: self.log("[ZSTD] " + t))
            return proc.wait(), tail

        def work():
            code, tail = -1, ""
            try:
                code, tail = run([str(ZSTDPACK), "convert", "--game", str(game), "--out", str(out)])
                if code == 0:
                    code, tail = run([str(ZSTDPACK), "verify", "--game", str(game), "--out", str(out)])
            except OSError as ex:
                tail = str(ex)

            def finish():
                self._zstd_busy = False
                self.zstd_btn.configure(state="normal")
                if code == 0:
                    self.feat_zstd_files.set(True)
                    self.save_settings()
                    self.log("[ZSTD] The game files are converted and verified; faster loading is on (restart the game).")
                elif code == 3:
                    self.log("[ZSTD] Not enough free space for the converted files: " + tail)
                    messagebox.showinfo("Convert game files", "Not enough free space in %s." % (out.anchor or out))
                else:
                    self.log("[ZSTD] The conversion did not finish: %s (exit code %d). Start it again to continue."
                             % (tail, code))
                self.refresh_zstd_status()
            self.after(0, finish)

        threading.Thread(target=work, daemon=True).start()

    def save_prompt_style(self):
        """The Button prompts choice: bbport.ini prompt_style (a running game picks it up within a
        second)."""
        try:
            update_ini(bbport_ini_path(),
                       {"prompt_style": dict(PROMPT_STYLE_CHOICES).get(self.prompt_style_var.get(), "auto")})
        except OSError as ex:
            self.log(f"[INPUT] Could not save the button prompts setting to bbport.ini: {ex}")

    def save_hdr(self):
        """The HDR options: bbport.ini hdr / hdr_peak_nits / hdr_paper_white (next start)."""
        try:
            update_ini(bbport_ini_path(), hdr_ini(self.hdr_var.get(), self.hdr_peak_var.get(),
                                                  self.hdr_paper_var.get()))
        except OSError as ex:
            self.log(f"[GRAPHICS] Could not save the HDR setting to bbport.ini: {ex}")

    def save_party_flag(self, key: str):
        """A Party Rules / My Party checkbox that is one bbport.ini key (PARTY_INI_FLAGS): written at
        once (the game's menus show the same key; a running game reads it at its next start, some
        live)."""
        try:
            update_ini(bbport_ini_path(), {key: "1" if self.party_flag_vars[key].get() else "0"})
        except OSError as ex:
            self.log(f"[PARTY] Could not save {key} to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    def save_party_rules(self):
        """The Party Rules / My Party switches and the Insight combo: bbport.ini (the game's System >
        Party rules / My party pages show the same keys; a running game reads them at its next start)."""
        try:
            update_ini(bbport_ini_path(), party_rules_ini({k: v.get() for k, v in self.party_switch_vars.items()},
                                                          self.party_insight_var.get(),
                                                          self.party_messages_var.get()))
        except OSError as ex:
            self.log(f"[PARTY] Could not save the party rules to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    def on_party_change(self):
        self.update_party_state()
        if hasattr(self, "discovery_warn_var"):
            self.update_discovery_warning()
        if hasattr(self, "party_vpn_combo"):
            self.update_vpn_address()
        self.save_settings()

    def on_party_open_toggle(self):
        try:
            update_ini(bbport_ini_path(), {"party_open": "1" if self.party_open.get() else "0"})
        except OSError as ex:
            self.log(f"[PARTY] Could not save party_open to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    def on_party_max_invaders_change(self):
        value = self.party_max_invaders_var.get()
        try:
            update_ini(bbport_ini_path(), {"party_max_invaders": value if value in PARTY_MAX_INVADERS_CHOICES else "1"})
        except OSError as ex:
            self.log(f"[PARTY] Could not save party_max_invaders to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    def on_party_large_toggle(self):
        """0.8.0 (CL-10e56b): Max players offers 5 only with Large parties on; turning it off drops a 5 back to 4."""
        large = self.party_large.get()
        self.party_max_combo.configure(values=PARTY_MAX_CHOICES_LARGE if large else PARTY_MAX_CHOICES)
        if not large and self.party_max_var.get() in ("5", "6"):
            self.party_max_var.set("4")

    def on_party_open_any_level_toggle(self):
        try:
            update_ini(bbport_ini_path(), {"party_open_any_level": "1" if self.party_open_any_level.get() else "0"})
        except OSError as ex:
            self.log(f"[PARTY] Could not save party_open_any_level to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    def on_party_invaders_toggle(self):
        try:
            update_ini(bbport_ini_path(), {"party_invaders": "1" if self.party_invaders.get() else "0"})
        except OSError as ex:
            self.log(f"[PARTY] Could not save party_invaders to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()

    def update_party_open_state(self):
        """The Open party checkbox needs hosting and no password (a password decides who joins)."""
        if hasattr(self, "party_open_cb"):
            ok = party_open_available(self.party_mode(), self.party_password_var.get())
            self.party_open_cb.state(["!disabled"] if ok else ["disabled"])

    def update_party_state(self):
        mode = self.party_mode()
        for widgets, enabled in ((self.party_widgets_on, bool(mode)),
                                 (self.party_widgets_host, mode == "host"),
                                 (self.party_widgets_join, mode == "join")):
            for w in widgets:
                w.state(["!disabled"] if enabled else ["disabled"])
        self.update_party_open_state()
        # One code row at a time: the host's own code, or the code to join with
        show, hide = (self.party_host_row, self.party_join_row) if mode == "host" else \
                     (self.party_join_row, self.party_host_row)
        for w in hide:
            w.grid_remove()
        for w in show:
            w.grid()
        if mode == "host":
            self.refresh_party_code()
        self.update_party_hints()

    def party_problems(self) -> list:
        """What keeps the party settings from working (empty when the party is off or fine)."""
        mode = self.party_mode()
        if not mode:
            return []
        problems = []
        if not party_name_ok(self.party_name_var.get().strip()):
            problems.append("Your name: 1-16 letters, digits, _ or - (no spaces).")
        if party_port(self.party_port_var.get()) is None:
            problems.append("Port: a number from 1024 to 65535.")
        if mode == "join" and self._vpn_join_addr:
            if self._vpn_join_needs_password and not self.party_password_var.get():
                problems.append("Enter the game's password.")
        elif mode == "join":
            problem = party_code_problem(self.party_code_var.get())
            if problem:
                problems.append(f"Party code: {problem}.")
            else:
                pw_problem = party_password_problem(self.party_code_var.get(), self.party_password_var.get())
                if pw_problem:
                    problems.append(f"{pw_problem}: enter the host's password under Password.")
        return problems

    def update_party_hints(self):
        mode = self.party_mode()
        problems = self.party_problems()
        if not mode:
            text = "Party is off: the game runs single-player, as without this tab."
        elif problems:
            text = "✗ " + " ".join(problems)
        elif mode == "host":
            text = ("Give a code to your friends: Internet code for friends elsewhere, LAN code "
                    "for players on your network."
                    if self.party_host_code_var.get() or self.party_lan_code_var.get() else
                    f"The codes (like {PARTY_CODE_EXAMPLE}) appear here after the game starts hosting.")
        else:
            text = "✓ Party code OK. Start the game after the host's game is running."
        warning = party_tracing_warning(mode, self.feat_tracing.get())
        if warning and not problems:
            text += "\n⚠ " + warning
        self.party_status_var.set(text)
        self.party_status_lbl.config(foreground="#d06060" if problems else "#888888")

    def refresh_party_code(self):
        internet, lan = read_party_codes()
        changed = False
        if internet != self.party_host_code_var.get():
            self.party_host_code_var.set(internet)
            changed = True
            if internet and self.party_mode() == "host":
                self.log(f"[PARTY] Internet code (friends elsewhere): {internet}")
        if lan != self.party_lan_code_var.get():
            self.party_lan_code_var.set(lan)
            changed = True
            if lan and self.party_mode() == "host":
                self.log(f"[PARTY] LAN code (same network): {lan}")
        if changed:
            self.update_party_hints()

    def party_code_tick(self):
        if self.party_mode() == "host":
            self.refresh_party_code()
        self.after(2000, self.party_code_tick)

    def copy_party_code(self, lan: bool = False):
        self.refresh_party_code()
        code = (self.party_lan_code_var if lan else self.party_host_code_var).get()
        what = "LAN code" if lan else "Internet code"
        if not code:
            messagebox.showinfo(f"No {what} yet", f"The {what} appears after the game starts hosting "
                                f"(it writes {party_user_dir() / 'party_code.txt'}).")
            return
        self.clipboard_clear()
        self.clipboard_append(code)
        self.log(f"[PARTY] {what} copied to the clipboard.")

    # ---- host over a VPN (0.7.5) ----
    def refresh_vpn(self):
        """Looks for the VPN adapters in a thread (PowerShell, about a second), then updates the row."""
        box = []

        def work():
            box.append(detect_vpn_adapters())  # tkinter is touched by the main thread only

        def poll():
            if box:
                self.on_vpn_adapters(box[0])
            else:
                self.after(300, poll)
        threading.Thread(target=work, daemon=True).start()
        self.after(300, poll)

    def build_discovery_section(self, tab):
        """The Join page's live list of parties announced on the VPN / LAN (and Tailscale peers)."""
        sec = self._section(tab, 0, "Parties found (VPN / LAN)", row=1)
        for w in tab.grid_slaves(row=0, column=1):  # Connection spans both rows: the list sits under Party, not under it
            w.grid_configure(rowspan=2)
        self._check(sec, "Party discovery", self.party_discovery,
                    "Hosting: the game announces your party (name, level, players, area, whether it has a "
                    "password, build; never the password) by broadcast on your VPN (Radmin, Hamachi, "
                    "ZeroTier) and LAN adapters only, never the Internet. Joining: this list shows the "
                    "parties heard; Tailscale passes no broadcasts, so its peers come from the tailscale "
                    "command when it is installed. Default: on (bbport.ini party_discovery; in the game: "
                    "System > Party Settings > My party: Look & notices).", command=self.on_discovery_toggle)
        cols = ("name", "level", "players", "area", "password", "build")
        heads = {"name": "Host", "level": "Lvl", "players": "Slots", "area": "Area", "password": "Pass",
                 "build": "Build"}
        widths = {"name": 76, "level": 36, "players": 44, "area": 84, "password": 40, "build": 56}
        holder = ttk.Frame(sec, style="Card.TFrame")
        holder.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        self.discovery_tree = ttk.Treeview(holder, columns=cols, show="headings", height=4, selectmode="browse")
        for c in cols:
            self.discovery_tree.heading(c, text=heads[c])
            self.discovery_tree.column(c, width=widths[c], stretch=False, anchor="w")
        self.discovery_tree.tag_configure("mismatch", foreground="#6c6c6c")
        self.discovery_tree.pack(side="left")
        self.discovery_tree.bind("<Double-1>", lambda e: self.join_found_party())
        self.discovery_tree.bind("<<TreeviewSelect>>", lambda e: self.show_where(self.discovery_tree, self.discovery_rows,
                                                                                    self.discovery_where_var, self.discovery_invade_btn))
        row = ttk.Frame(sec, style="Card.TFrame")
        row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        self.discovery_join_btn = ttk.Button(row, text="Join selected", style="Secondary.TButton",
                                             command=self.join_found_party)
        self.discovery_join_btn.pack(side="left")
        Tooltip(self.discovery_join_btn, "Fills the party address of the selected host (and asks for its "
                                         "password if it has one), then starts the game as a guest. Greyed "
                                         "rows run another bbport version.")
        self.discovery_invade_btn = ttk.Button(row, text="Invade", style="Secondary.TButton", state="disabled",
                                               command=self.invade_found_party)
        self.discovery_invade_btn.pack(side="left", padx=(6, 0))
        Tooltip(self.discovery_invade_btn, INVADE_TOOLTIP)
        self.discovery_info_var = tk.StringVar(value="")
        ttk.Label(row, textvariable=self.discovery_info_var, style="Hint.TLabel").pack(side="left", padx=(8, 0))
        ttk.Label(sec, textvariable=self.discovery_where_var, style="Hint.TLabel", wraplength=330, justify="left").grid(
            row=sec.next_row, column=0, columnspan=2, sticky="w")
        sec.next_row += 1
        warn = ttk.Label(sec, textvariable=self.discovery_warn_var, style="Hint.TLabel", wraplength=330,
                         justify="left", foreground="#d98c1f")
        warn.grid(row=sec.next_row, column=0, columnspan=2, sticky="w")
        sec.next_row += 1
        self.party_password_var.trace_add("write", lambda *a: self.update_discovery_warning())
        self.on_discovery_toggle(save=False)
        self.after(1000, self.discovery_tick)

    def build_vpn_lobby_section(self, tab):
        """The Join page's 'Nightwatch VPN games' list: the lobby on the VPN server (never shows an address)."""
        sec = self._section(tab, 0, "Nightwatch VPN games", row=2)
        for w in tab.grid_slaves(row=0, column=1):
            w.grid_configure(rowspan=3)
        self._check(sec, "Nightwatch VPN lobby", self.party_vpn_lobby,
                    "Off by default. On the Nightwatch VPN (your 10.8.0.x address), hosting with a password "
                    "shows your character name, slots and version to the other VPN players, and this list shows "
                    "theirs. Nobody sees an address, a password or an account name. Needs the VPN connected "
                    "(bbport.ini party_vpn_lobby; in the game: System > Party Settings > Party access).",
                    command=self.on_vpn_lobby_toggle)
        cols = ("name", "players", "area", "password", "build")
        heads = {"name": "Hunter", "players": "Slots", "area": "Area", "password": "Pass", "build": "Build"}
        widths = {"name": 84, "players": 40, "area": 110, "password": 36, "build": 54}
        holder = ttk.Frame(sec, style="Card.TFrame")
        holder.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        self.vpn_lobby_tree = ttk.Treeview(holder, columns=cols, show="headings", height=4, selectmode="browse")
        for c in cols:
            self.vpn_lobby_tree.heading(c, text=heads[c])
            self.vpn_lobby_tree.column(c, width=widths[c], stretch=False, anchor="w")
        self.vpn_lobby_tree.tag_configure("mismatch", foreground="#6c6c6c")
        self.vpn_lobby_tree.pack(side="left")
        self.vpn_lobby_tree.bind("<Double-1>", lambda e: self.join_vpn_lobby_game())
        self.vpn_lobby_tree.bind("<<TreeviewSelect>>", lambda e: self.show_where(self.vpn_lobby_tree, self.vpn_lobby_rows,
                                                                                    self.vpn_lobby_where_var, self.vpn_lobby_invade_btn))
        row = ttk.Frame(sec, style="Card.TFrame")
        row.grid(row=sec.next_row, column=0, columnspan=2, sticky="w", pady=(2, 2))
        sec.next_row += 1
        self.vpn_lobby_join_btn = ttk.Button(row, text="Join", style="Secondary.TButton",
                                             command=self.join_vpn_lobby_game)
        self.vpn_lobby_join_btn.pack(side="left")
        Tooltip(self.vpn_lobby_join_btn, "Asks for the host's password (not for an open game), then starts the game as a guest. "
                                         "Greyed rows run another bbport version.")
        self.vpn_lobby_invade_btn = ttk.Button(row, text="Invade", style="Secondary.TButton", state="disabled",
                                               command=self.invade_vpn_lobby_game)
        self.vpn_lobby_invade_btn.pack(side="left", padx=(6, 0))
        Tooltip(self.vpn_lobby_invade_btn, INVADE_TOOLTIP)
        ttk.Label(row, textvariable=self.vpn_lobby_info_var, style="Hint.TLabel").pack(side="left", padx=(8, 0))
        ttk.Label(sec, textvariable=self.vpn_lobby_where_var, style="Hint.TLabel", wraplength=330, justify="left").grid(
            row=sec.next_row, column=0, columnspan=2, sticky="w")
        sec.next_row += 1
        self.after(1000, self.vpn_lobby_tick)

    def show_where(self, tree, rows: dict, var, invade_btn):
        """The selected row's 'Currently in: ...' line, and the Invade button only for a host that allows invaders."""
        sel = tree.selection()
        row = rows.get(sel[0]) if sel else None
        var.set(row.get("where", "") if row else "")
        try:
            invade_btn.config(state="normal" if row and row.get("invadable") and row.get("ok") else "disabled")
        except tk.TclError:
            pass

    def invade_vpn_lobby_game(self):
        """Invade the selected lobby game: no password (an invader never sends one), the game starts as an invader."""
        sel = self.vpn_lobby_tree.selection()
        row = self.vpn_lobby_rows.get(sel[0]) if sel else None
        if not row or not row.get("invadable"):
            messagebox.showinfo("Invade", "Select a game that allows invaders first.")
            return
        if not messagebox.askyesno("Invade", INVADE_CONFIRM.format(name=row["name"])):
            return
        before = (self.party_mode_var.get(), self.party_password_var.get(), self.party_code_var.get())
        self._adopt_env = dict(row.get("adopt") or {})
        self._vpn_join_addr = row["address"]
        self._vpn_join_needs_password = False
        self._invade_launch = True
        self.party_mode_var.set(PARTY_MODES[2][0])
        self.party_code_var.set("")
        self.party_password_var.set("")
        try:
            self.update_party_state()
            self.launch_game()
        finally:
            self._invade_launch = False
            self._adopt_env = {}
            self._vpn_join_addr = ""
            self._vpn_join_needs_password = True
            self.party_mode_var.set(before[0])
            self.party_password_var.set(before[1])
            self.party_code_var.set(before[2])
            self.update_party_state()

    def invade_found_party(self):
        """Invade the selected party of the VPN / LAN list (no password asked)."""
        sel = self.discovery_tree.selection()
        row = self.discovery_rows.get(sel[0]) if sel else None
        if not row or not row.get("invadable"):
            messagebox.showinfo("Invade", "Select a party that allows invaders first.")
            return
        if not messagebox.askyesno("Invade", INVADE_CONFIRM.format(name=row["name"])):
            return
        self.party_mode_var.set(PARTY_MODES[2][0])
        self.party_code_var.set(row["address"])
        self.party_password_var.set("")
        self.on_party_change()
        self._adopt_env = dict(row.get("adopt") or {})
        self._invade_launch = True
        try:
            self.launch_game()
        finally:
            self._invade_launch = False
            self._adopt_env = {}

    def on_vpn_lobby_toggle(self):
        try:
            update_ini(bbport_ini_path(), {"party_vpn_lobby": "1" if self.party_vpn_lobby.get() else "0"})
        except OSError as ex:
            self.log(f"[PARTY] Could not save party_vpn_lobby to bbport.ini: {ex}")
        self._ini_stamp = self.ini_stamp()
        if not self.party_vpn_lobby.get():
            self.vpn_lobby_entries = []

    def vpn_lobby_own_ip(self) -> str:
        ips = set(discovery_own_ips())
        ips.update(a.get("ip", "") for a in self.vpn_adapters)
        return lobby_tunnel_ip(sorted(ips))

    def refresh_vpn_lobby(self):
        """Ask the lobby (in a thread). The test override skips the 10.8.0.x address requirement."""
        if self._vpn_lobby_busy:
            return
        target, test = lobby_target()
        own = "127.0.0.1" if test else self.vpn_lobby_own_ip()
        if not own:
            self.vpn_lobby_entries = None
            return
        self._vpn_lobby_busy = True

        def work():
            try:
                self.vpn_lobby_entries = lobby_fetch(target, own)
            finally:
                self._vpn_lobby_busy = False
        threading.Thread(target=work, daemon=True).start()

    def vpn_lobby_tick(self):
        try:
            on = self.party_vpn_lobby.get()
            if on:
                self._lobby_clock = getattr(self, "_lobby_clock", 0) + 1
                if self._lobby_clock % int(LOBBY_POLL_S) == 1:
                    self.refresh_vpn_lobby()
                rows = lobby_rows(self.vpn_lobby_entries or [], PORT_VERSION, self.party_hide_bad_names.get())
            else:
                rows = []
            self.show_vpn_lobby_rows(rows, on)
        finally:
            self.after(1000, self.vpn_lobby_tick)

    def show_vpn_lobby_rows(self, rows: list, on: bool):
        tree = self.vpn_lobby_tree
        selected = tree.selection()
        want = {r["iid"]: r for r in rows}
        for iid in list(tree.get_children()):
            if iid not in want:
                tree.delete(iid)
        for idx, r in enumerate(rows):
            values = (r["name"], r["players"], r.get("area", "-"), r["password"], r["build"].split(" ")[0])
            tags = () if r["ok"] else ("mismatch",)
            if r["iid"] in tree.get_children():
                tree.item(r["iid"], values=values, tags=tags)
            else:
                tree.insert("", idx, iid=r["iid"], values=values, tags=tags)
        self.vpn_lobby_rows = want
        if selected and selected[0] in want:
            tree.selection_set(selected[0])
        self.show_where(tree, want, self.vpn_lobby_where_var, self.vpn_lobby_invade_btn)
        if not on:
            self.vpn_lobby_info_var.set("Off.")
        elif self.vpn_lobby_entries is None:
            self.vpn_lobby_info_var.set("Connect to the Nightwatch VPN first.")
        else:
            self.vpn_lobby_info_var.set("" if rows else "No games yet.")

    def join_vpn_lobby_game(self):
        sel = self.vpn_lobby_tree.selection()
        row = self.vpn_lobby_rows.get(sel[0]) if sel else None
        if not row:
            messagebox.showinfo("Join a game", "Select a game in the list first.")
            return
        if not row["ok"] and not messagebox.askyesno(
                "Other version", f"{row['name']} runs {row['build']}, you run {PORT_VERSION}. The game will "
                                 "refuse to join. Try anyway?"):
            return
        password = ""
        if row["password_set"]:  # an open game (no password) is joined by its address alone
            from tkinter import simpledialog
            password = simpledialog.askstring("Password", f"Password of {row['name']}'s game:", show="*", parent=self)
            if not password:
                return
        before = (self.party_mode_var.get(), self.party_password_var.get(), self.party_code_var.get())
        self._adopt_env = dict(row.get("adopt") or {})  # the lobby's slots (Max players), this launch only
        self._vpn_join_addr = row["address"]       # for the launch only; not shown, not saved
        self._vpn_join_needs_password = bool(row["password_set"])
        self.party_mode_var.set(PARTY_MODES[2][0])
        self.party_code_var.set("")
        self.party_password_var.set(password)
        try:
            self.update_party_state()
            self.launch_game()
        finally:
            self._adopt_env = {}
            self._vpn_join_addr = ""
            self._vpn_join_needs_password = True
            self.party_mode_var.set(before[0])
            self.party_password_var.set(before[1])
            self.party_code_var.set(before[2])
            self.update_party_state()

    def on_discovery_toggle(self, save: bool = True):
        if save:
            try:
                update_ini(bbport_ini_path(), {"party_discovery": "1" if self.party_discovery.get() else "0"})
            except OSError as ex:
                self.log(f"[PARTY] Could not save party_discovery to bbport.ini: {ex}")
            self._ini_stamp = self.ini_stamp()
        if self.party_discovery.get():
            if self.discovery_listener is None:
                self.discovery_listener = DiscoveryListener(self.discovery_book)
                self.discovery_listener.start()
        elif self.discovery_listener is not None:
            self.discovery_listener.stop()
            self.discovery_listener = None
        self.update_discovery_warning()

    def update_discovery_warning(self):
        adapter = self.current_vpn()
        label = vpn_adapter_label(adapter) if adapter else ""
        text = discovery_open_network_warning(self.party_mode(), self.party_password_var.get(), label)
        self.discovery_warn_var.set(text if self.party_discovery.get() else "")

    def refresh_tailscale_peers(self):
        """Tailscale peers (the CLI, in a thread) when a Tailscale adapter is up; nothing otherwise."""
        if not any(vpn_kind(a["name"], a["ip"]) == "Tailscale" for a in self.vpn_adapters):
            self.discovery_peers = []
            return
        if getattr(self, "_peers_busy", False):
            return
        self._peers_busy = True

        def work():
            peers = tailscale_peers()
            self.discovery_peers = peers
            self._peers_busy = False
        threading.Thread(target=work, daemon=True).start()

    def discovery_tick(self):
        """Once a second: the list from what was heard; Tailscale peers every 15 s."""
        import time
        try:
            if self.party_discovery.get():
                self._peer_clock = getattr(self, "_peer_clock", 0) + 1
                if self._peer_clock % 15 == 1:
                    self.refresh_tailscale_peers()
                rows = discovery_rows(self.discovery_book.snapshot(time.monotonic()), self.discovery_peers,
                                      PORT_VERSION, self.party_hide_bad_names.get())
            else:
                rows = []
            self.show_discovery_rows(rows)
        finally:
            self.after(1000, self.discovery_tick)

    def show_discovery_rows(self, rows: list):
        tree = self.discovery_tree
        selected = tree.selection()
        want = {r["iid"]: r for r in rows}
        for iid in list(tree.get_children()):
            if iid not in want:
                tree.delete(iid)
        for idx, r in enumerate(rows):
            values = (r["name"], r["level"], r["players"], r["area"], r["password"], r["build"].split(" ")[0])
            tags = () if r["ok"] else ("mismatch",)
            if r["iid"] in tree.get_children():
                tree.item(r["iid"], values=values, tags=tags)
            else:
                tree.insert("", idx, iid=r["iid"], values=values, tags=tags)
        self.discovery_rows = want
        if selected and selected[0] in want:
            tree.selection_set(selected[0])
        self.show_where(tree, want, self.discovery_where_var, self.discovery_invade_btn)
        err = self.discovery_listener.error if self.discovery_listener else ""
        if not self.party_discovery.get():
            self.discovery_info_var.set("Discovery is off.")
        elif err:
            self.discovery_info_var.set("Cannot listen for parties: " + err)
        else:
            self.discovery_info_var.set("" if rows else "Listening... no party found yet.")

    def join_found_party(self):
        sel = self.discovery_tree.selection()
        row = self.discovery_rows.get(sel[0]) if sel else None
        if not row:
            messagebox.showinfo("Join a party", "Select a party in the list first.")
            return
        if not row["ok"] and not messagebox.askyesno(
                "Other version", f"{row['name']} runs {row['build']}, you run {PORT_VERSION}. The game will "
                                 "refuse to join. Try anyway?"):
            return
        password = ""
        if row["password_set"] or row["password_set"] is None:
            from tkinter import simpledialog
            password = simpledialog.askstring(
                "Password", f"{row['name']} party" + (" has a password." if row["password_set"] else
                                                        " (Tailscale peer): password, if it has one."),
                show="*", parent=self) or ""
            if row["password_set"] and not password:
                return
        self.party_mode_var.set(PARTY_MODES[2][0])
        self.party_code_var.set(row["address"])
        self.party_password_var.set(password)
        self.on_party_change()
        self._adopt_env = dict(row.get("adopt") or {})  # the host's announced options, this launch only
        try:
            self.launch_game()
        finally:
            self._adopt_env = {}

    def on_vpn_adapters(self, adapters: list):
        self.vpn_adapters = adapters
        names = ["Auto", "Off"] + [a["name"].split(" / ")[0] for a in adapters
                                   if vpn_kind(a["name"], a["ip"]) and vpn_usable_ip(a["ip"])]
        current = self.party_vpn_var.get()
        if current not in names:
            names.append(current)
        self.party_vpn_combo.config(values=names)
        self.update_vpn_address()
        if hasattr(self, "discovery_warn_var"):
            self.update_discovery_warning()

    def current_vpn(self):
        return select_vpn_adapter(self.vpn_adapters, vpn_choice_pref(self.party_vpn_var.get()))

    def update_vpn_address(self):
        """The VPN row: 'Hosting over Radmin VPN: 26.x.y.z' and the address to copy."""
        pref = vpn_choice_pref(self.party_vpn_var.get())
        adapter = self.current_vpn()
        if adapter:
            self.party_vpn_addr_var.set(host_address_text(adapter["ip"], self.party_port_var.get()))
            verb = "Hosting over" if self.party_mode() == "host" else "Hosting would use"
            info = f"{verb} {vpn_adapter_label(adapter)}: {adapter['ip']}"
            others = select_vpn_secondaries(self.vpn_adapters, pref, adapter)
            if others:  # NW-04fab46: two VPNs up: say so, friends on the other join at its own address
                port = self.party_port_var.get()
                info += ("\nTwo VPNs are up. Friends on " + ", ".join(
                    f"{o['label']} join at {host_address_text(o['ip'], port)}" for o in others) + ".")
            self.party_vpn_info_var.set(info)
        else:
            self.party_vpn_addr_var.set("")
            offline = [vpn_adapter_label(a) for a in self.vpn_adapters
                       if vpn_usable_ip(a.get("ip", "")) and vpn_adapter_offline(a, pref)
                       and (pref == "auto" or pref.lower() in a.get("name", "").lower())]
            self.party_vpn_info_var.set(
                "Not hosting over a VPN (off)." if pref == "off" else
                f"{', '.join(offline)} installed but offline (connect it in its app): the usual address is used."
                if offline else
                "No VPN adapter is up (Radmin VPN, Hamachi, ZeroTier, Tailscale): the usual address is used."
                if pref == "auto" else f"No adapter named '{pref}' is up: the usual address is used.")

    def on_vpn_change(self):
        if hasattr(self, "discovery_warn_var"):
            self.update_discovery_warning()
        try:
            update_ini(bbport_ini_path(), {"party_vpn": vpn_choice_pref(self.party_vpn_var.get())})
        except OSError as ex:
            self.log(f"[PARTY] Could not save the VPN setting to bbport.ini: {ex}")
        self.update_vpn_address()

    def copy_vpn_address(self):
        text = self.party_vpn_addr_var.get()
        if not text:
            messagebox.showinfo("No VPN address", self.party_vpn_info_var.get())
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.log(f"[PARTY] VPN address {text} copied to the clipboard.")

    def update_port_suffix(self):
        """The join box's fixed ':port' suffix, shown while the text is a bare address."""
        bare = is_bare_address(self.party_code_var.get())
        self.party_port_suffix_var.set(f":{PARTY_DEFAULT_PORT}" if bare else "")

    def copy_lan_code(self):
        self.copy_party_code(lan=True)

    def new_party_code(self):
        """The Party tab's New code: the next hosting start makes a new party code."""
        if (self.proc is not None and self.proc.poll() is None) or running_instances():
            messagebox.showinfo(
                "New party code",
                "The game is running. To change the code while hosting, use System > Party Settings > Party > "
                "New party code in the game: the old code stops working at once.")
            return
        if not messagebox.askyesno(
                "New party code",
                "Make a new party code?\n\nThe old code stops working: friends who saved it need the "
                "new one. The new code appears when the game starts hosting.\n\n(Setting or removing "
                "a password also gives a new code, once.)"):
            return
        changed = revoke_party_code(party_user_dir())
        self.party_host_code_var.set("")
        self.party_lan_code_var.set("")
        self.update_party_hints()
        self.log("[PARTY] New party code: the next hosting start makes a new code (old one forgotten"
                 + (": " + ", ".join(changed) if changed else ": there was none yet") + ").")

    def paste_party_code(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            return
        text = " ".join(str(text).split())  # one line, no surrounding spaces
        if text:
            self.party_code_var.set(with_party_port(text))  # a bare IP from a VPN app gets the port
            self.save_settings()

    def show_party_help(self):
        """How to host / join, in a small window; opens docs\\PARTY.md on request."""
        dlg = tk.Toplevel(self)
        dlg.title("Party help")
        dlg.geometry("620x600")
        dlg.minsize(480, 400)
        dlg.transient(self)
        dlg.configure(bg="#1a1a1a")
        frame = ttk.Frame(dlg, style="Card.TFrame", padding=12)
        frame.pack(fill="both", expand=True, padx=10, pady=(10, 6))
        text = tk.Text(frame, bg="#252526", fg="#e0e0e0", relief="flat", wrap="word",
                       font=("Segoe UI", 10), padx=4, pady=4)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", PARTY_HELP)
        text.configure(state="disabled")
        bar = ttk.Frame(dlg, style="Card.TFrame", padding=10)
        bar.pack(fill="x", padx=10, pady=(0, 10))
        if PARTY_GUIDE.is_file():
            guide_btn = ttk.Button(bar, text="Open full guide (PARTY.md)", style="Secondary.TButton",
                                   command=lambda: self.open_party_guide())
            guide_btn.pack(side="left", ipady=4)
            Tooltip(guide_btn, f"Opens {PARTY_GUIDE} in your text editor: ports, firewall, what is "
                               "shared, saves and backups, crash recovery, 4 players, troubleshooting.")
        fw_btn = ttk.Button(bar, text="Fix firewall issues", style="Secondary.TButton",
                            command=lambda: self.fix_firewall_issues(dlg))
        fw_btn.pack(side="left", padx=(8, 0), ipady=4)
        Tooltip(fw_btn, "Asks for administrator rights once, removes the Windows Firewall block rules for the game "
                        "(saved when the firewall prompt was cancelled) and allows the game on the party port "
                        "(UDP and TCP, Private and Public). Shows what it removed and added.")
        ttk.Button(bar, text="Close", style="Secondary.TButton", command=dlg.destroy).pack(side="right", ipady=4)

    def fix_firewall_issues(self, parent=None):
        exe = APP_DIR / "out" / "bbport.exe"
        port = party_port(self.party_port_var.get()) or PARTY_DEFAULT_PORT
        if not messagebox.askokcancel("Fix firewall issues",
                                      f"This removes Windows Firewall block rules for\n{exe}\nand allows it on port {port} "
                                      "(UDP and TCP).\n\nWindows will ask for administrator rights once.", parent=parent):
            return
        report = run_firewall_fix(exe, port)
        self.log("[FIREWALL] " + report.replace("\n", "; "))
        messagebox.showinfo("Fix firewall issues", report, parent=parent)

    def open_party_guide(self):
        try:
            os.startfile(str(PARTY_GUIDE))  # type: ignore[attr-defined]
        except (OSError, AttributeError) as ex:
            messagebox.showinfo("Party guide", f"Open this file in a text editor:\n{PARTY_GUIDE}\n\n({ex})")

    def copy_solo_save_to_party(self, ask=True) -> bool:
        """Explicit copy of the single-player save into the party save folder (party_saves.py)."""
        if self.proc is not None:
            messagebox.showwarning("Game running", "Close the game before copying saves.")
            return False
        try:
            ps = party_saves_module()
        except ImportError as ex:
            messagebox.showerror("Party save", f"scripts\\party_saves.py is missing:\n{ex}")
            return False
        user = party_user_dir()
        if not ps.has_saves(user / ps.SOLO):
            messagebox.showinfo("Party save", f"There is no single-player save to copy in:\n{user / ps.SOLO}")
            return False
        replace = ps.has_saves(user / ps.PARTY)
        if replace and not messagebox.askyesno(
                "Replace the party save?",
                f"{user / ps.PARTY} already has a party save.\n\nReplace it with a copy of your "
                f"single-player save? The current party save is first backed up to "
                f"{user / ps.BACKUPS / ps.PARTY}."):
            return False
        if ask and not replace and not messagebox.askokcancel(
                "Copy single-player save",
                f"Copy {user / ps.SOLO} to {user / ps.PARTY}?\n\nYour single-player save is only read."):
            return False
        try:
            backup = ps.copy_solo_to_party(user, replace=replace)
        except (OSError, ValueError) as ex:
            messagebox.showerror("Party save", f"The copy failed; nothing was changed:\n{ex}")
            return False
        self.log(f"[PARTY] Copied {user / ps.SOLO} to {user / ps.PARTY}"
                 + (f" (the old party save is in {backup})" if backup else ""))
        return True

    def start_update_check(self):
        """Background check for a newer release (scripts/update_check.py); never blocks or fails."""
        if not self.check_updates.get():
            return
        self._update_result = []

        def work():
            try:
                scripts_dir = str(APP_DIR / "scripts")
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                import update_check
                self._update_result.append(update_check.check(PORT_VERSION, UPDATE_CACHE_FILE))
            except Exception:
                self._update_result.append(None)
        threading.Thread(target=work, daemon=True).start()
        self.after(500, lambda: self.poll_update_check(20))

    def poll_update_check(self, tries):
        if not self._update_result:
            if tries > 0:
                self.after(500, lambda: self.poll_update_check(tries - 1))
            return
        notice = self._update_result[0]
        if notice is None:
            return
        import webbrowser
        self.update_label.config(text=f"{notice.text} (download: {notice.url})")
        self.update_label.bind("<Button-1>", lambda _e: webbrowser.open(notice.url))
        self.update_label.pack(anchor="w", pady=(0, 6), after=self._update_anchor)
        self.log(f"[UPDATE] {notice.text}: {notice.url}")

    def copy_party_character_to_offline(self):
        """Pick a party character and a single-player slot; scripts/party_offline.py copies it cleaned."""
        if self.proc is not None or running_instances():
            messagebox.showwarning("Game running", "Close the game before copying saves.")
            return
        try:
            se = save_editor_module()
            po = party_offline_module()
        except ImportError as ex:
            messagebox.showerror("Copy party character", f"A launcher script is missing:\n{ex}")
            return
        user = party_user_dir()
        rows = [r for r in se.list_saves(user) if r["kind"] == "party"]
        if not rows:
            messagebox.showinfo("Copy party character", f"There is no party character in:\n{user / po.PARTY}")
            return
        solo = {r["slot"]: r for r in se.list_saves(user) if r["kind"] == "solo"}
        win = tk.Toplevel(self)
        win.title("Copy party character to offline")
        win.transient(self)
        ttk.Label(win, text="Which party character?").pack(anchor="w", padx=10, pady=(10, 4))
        box = tk.Listbox(win, width=90, height=min(12, len(rows)), exportselection=False)
        for r in rows:
            box.insert("end", se.describe(r))
        box.selection_set(0)
        box.pack(fill="both", expand=True, padx=10)
        chosen = {}

        def ok():
            sel = box.curselection()
            if sel:
                chosen["row"] = rows[sel[0]]
            win.destroy()
        btns = ttk.Frame(win)
        btns.pack(anchor="e", padx=10, pady=10)
        ttk.Button(btns, text="Copy", command=ok).pack(side="left")
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="left", padx=(6, 0))
        win.grab_set()
        self.wait_window(win)
        row = chosen.get("row")
        if not row:
            return
        slot = row["slot"]
        if slot in solo:  # same number taken: the first free single-player slot, else ask to replace
            slot = next((n for n in range(10) if n not in solo), slot)
        replace = slot in solo
        if replace and not messagebox.askyesno(
                "Replace a single-player character?",
                f"Every single-player slot holds a character. Slot {slot + 1} ({solo[slot]['name']}, level "
                f"{solo[slot]['level']}) would be replaced by a copy of {row['name']}.\n\nYour single-player "
                f"folder is backed up to {user / 'save_backups' / po.SOLO} "
                f"first. Replace it?"):
            return
        try:
            res = po.copy_party_to_offline(user, row["slot"], slot, replace=replace,
                                           running=lambda: ([self.proc] if self.proc is not None else []) + running_instances())
        except (OSError, ValueError, po.CopyError) as ex:
            messagebox.showerror("Copy party character", f"The copy failed; nothing was changed:\n{ex}")
            return
        text = po.describe(res["report"])
        back = f"\n\nBackup of your single-player saves: {res['backup']}" if res["backup"] else ""
        self.log(f"[PARTY] Copied party character {row['name']} (slot {row['slot'] + 1}) to single-player slot "
                 f"{res['solo_slot'] + 1}: " + "; ".join(res["report"]["changed"] or ["nothing party-only to clean"]))
        messagebox.showinfo("Copy party character",
                            f"{row['name']} was copied to single-player slot {res['solo_slot'] + 1}.\n\n{text}{back}")

    def export_for_save_editor(self):
        """Pick a character save, then a folder: save_editor.export_save writes an editor-readable copy."""
        try:
            se = save_editor_module()
        except ImportError as ex:
            messagebox.showerror("Export for save editor", f"scripts\\save_editor.py is missing:\n{ex}")
            return
        user = party_user_dir()
        rows = se.list_saves(user)
        if not rows:
            messagebox.showinfo("Export for save editor", f"There is no character save in:\n{user}")
            return
        win = tk.Toplevel(self)
        win.title("Export for save editor")
        win.transient(self)
        ttk.Label(win, text="Which character?").pack(anchor="w", padx=10, pady=(10, 4))
        box = tk.Listbox(win, width=90, height=min(12, len(rows)), exportselection=False)
        for r in rows:
            box.insert("end", se.describe(r))
        box.selection_set(0)
        box.pack(fill="both", expand=True, padx=10)
        chosen = {}

        def ok():
            sel = box.curselection()
            if sel:
                chosen["row"] = rows[sel[0]]
            win.destroy()
        btns = ttk.Frame(win)
        btns.pack(anchor="e", padx=10, pady=10)
        ttk.Button(btns, text="Export...", command=ok).pack(side="left")
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="left", padx=(6, 0))
        win.grab_set()
        self.wait_window(win)
        row = chosen.get("row")
        if not row:
            return
        dest = filedialog.askdirectory(title="Folder for the save editor's copy (an empty folder is best)")
        if not dest:
            return
        try:
            out = se.export_save(user, row["kind"], row["slot"], dest)
        except (OSError, ValueError) as ex:
            messagebox.showerror("Export for save editor", f"The export failed:\n{ex}")
            return
        fixed = (" The copy was fixed up for the editor (it was last saved as a guest in another world)."
                 if row.get("guest_written") else "")
        messagebox.showinfo("Export for save editor",
                            f"Exported {se.describe(row)} to\n{out}\n\nOpen that file in the save editor, save "
                            f"it there, then use Import from save editor.{fixed} Keep {se.MANIFEST} next to it.")

    def import_from_save_editor(self):
        """An edited export back into its slot (save_editor.import_save), after a confirmation."""
        if self.proc is not None:
            messagebox.showwarning("Game running", "Close the game before importing a save.")
            return
        try:
            se = save_editor_module()
        except ImportError as ex:
            messagebox.showerror("Import from save editor", f"scripts\\save_editor.py is missing:\n{ex}")
            return
        src = filedialog.askopenfilename(title="The edited save (exported by the launcher)",
                                         filetypes=[("Character save", "userdata000*"), ("All files", "*")])
        if not src:
            return
        user = party_user_dir()
        try:
            plan = se.check_import(user, src)
        except (OSError, ValueError) as ex:
            messagebox.showerror("Import from save editor", f"This file cannot be imported:\n{ex}")
            return
        kind = "party save" if plan["kind"] == "party" else "single-player save"
        notes = "".join(f"\n- {n}" for n in plan["notes"])
        if not messagebox.askyesno(
                "Import from save editor",
                f"Replace slot {plan['slot'] + 1} of your {kind} ({plan['target']}) with the edited file?"
                f"{notes}\n\nYour current saves are copied to user\\save_backups first."):
            return
        try:
            done = se.import_save(user, src, force=True)
        except (OSError, ValueError) as ex:
            messagebox.showerror("Import from save editor", f"The import failed (your save is unchanged):\n{ex}")
            return
        messagebox.showinfo("Import from save editor",
                            f"Imported into slot {plan['slot'] + 1} of your {kind}.\nThe save before it: {done['backup']}")

    def undo_last_party_session(self):
        """Restore the newest party session snapshot (scripts/party_session.py) after a confirmation."""
        if self.proc is not None or running_instances():
            messagebox.showwarning("Game running", "Close the game before restoring saves.")
            return False
        try:
            pss = party_session_module()
        except ImportError as ex:
            messagebox.showerror("Undo last party session", f"scripts\\party_session.py is missing:\n{ex}")
            return False
        user = party_user_dir()
        session = pss.last_session(user)
        if session is None:
            messagebox.showinfo("Undo last party session",
                                "There is nothing to undo yet: the game saves a copy of your saves at the start of "
                                f"every party session (in {user / pss.SESSIONS}).")
            return False
        lines = pss.describe(user, session)
        if not messagebox.askyesno(
                "Undo last party session?",
                f"Put your saves back as they were at {session.label}?\n\nThis replaces:\n"
                + "\n".join(lines)
                + "\n\nYour current saves are copied to save_backups\\party_sessions first "
                  "(\"your saves before an undo\"): pressing Undo last party session again brings them back."):
            return False
        try:
            restored, backup = pss.undo(user, session)
        except (OSError, ValueError) as ex:
            messagebox.showerror("Undo last party session", f"The restore failed:\n{ex}")
            return False
        self.log(f"[PARTY] Saves restored from {restored.path} (your saves before it: {backup})")
        messagebox.showinfo("Undo last party session",
                            f"Your saves are back as they were at {restored.label}.\n\n"
                            f"Your saves from before the undo are in:\n{backup}")
        return True

    def party_progress_flags(self, user):
        """The boss / lamp flags of the player's own game for the save check (derived once, cached in the user's
        cache folder); {} when the game folder or the editor's modules are not at hand."""
        try:
            text = self.eboot_var.get().strip()
            game = resolve_game_dir(text) if text else None
            if game is None:
                return {}
            scripts_dir = str(APP_DIR / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            from saveedit import names as saveedit_names
            return saveedit_names.Catalogue.load(game, Path(user) / "cache").progress
        except Exception as ex:
            self.log(f"[PARTY] The boss / lamp lists of the save check could not be read: {ex}")
            return {}

    def check_last_party_session(self):
        """After a party session (the game closed, or at the next launcher start): do the party saves
        still load, and did nothing go backwards? On a problem: offer the undo."""
        if self.proc is not None or running_instances():
            return
        try:
            pss = party_session_module()
            user = party_user_dir()
            session = pss.needs_check(user)
            if session is None:
                return
            problems = pss.check(user, session, self.party_progress_flags(user))
            pss.mark_checked(user, session, problems)
        except Exception as ex:  # a check must never keep the launcher from working
            self.log(f"[PARTY] The save check after the party session failed: {ex}")
            return
        if not problems:
            self.log(f"[PARTY] Save check after the party session ({session.label}): OK")
            return
        for level, msg in problems:
            self.log(f"[PARTY] Save check after the party session: {level}: {msg}")
        if messagebox.askyesno(
                "Party save check",
                "Your party save looks wrong after the last party session:\n\n"
                + "\n".join(f"- {msg}" for _, msg in problems[:8])
                + f"\n\nUndo the last party session? Your saves go back to {session.label} "
                  "(you see what is replaced first; the current saves are kept, so this can be undone)."):
            self.undo_last_party_session()

    def offer_party_save_copy(self, env) -> bool:
        """First party session with separate saves: offer the copy. False: do not launch."""
        if not env.get("BB_PARTY") or env.get("BB_PARTY_SAVE") != "separate":
            return True
        try:
            ps = party_saves_module()
        except ImportError:
            return True
        user = party_user_dir()
        if not ps.should_offer_copy(user):
            return True
        answer = messagebox.askyesnocancel(
            "Party save",
            "Party sessions use their own save folder (Separate party saves), and it is empty.\n\n"
            f"Copy your single-player save ({user / ps.SOLO}) into the party save folder "
            f"({user / ps.PARTY})? Your single-player save is only read, never changed.\n\n"
            "Yes: copy it and start\nNo: start with an empty party save (a new character)\n"
            "Cancel: do not start")
        if answer is None:
            return False
        if answer:
            return self.copy_solo_save_to_party(ask=False)
        return True

    def run_party_local_test(self):
        if self.party_test_running:
            self.log("[PARTY TEST] Already running.")
            return
        if not messagebox.askokcancel(
                "Local party test", "Sets up two test instances (tools\\mp\\instances.py) and runs them "
                "side by side for 5 minutes. Continue?"):
            return
        game_args = []
        game_dir = resolve_game_dir(self.eboot_var.get()) if self.eboot_var.get().strip() else None
        if game_dir is not None:
            game_args = ["--game", str(game_dir)]
        steps = [["setup", "--count", "2"] + game_args,
                 ["run", "--count", "2", "--seconds", "300"] + game_args]
        self.party_test_running = True
        self.log("[PARTY TEST] Starting: instances.py setup, then run (2 instances, 300 s).")
        threading.Thread(target=self.party_test_thread, args=(steps,), daemon=True).start()

    def party_test_thread(self, steps):
        """Runs instances.py steps one after the other; output goes to the log panel (strings only
        on log_queue: a tuple there means the game finished)."""
        try:
            for args in steps:
                cmd = [sys.executable, str(MP_INSTANCES)] + args
                self.log_queue.put("[PARTY TEST] > " + " ".join(cmd[1:]))
                try:
                    proc = subprocess.Popen(cmd, cwd=str(APP_DIR), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            creationflags=NO_WINDOW)
                except OSError as ex:
                    self.log_queue.put(f"[PARTY TEST] Could not start: {ex}")
                    return
                for raw in iter(proc.stdout.readline, b""):
                    self.log_queue.put("[PARTY TEST] " + decode_line(raw).rstrip())
                proc.stdout.close()
                rc = proc.wait()
                if rc != 0:
                    self.log_queue.put(f"[PARTY TEST] {args[0]} failed with code {rc}; stopped.")
                    return
            self.log_queue.put("[PARTY TEST] Done (instances.py logs --count 2 shows the game logs).")
        finally:
            self.party_test_running = False

    def update_aniso_desc(self):
        curr = self.aniso_var.get()
        desc = next((c[2] for c in ANISO_CHOICES if c[0] == curr), "")
        self.aniso_desc_var.set(f"↳ {desc}" if desc else "")

    def update_res_scaling_state(self):
        if self.feat_res_scaling.get():
            self.res_combo.config(state="readonly")
        else:
            self.res_combo.config(state="disabled")

    def set_vanilla_mode(self):
        self.feat_upscaler.set(False)
        self.feat_object_motion.set(False)
        self.feat_overlay.set(False)
        self.feat_fps_patch.set(False)
        self.feat_mods.set(False)
        self.feat_res_scaling.set(False)
        self.feat_tracing.set(False)
        self.feat_watchdog.set(False)
        self.feat_draw_prep.set(False)
        self.feat_async_shaders.set(False)
        self.feat_gpl.set(False)
        self.feat_compile_indicator.set(True)
        self.feat_shader_precompile.set(True)
        self.feat_hud.set(False)
        self.feat_mouse_keyboard.set(False)
        self.fps_var.set("30")
        self.aniso_var.set("Off")
        self.party_mode_var.set(PARTY_MODES[0][0])
        self.enabled_patches.clear()
        self.sync_quick_patch_vars()
        self.update_aniso_desc()
        self.update_res_scaling_state()
        self.update_party_state()
        self.update_upscaler_state()
        self.save_settings()
        self.save_game_settings()
        self.log("Preset applied: Vanilla mode (all optional features off, FPS preset=30 native, BB_ANISO=0, all patches off, party off).")

    def set_everything_on(self):
        self.feat_upscaler.set(True)
        self.feat_object_motion.set(True)
        self.feat_overlay.set(True)
        self.feat_fps_patch.set(True)
        self.feat_frame_hooks.set(True)
        self.feat_mods.set(True)
        self.feat_res_scaling.set(True)
        self.feat_watchdog.set(True)
        self.feat_draw_prep.set(True)
        self.feat_game_menu.set(True)
        self.feat_skip_network_choice.set(True)
        self.feat_async_shaders.set(True)
        self.feat_gpl.set(True)
        self.feat_compile_indicator.set(True)
        self.feat_shader_precompile.set(True)
        self.fps_var.set("uncap")
        self.aniso_var.set("16x")
        self.enabled_patches = {"Skip Intro", "Performance Patch (perf increase)", "Disable Motion Blur (perf increase)"}
        self.sync_quick_patch_vars()
        self.update_aniso_desc()
        self.update_res_scaling_state()
        self.update_upscaler_state()
        self.save_settings()
        self.save_game_settings()
        self.log("Preset applied: Everything on (restored all defaults and recommended patches).")

    def on_quick_patch_toggle(self):
        if self.feat_skip_intro.get():
            self.enabled_patches.add("Skip Intro")
        else:
            self.enabled_patches.discard("Skip Intro")

        if self.feat_perf_patch.get():
            self.enabled_patches.add("Performance Patch (perf increase)")
        else:
            self.enabled_patches.discard("Performance Patch (perf increase)")

        if self.feat_no_blur.get():
            self.enabled_patches.add("Disable Motion Blur (perf increase)")
        else:
            self.enabled_patches.discard("Disable Motion Blur (perf increase)")

        self.save_settings()
        self.save_game_settings("effects")

    def sync_quick_patch_vars(self):
        self.feat_skip_intro.set("Skip Intro" in self.enabled_patches)
        self.feat_perf_patch.set("Performance Patch (perf increase)" in self.enabled_patches)
        self.feat_no_blur.set("Disable Motion Blur (perf increase)" in self.enabled_patches)

    def open_patches_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title(f"Bloodborne XML Patch Manager ({len(self.all_xml_patches)} Patches)")
        dlg.geometry("740x700")
        dlg.minsize(580, 500)
        dlg.transient(self)
        dlg.grab_set()
        dlg.configure(bg="#1a1a1a")

        working_set = set(self.enabled_patches)
        bg_dark = "#1a1a1a"
        bg_card = "#252526"

        top_frame = ttk.Frame(dlg, style="Card.TFrame", padding=10)
        top_frame.pack(fill="x", padx=10, pady=(10, 6))

        filter_row = ttk.Frame(top_frame, style="Card.TFrame")
        filter_row.pack(fill="x", pady=(0, 6))

        ttk.Label(filter_row, text="Search:", style="Card.TLabel").pack(side="left", padx=(0, 4))
        search_var = tk.StringVar()
        search_entry = ttk.Entry(filter_row, textvariable=search_var, width=22)
        search_entry.pack(side="left", padx=(0, 10))

        ttk.Label(filter_row, text="Category:", style="Card.TLabel").pack(side="left", padx=(0, 4))
        cats = ["All Categories", "Performance & Fixes", "Visuals & Camera", "Gameplay & Cheats",
                "Framerate & Engine", "Resolutions & Grids", "Debug & Tools"]
        cat_var = tk.StringVar(value="All Categories")
        cat_combo = ttk.Combobox(filter_row, textvariable=cat_var, values=cats, state="readonly", width=18)
        cat_combo.pack(side="left")

        btn_row = ttk.Frame(top_frame, style="Card.TFrame")
        btn_row.pack(fill="x")

        status_lbl = ttk.Label(btn_row, text="", style="Card.TLabel", font=("Segoe UI", 9, "bold"))
        status_lbl.pack(side="right")

        list_container = ttk.Frame(dlg, style="Card.TFrame", padding=6)
        list_container.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        canvas = tk.Canvas(list_container, bg=bg_dark, highlightthickness=0)
        vscroll = ttk.Scrollbar(list_container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vscroll.set)

        scrollable_frame = ttk.Frame(canvas, style="Card.TFrame")
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas_window = canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")

        def on_canvas_configure(e):
            canvas.itemconfig(canvas_window, width=e.width)
        canvas.bind("<Configure>", on_canvas_configure)

        def on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        dlg.bind("<MouseWheel>", on_mousewheel)

        canvas.pack(side="left", fill="both", expand=True)
        vscroll.pack(side="right", fill="y")

        all_patch_vars = {}
        visible_vars = {}
        for p in self.all_xml_patches:
            pname = p["name"]
            all_patch_vars[pname] = tk.BooleanVar(value=(pname in working_set))

        def update_status():
            status_lbl.config(text=f"{len(working_set)} of {len(self.all_xml_patches)} active")

        def make_toggle_cb(pname, var):
            def on_toggle():
                if var.get():
                    working_set.add(pname)
                else:
                    working_set.discard(pname)
                update_status()
            return on_toggle

        def select_visible():
            for p, var in visible_vars.items():
                var.set(True)
                working_set.add(p)
            update_status()

        def deselect_visible():
            for p, var in visible_vars.items():
                var.set(False)
                working_set.discard(p)
            update_status()

        def set_recommended():
            working_set.clear()
            working_set.update(["Skip Intro", "Performance Patch (perf increase)", "Disable Motion Blur (perf increase)"])
            for p, var in all_patch_vars.items():
                var.set(p in working_set)
            update_status()

        ttk.Button(btn_row, text="Select Visible", style="Secondary.TButton",
                   command=select_visible).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Deselect Visible", style="Secondary.TButton",
                   command=deselect_visible).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Recommended Defaults", style="Secondary.TButton",
                   command=set_recommended).pack(side="left")

        def refresh_list(*args):
            for widget in scrollable_frame.winfo_children():
                widget.destroy()
            visible_vars.clear()

            q = search_var.get().strip().lower()
            selected_cat = cat_var.get()

            for patch in self.all_xml_patches:
                pname = patch["name"]
                author = patch["author"]
                note = patch["note"]
                cat = patch["category"]

                if selected_cat != "All Categories" and cat != selected_cat:
                    continue

                if q and (q not in pname.lower() and q not in note.lower() and q not in author.lower()):
                    continue

                var = all_patch_vars[pname]
                visible_vars[pname] = var

                item_card = tk.Frame(scrollable_frame, bg=bg_card, padx=8, pady=4, relief="flat",
                                     highlightbackground="#333333", highlightthickness=1)
                item_card.pack(fill="x", padx=4, pady=3)

                header_row = tk.Frame(item_card, bg=bg_card)
                header_row.pack(fill="x")

                cb = tk.Checkbutton(
                    header_row, text=pname, variable=var,
                    command=make_toggle_cb(pname, var),
                    bg=bg_card, fg="#ffffff", selectcolor="#1e1e1e",
                    activebackground=bg_card, activeforeground="#ffffff",
                    font=("Segoe UI", 9, "bold"), anchor="w"
                )
                cb.pack(side="left")

                badge_text = f"by {author}" if author else ""
                if badge_text:
                    tk.Label(header_row, text=badge_text, bg=bg_card, fg="#888888",
                             font=("Segoe UI", 8)).pack(side="left", padx=(8, 0))

                tk.Label(header_row, text=f"[{cat}]", bg=bg_card, fg="#c5a059",
                         font=("Segoe UI", 8)).pack(side="right")

                if note:
                    note_lbl = tk.Label(
                        item_card, text=note, bg=bg_card, fg="#aaaaaa",
                        font=("Segoe UI", 8, "italic"), justify="left", wraplength=640, anchor="w"
                    )
                    note_lbl.pack(fill="x", padx=(24, 0), pady=(1, 2))

        search_var.trace_add("write", refresh_list)
        cat_combo.bind("<<ComboboxSelected>>", refresh_list)

        refresh_list()
        update_status()

        bottom_bar = ttk.Frame(dlg, style="Card.TFrame", padding=10)
        bottom_bar.pack(fill="x", padx=10, pady=(0, 10))

        def on_save():
            self.enabled_patches = set(working_set)
            self.sync_quick_patch_vars()
            self.save_settings()
            self.save_game_settings("effects")
            self.log(f"[PATCHES] Saved {len(self.enabled_patches)} active patch(es): "
                     f"{', '.join(sorted(self.enabled_patches)) if self.enabled_patches else 'None'}")
            dlg.destroy()

        def on_cancel():
            dlg.destroy()

        dlg.protocol("WM_DELETE_WINDOW", on_cancel)

        ttk.Button(bottom_bar, text="Save & Apply", style="Action.TButton",
                   command=on_save).pack(side="right", padx=(8, 0), ipady=4)
        ttk.Button(bottom_bar, text="Cancel", style="Secondary.TButton",
                   command=on_cancel).pack(side="right", ipady=4)

    def open_mk_dialog(self):
        """Mouse & keyboard tuning (bbport.ini mk_* keys) and the bindings list. After the dialog of
        Mrsuss60/bloodborne_pc_windows_port, in this launcher's style."""
        ini_path = bbport_ini_path()
        ini = read_ini(ini_path)

        dlg = tk.Toplevel(self)
        dlg.title("Mouse & Keyboard Settings")
        dlg.geometry("640x660")
        dlg.minsize(560, 560)
        dlg.transient(self)
        dlg.grab_set()
        dlg.configure(bg="#1a1a1a")

        main = ttk.Frame(dlg, style="Card.TFrame", padding=14)
        main.pack(fill="both", expand=True, padx=10, pady=(10, 6))
        ttk.Label(main, text="MOUSE LOOK", style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

        def number(key):
            default, low, high = MK_TUNING[key]
            try:
                return min(max(float(ini.get(key, default)), low), high)
            except ValueError:
                return default

        tips = {
            "mk_sens_x": "How fast the camera turns left/right for a mouse movement. Default 1.0.",
            "mk_sens_y": "How fast the camera tilts up/down for a mouse movement. Default 1.0.",
            "mk_smoothing": "Averages the mouse movement over a few frames: smoother, slightly delayed. "
                            "0 = raw. Default 0.20.",
            "mk_deadzone": "Mouse movement slower than this share of a full stick push is ignored "
                           "(hand tremor). Default 0.05.",
        }
        labels = {"mk_sens_x": "Horizontal sensitivity:", "mk_sens_y": "Vertical sensitivity:",
                  "mk_smoothing": "Smoothing:", "mk_deadzone": "Dead zone:"}
        tuning_vars = {}
        value_labels = {}
        row = 1
        for key, (_, low, high) in MK_TUNING.items():
            var = tk.DoubleVar(value=number(key))
            tuning_vars[key] = var
            lbl = ttk.Label(main, text=labels[key], style="Card.TLabel")
            lbl.grid(row=row, column=0, sticky="w", pady=3)
            value_lbl = ttk.Label(main, text=f"{var.get():.2f}", style="Card.TLabel", width=6)
            value_labels[key] = value_lbl
            scale = ttk.Scale(main, from_=low, to=high, variable=var,
                              command=lambda v, out=value_lbl: out.config(text=f"{float(v):.2f}"))
            scale.grid(row=row, column=1, sticky="ew", padx=8, pady=3)
            value_lbl.grid(row=row, column=2, sticky="w", pady=3)
            for widget in (lbl, scale, value_lbl):
                Tooltip(widget, tips[key] + f" (bbport.ini {key})")
            row += 1
        main.columnconfigure(1, weight=1)

        invert_x = tk.BooleanVar(value=ini.get("mk_invert_x", "0") not in ("", "0"))
        invert_y = tk.BooleanVar(value=ini.get("mk_invert_y", "0") not in ("", "0"))
        wheel = tk.BooleanVar(value=ini.get("mk_wheel", "1") not in ("", "0"))
        inv_row = ttk.Frame(main, style="Card.TFrame")
        inv_row.grid(row=row, column=0, columnspan=3, sticky="w", pady=(4, 8))
        row += 1
        for text, var, key in (("Invert horizontal look", invert_x, "mk_invert_x"),
                               ("Invert vertical look", invert_y, "mk_invert_y")):
            cb = ttk.Checkbutton(inv_row, text=text, variable=var, style="Card.TCheckbutton")
            cb.pack(side="left", padx=(0, 16))
            Tooltip(cb, f"Turns the camera the other way for this mouse axis (bbport.ini {key}).")
        cb = ttk.Checkbutton(inv_row, text="Mouse wheel: quick items", variable=wheel, style="Card.TCheckbutton")
        cb.pack(side="left", padx=(0, 16))
        Tooltip(cb, "The wheel steps the quick items and tools (d-pad up / down), one press per notch "
                    "(bbport.ini mk_wheel).")
        direct_cam = tk.BooleanVar(value=ini.get("mk_direct_camera", "0") not in ("", "0"))
        cb = ttk.Checkbutton(inv_row, text="Direct mouse camera", variable=direct_cam, style="Card.TCheckbutton")
        cb.pack(side="left", padx=(0, 16))
        Tooltip(cb, "The mouse turns the camera itself, 1:1 like a PC game, instead of through the right "
                    "stick (no dead zone or turn curve); the stick look is kept while locked on. "
                    "Imedved's Bloodborne mouse camera (bbport.ini mk_direct_camera).")

        ttk.Label(main, text="BINDINGS (WHILE MOUSE & KEYBOARD CONTROLS ARE ON)", style="Section.TLabel").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(4, 4))
        row += 1
        binds = ttk.Frame(main, style="Card.TFrame")
        binds.grid(row=row, column=0, columnspan=3, sticky="nsew")
        row += 1
        half = (len(MK_BINDINGS) + 1) // 2
        for index, (keys, action) in enumerate(MK_BINDINGS):
            r, c = index % half, (index // half) * 2
            ttk.Label(binds, text=keys, style="Card.TLabel", font=("Segoe UI", 8, "bold"),
                      foreground="#c5a059").grid(row=r, column=c, sticky="w", padx=(0, 6), pady=1)
            ttk.Label(binds, text=action, style="Card.TLabel", font=("Segoe UI", 8),
                      foreground="#cccccc").grid(row=r, column=c + 1, sticky="w", padx=(0, 18), pady=1)
        ttk.Label(main, text="The mouse is captured while you play and released while the in-game menu "
                             "(Insert) or the name box is open. Rebind keys in the in-game menu (Insert > "
                             "Controls: select a row, press a key or mouse button), or with mkkey.<input>= lines in "
                             "bbport.ini (key.<input>= lines are the classic layout's); mouse buttons and "
                             "the wheel are names there too (Mouse Left, Mouse X1, Wheel Down ...). Off: the classic "
                             "layout (WASD / IJKL / Space / Shift ...) is used and the mouse does nothing.",
                  style="Hint.TLabel", wraplength=580, justify="left").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(8, 0))

        bottom_bar = ttk.Frame(dlg, style="Card.TFrame", padding=10)
        bottom_bar.pack(fill="x", padx=10, pady=(0, 10))

        def on_save():
            values = {key: f"{var.get():.2f}" for key, var in tuning_vars.items()}
            values["mk_invert_x"] = "1" if invert_x.get() else "0"
            values["mk_invert_y"] = "1" if invert_y.get() else "0"
            values["mk_wheel"] = "1" if wheel.get() else "0"
            values["mk_direct_camera"] = "1" if direct_cam.get() else "0"
            try:
                update_ini(ini_path, values)
                self.log(f"[M&K] Saved to {ini_path}: " + ", ".join(f"{k}={v}" for k, v in values.items()))
            except OSError as e:
                self.log(f"[ERROR] Could not save {ini_path}: {e}")
            dlg.destroy()

        def on_defaults():
            for key, var in tuning_vars.items():
                var.set(MK_TUNING[key][0])
                value_labels[key].config(text=f"{var.get():.2f}")  # set() does not run the command
            invert_x.set(False)
            invert_y.set(False)

        def on_cancel():
            dlg.destroy()

        dlg.protocol("WM_DELETE_WINDOW", on_cancel)
        ttk.Button(bottom_bar, text="Save & Apply", style="Action.TButton",
                   command=on_save).pack(side="right", padx=(8, 0), ipady=4)
        ttk.Button(bottom_bar, text="Cancel", style="Secondary.TButton",
                   command=on_cancel).pack(side="right", ipady=4)
        defaults_btn = ttk.Button(bottom_bar, text="Defaults", style="Secondary.TButton", command=on_defaults)
        defaults_btn.pack(side="left", ipady=4)
        Tooltip(defaults_btn, "Sensitivity 1.0, smoothing 0.20, dead zone 0.05, no inverted look.")

    # ------------------------------------------------------------ settings
    def load_settings(self) -> dict:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def current_settings(self) -> dict:
        gamepad_label = self.gamepad_var.get()
        gamepad = dict(self.gamepad_choices).get(gamepad_label, "")
        return {
            "eboot": self.eboot_var.get().strip(),
            "fps": self.fps_var.get(),
            "res": self.res_var.get(),
            "aniso": self.aniso_var.get(),
            "timeout": self.timeout_var.get().split()[0],
            "mods": self.feat_mods.get(),
            "dream_mirror": self.feat_dream_mirror.get(),
            "lamp_travel": self.feat_lamp_travel.get(),
            "hide_vk": self.hide_vk_var.get(),
            # Game settings (upscaler, object motion, HUD, M&K, shader switches, motion blur resolution,
            # effect patches) are in bbport.ini; only the last upscaler choice is remembered here.
            "ini_sync_rev": INI_SYNC_REV,
            "upscaler_choice": self.upscaler_var.get(),
            "feat_overlay": self.feat_overlay.get(),
            "feat_fps_patch": self.feat_fps_patch.get(),
            "feat_frame_hooks": self.feat_frame_hooks.get(),
            "feat_res_scaling": self.feat_res_scaling.get(),
            "feat_tracing": self.feat_tracing.get(),
            "tracing_rev": 1,
            "feat_watchdog": self.feat_watchdog.get(),
            "feat_draw_prep": self.feat_draw_prep.get(),
            "feat_fullscreen": self.window_mode_var.get() == "Fullscreen",
            "window_mode": self.window_mode_var.get().lower(),
            "window_rev": WINDOW_REV,
            "feat_overlay_pad": self.feat_overlay_pad.get(),
            "feat_game_menu": self.feat_game_menu.get(),
            "feat_skip_network_choice": self.feat_skip_network_choice.get(),
            "feat_save_log": self.feat_save_log.get(),
            "feat_audio_log": self.feat_audio_log.get(),
            "feat_load_log": self.feat_load_log.get(),
            "feat_job_barrier_steal": self.feat_job_barrier_steal.get(),
            "feat_workpool_node_cache": self.feat_workpool_node_cache.get(),
            "feat_boss_log": self.feat_boss_log.get(),
            "feat_boss_hp_log": self.feat_boss_hp_log.get(),
            "feat_event_sync_log": self.feat_event_sync_log.get(),
            "feat_input_log": self.feat_input_log.get(),
            "feat_net_rxgap_log": self.feat_net_rxgap_log.get(),
            "feat_arrival_log": self.feat_arrival_log.get(),
            "feat_party_perf": self.feat_party_perf.get(),
            "feat_gpu_crash_detail": self.feat_gpu_crash_detail.get(),
            "feat_heap_watch_log": self.feat_heap_watch_log.get(),
            "feat_spectate_log": self.feat_spectate_log.get(),
            "feat_hostdead_log": self.feat_hostdead_log.get(),
            "feat_log_stall": self.feat_log_stall.get(),
            "feat_boot_watchdog": self.feat_boot_watchdog.get(),
            "feat_mute_unfocused": self.feat_mute_unfocused.get(),
            "feat_shader_precompile": self.feat_shader_precompile.get(),
            "zstd_files": self.feat_zstd_files.get(),
            "zstd_dir": str(self.settings.get("zstd_dir", "") or ""),
            "display": dict(self.display_choices).get(self.display_var.get(), ""),
            "gamepad": gamepad,
            "gamepad_name": gamepad_label.removesuffix(" (not connected)") if gamepad else "",
            "preupload": dict(PREUPLOAD_CHOICES).get(self.preupload_var.get(), ""),
            "frames_ahead": dict(FRAMES_AHEAD_CHOICES).get(self.frames_ahead_var.get(), "2"),
            "enabled_patches": sorted(n for n in self.enabled_patches
                                      if n not in EFFECT_PATCHES and n not in MODEL_LOD_PATCHES),
            "party_mode": self.party_mode(),
            "party_name": self.party_name_var.get().strip(),
            "party_max": self.party_max_var.get(),
            "party_large": self.party_large.get(),
            "party_auto": self.party_auto.get(),
            "party_seamless": self.party_seamless.get(),
            "party_direct_summon": self.party_direct_summon.get(),
            "party_separate_save": self.party_separate_save.get(),
            "party_port": self.party_port_var.get().strip(),
            "party_upnp": self.party_upnp.get(),
            "party_rendezvous": self.party_rendezvous.get(),
            "party_member_relay": self.party_member_relay.get(),
            "party_ipv6": self.party_ipv6.get(),
            "party_public_addr": self.party_public_var.get().strip(),
            "party_stun": self.party_stun_var.get().strip(),
            "party_password": self.party_password_var.get(),
            "party_code": self.party_code_var.get().strip(),
            "party_start": dict(PARTY_START_CHOICES).get(self.party_start_var.get(), PARTY_START_CHOICES[0][1]),
            "party_backup_minutes": self.party_backup_minutes_var.get(),
            "party_backup_keep": self.party_backup_keep_var.get(),
            "party_log_level": dict(PARTY_LOG_LEVELS).get(self.party_log_level_var.get(), ""),
            "party_log_areas": [key for key, var in self.party_log_area_vars.items() if var.get()],
            "auto_support_bundle": self.auto_support_bundle.get(),
            "report_upload_url": self.settings.get("report_upload_url", ""),
            "check_updates": self.check_updates.get(),
            **{key: self.party_switch_vars[key].get() for key, _, _ in PARTY_SWITCHES},
        }

    def save_settings(self):
        data = self.current_settings()
        try:
            write_whole(SETTINGS_FILE, json.dumps(data, indent=2))
        except OSError:
            pass

    # ------------------------------------------------------------- logging
    def mask_lines(self, lines):
        """The launcher's own copy of the game's address mask (NW-019b146): the game masks its log before it
        reaches us, but lines from an older build or this launcher's own messages may carry an address.
        Not with "Keep network addresses in the log"."""
        if ipmask is None or self.feat_log_raw_ips.get():
            return lines
        return [ipmask.mask_ips(ln) for ln in lines]

    def insert_lines(self, lines):
        if not lines:
            return
        at_bottom = self.log_text.yview()[1] >= 0.999
        self.log_text.insert("end", "\n".join(lines) + "\n")
        total = int(self.log_text.index("end-1c").split(".")[0])
        if total > MAX_LOG_LINES:
            self.log_text.delete("1.0", f"{total - MAX_LOG_LINES}.0")
        if at_bottom:
            self.log_text.see("end")

    def write_file(self, lines):
        lines = self.mask_lines(lines)
        if self.log_fh:
            try:
                self.log_fh.write("\n".join(lines) + "\n")
                self.log_fh.flush()
            except OSError:
                self.log_fh = None

    def log(self, message: str):
        message = self.mask_lines([message])[0]
        self.write_file([message])
        self.insert_lines([message])

    def poll_queue(self):
        try:
            while True:
                self.ask_report(*self.report_queue.get_nowait())
        except queue.Empty:
            pass
        lines, finished = [], None
        try:
            for _ in range(500):
                item = self.log_queue.get_nowait()
                if isinstance(item, tuple):
                    finished = item[1]
                    break
                lines.append(item)
        except queue.Empty:
            pass

        if lines:
            for ln in lines:
                self.check_feature_warnings(ln)
            lines = self.mask_lines(lines)
            self.write_file(lines)
            if self.hide_vk_var.get():
                shown = [ln for ln in lines if VK_NOISE not in ln]
                self.hidden_count += len(lines) - len(shown)
                lines = shown
            self.insert_lines(lines)
        if finished is not None:
            self.on_finished(finished)
        self.after(50, self.poll_queue)

    def check_feature_warnings(self, line: str):
        if not self.feat_upscaler.get() and "Upscaler: FSR" in line and "available (on)" in line:
            self.log(f"[WARNING] Feature switch discrepancy: Upscaler is toggled OFF but startup reported: {line.strip()}")
        if not self.feat_object_motion.get() and "Object motion: on" in line:
            self.log(f"[WARNING] Feature switch discrepancy: Object motion is toggled OFF but startup reported: {line.strip()}")
        if not self.feat_overlay.get() and "Overlay: menu ready" in line:
            self.log(f"[WARNING] Feature switch discrepancy: Overlay menu is toggled OFF but startup reported: {line.strip()}")
        if not self.feat_fps_patch.get() and "writes from ['" in line and "FPS++" in line:
            self.log(f"[WARNING] Feature switch discrepancy: FPS patch is toggled OFF but patches reported: {line.strip()}")

    def copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log_text.get("1.0", "end-1c"))

    def clear_log(self):
        self.log_text.delete("1.0", "end")

    def open_log_file(self):
        if not LOG_FILE.exists():
            messagebox.showinfo("No log yet", "launcher.log is created the first time you launch the game.")
            return
        try:
            os.startfile(str(LOG_FILE))
        except (AttributeError, OSError) as ex:
            messagebox.showerror("Error", f"Could not open {LOG_FILE}:\n{ex}")

    def export_cache(self):
        root = shader_cache_root()
        if not root.is_dir() or not any(root.iterdir()):
            messagebox.showinfo("No shader cache", f"There is no shader cache yet in:\n{root}\n\n"
                                "It is written while you play.")
            return
        target = filedialog.asksaveasfilename(
            title="Export shader cache", defaultextension=".zip",
            initialfile=f"bloodborne_shader_cache_{datetime.now():%Y%m%d}.zip",
            filetypes=[("Zip archive", "*.zip")])
        if not target:
            return
        try:
            count = export_shader_cache(Path(target), root)
        except OSError as ex:
            messagebox.showerror("Export failed", str(ex))
            return
        self.log(f"Shader cache exported: {count} files -> {target}")
        messagebox.showinfo("Shader cache exported",
                            f"{count} files saved to:\n{target}\n\nIt contains data derived from the game's "
                            "shaders: share it only with people who own the game.")

    def import_cache(self):
        if self.proc is not None:
            messagebox.showwarning("Game running", "Close the game before importing a shader cache.")
            return
        source = filedialog.askopenfilename(title="Import shader cache",
                                            filetypes=[("Zip archive", "*.zip")])
        if not source:
            return
        import zipfile
        try:
            stats = import_shader_cache(Path(source))
        except (OSError, zipfile.BadZipFile) as ex:
            messagebox.showerror("Import failed", f"Could not read the shader cache archive:\n{ex}")
            return
        if not stats["titles"]:
            messagebox.showwarning("Nothing imported", "The archive contains no shader cache.")
            return
        note = ("" if not stats["gpu_skipped"] else
                f"\n{stats['gpu_skipped']} GPU-specific files were made for another GPU: the game rebuilds "
                "them for yours before the intro.")
        self.log(f"Shader cache imported from {source}: {stats['added']} new files, "
                 f"{stats['existing']} already present, {stats['gpu_skipped']} rebuilt for this GPU")
        messagebox.showinfo("Shader cache imported",
                            f"{stats['added']} new files merged ({stats['existing']} already present)."
                            f"{note}\n\nThe next launch prepares them before the intro.")

    # ------------------------------------------------------------- DLSS library (upstream 0.51)
    @staticmethod
    def dlss_user_dll() -> Path:
        return party_user_dir() / "dlss" / "nvngx_dlss.dll"

    def dlss_status(self) -> tuple:
        """(short status for the DLSS row, its explanation for the row's tooltip)."""
        def found(name):
            return ((party_user_dir() / "dlss" / name).is_file() or (APP_DIR / "out" / name).is_file()
                    or (APP_DIR / name).is_file())
        fg = found("nvngx_dlssg.dll")
        fg_detail = (" NVIDIA's frame generation runtime (nvngx_dlssg.dll) was found."
                     if fg else " No frame generation runtime (nvngx_dlssg.dll) was found.")
        if self.dlss_user_dll().is_file():
            short, detail = "your own", "Now: your own library (user\\dlss\\nvngx_dlss.dll) is used."
        elif (APP_DIR / "out" / "nvngx_dlss.dll").is_file() or (APP_DIR / "nvngx_dlss.dll").is_file():
            short, detail = "bundled", "Now: the bundled library next to bbport.exe is used."
        else:
            return "none (FSR used)", "Now: no DLSS library was found; DLSS falls back to FSR."
        return short + (" + FG" if fg else ""), detail + fg_detail

    def update_dlss_status(self):
        short, detail = self.dlss_status()
        self.dlss_var.set(short)
        for tip in getattr(self, "dlss_tips", []):
            tip.text = self.dlss_base_tip + "\n\n" + detail

    def choose_dlss_dll(self):
        # nvngx_dlss.dll (Super Resolution) or nvngx_dlssg.dll (frame generation), kept under its
        # own name in user\dlss.
        chosen = filedialog.askopenfilename(title="Select NVIDIA's nvngx_dlss.dll or nvngx_dlssg.dll",
                                            filetypes=[("NVIDIA DLSS", "nvngx_dlss.dll nvngx_dlssg.dll"),
                                                       ("DLL", "*.dll")])
        if not chosen:
            return
        target = self.dlss_user_dll()
        if Path(chosen).name.lower() == "nvngx_dlssg.dll":
            target = target.with_name("nvngx_dlssg.dll")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copyfile(chosen, target)
            self.log(f"[DLSS] {chosen} copied to {target}")
        except OSError as e:
            self.log(f"[ERROR] Could not copy the DLSS library: {e}")
        self.update_dlss_status()

    def remove_dlss_dll(self):
        try:
            self.dlss_user_dll().unlink(missing_ok=True)
            self.dlss_user_dll().with_name("nvngx_dlssg.dll").unlink(missing_ok=True)
            self.log("[DLSS] Your own DLSS library removed; the bundled one is used")
        except OSError as e:
            self.log(f"[ERROR] Could not remove the DLSS library: {e}")
        self.update_dlss_status()

    def reset_shader_cache(self):
        """Delete the pipeline cache: a damaged entry draws parts of an area wrong until then."""
        if self.proc is not None and self.proc.poll() is None:
            messagebox.showinfo("Reset shader cache", "Close the game first.")
            return
        cache_dir = shader_cache_root()
        files = [p for p in cache_dir.rglob("*") if p.is_file()] if cache_dir.is_dir() else []
        if not files:
            messagebox.showinfo("Reset shader cache", "The shader cache is already empty.")
            return
        if not messagebox.askyesno(
                "Reset shader cache",
                f"Delete the shader cache ({len(files)} files in {cache_dir})?\n\n"
                "Use it when an area is drawn wrong (missing or broken textures) on this PC "
                "but not on others. The game compiles the shaders again while you play: a few "
                "more stutters the first time each area is visited."):
            return
        try:
            shutil.rmtree(cache_dir)
        except OSError as ex:
            messagebox.showerror("Reset shader cache", f"Could not delete {cache_dir}:\n{ex}")
            return
        self.log(f"[CACHE] Shader cache deleted ({len(files)} files); it is rebuilt while playing.")

    # ------------------------------------------------------------- actions
    def browse_eboot(self):
        current = resolve_game_dir(self.eboot_var.get()) if self.eboot_var.get().strip() else None
        start = current or (DEFAULT_GAME if DEFAULT_GAME.exists() else Path("D:/"))
        chosen = filedialog.askopenfilename(
            title="Select Bloodborne eboot.bin or eboot.elf",
            filetypes=[("PS4 Executable (eboot.bin, eboot.elf)", "*.bin *.elf"), ("All files", "*.*")],
            initialdir=str(start),
        )
        if chosen:
            chosen = os.path.normpath(chosen)
            self.eboot_var.set(chosen)
            self.log(f"Selected executable: {chosen}")

    def verify_prelaunch(self, game_dir: Path) -> tuple[bool, str, list[str]]:
        """Verify that game directory, EBOOT, compiled source binaries, and scripts are ready."""
        details = []

        # 1. Game directory and eboot.bin
        eboot_path = find_eboot(game_dir)
        if eboot_path is None:
            return False, f"Missing eboot.bin in game directory:\n{game_dir}\n\nPlease ensure your dumped game folder contains eboot.bin (or eboot.elf).", details
        eboot_size = eboot_path.stat().st_size
        if eboot_size == 0:
            return False, f"{eboot_path.name} is empty (0 bytes) in:\n{eboot_path}", details
        eboot_mb = eboot_size / (1024 * 1024)
        details.append(f"[OK] Game executable: {eboot_path.name} ({eboot_mb:.1f} MiB)")

        # 1b. Game Title & Version verification (any retail release, 1.09)
        try:
            import sys
            scripts_dir = str(APP_DIR / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import game_check
            chk = game_check.problem(str(game_dir), cache=APP_DIR / "out" / "game_check.json")
            if chk:
                kind, title, version = chk
                explanation = game_check.explain(kind, title, version)
                if kind == "damaged_files":
                    # The right game, broken by the extraction tool (issue #81): the game would
                    # hang while loading its shaders.
                    return False, (
                        f"Game File Verification Failed (damaged extraction):\n\n"
                        f"{explanation}\n\n"
                        f"Check every file: python scripts\\game_check.py \"{game_dir}\"\n"
                        f"To bypass (not recommended): set environment variable BB_SKIP_GAME_CHECK=1."
                    ), details
                return False, (
                    f"Game File Verification Failed ({kind}):\n\n"
                    f"{explanation}\n\n"
                    f"Expected: a retail Bloodborne release (any region, e.g. CUSA03173 or CUSA00900) with Update 1.09 merged.\n"
                    f"Why blocked: Upstream port patches and memory hooks rely strictly on the 1.09 executable layout.\n"
                    f"To bypass (not recommended): set environment variable BB_SKIP_GAME_CHECK=1."
                ), details
            else:
                details.append("[OK] Game Title & Version: Bloodborne v1.09 verified")
        except Exception as e:
            details.append(f"[NOTE] Game version check check skipped: {e}")

        # 2. Check for game asset directory if present
        dvdroot = game_dir / "dvdroot_ps4"
        if dvdroot.is_dir():
            details.append("[OK] Game asset directory: dvdroot_ps4 detected")
        else:
            details.append("[NOTE] dvdroot_ps4 not detected directly under game root (custom layout or loose files)")

        # 3. Launcher script
        if not RUN_BAT.exists():
            return False, f"Launcher script run.bat not found in:\n{APP_DIR}", details
        details.append("[OK] Launcher script: run.bat ready")

        # 4. Compiled bbport.exe
        bbport_exe = APP_DIR / "out" / "bbport.exe"
        if not bbport_exe.is_file():
            return False, (
                f"Compiled game executable 'bbport.exe' was not found in:\n{bbport_exe}\n\n"
                "The source code has not been compiled yet.\n"
                "Please run 'build.bat' in the project directory to compile the project before launching."
            ), details
        bbport_stat = bbport_exe.stat()
        if bbport_stat.st_size == 0:
            return False, f"Compiled 'bbport.exe' is empty (0 bytes) in:\n{bbport_exe}", details
        bbport_time = datetime.fromtimestamp(bbport_stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        details.append(f"[OK] Compiled binary: bbport.exe ({bbport_stat.st_size / (1024*1024):.1f} MiB, built {bbport_time})")

        # 5. GPU subsystem
        bbgpu_dll = APP_DIR / "out" / "bbgpu.dll"
        libbbgpu_a = APP_DIR / "out" / "gpu" / "libbbgpu.a"
        if bbgpu_dll.is_file():
            bbgpu_stat = bbgpu_dll.stat()
            bbgpu_time = datetime.fromtimestamp(bbgpu_stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            details.append(f"[OK] GPU library: bbgpu.dll ({bbgpu_stat.st_size / (1024*1024):.1f} MiB, built {bbgpu_time})")
        elif libbbgpu_a.is_file():
            gpu_stat = libbbgpu_a.stat()
            gpu_time = datetime.fromtimestamp(gpu_stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            details.append(f"[OK] GPU subsystem: statically linked via libbbgpu.a ({gpu_stat.st_size / (1024*1024):.1f} MiB, built {gpu_time})")
        else:
            details.append("[OK] GPU subsystem: statically linked into bbport.exe")

        # 6. Critical runtime libraries staged in out/
        sdl3_dll = APP_DIR / "out" / "SDL3.dll"
        if sdl3_dll.is_file():
            details.append("[OK] Runtime library: out/SDL3.dll staged")
        else:
            details.append("[WARN] Runtime library: out/SDL3.dll not staged in out/")

        # 6. Patches script
        patches_py = APP_DIR / "scripts" / "patches.py"
        if not patches_py.is_file():
            return False, f"Game patch script not found at:\n{patches_py}", details
        details.append("[OK] Patch engine: scripts/patches.py ready")

        # 7. Check Vulkan driver runtime
        try:
            import ctypes
            ctypes.CDLL("vulkan-1.dll")
            details.append("[OK] Vulkan runtime: vulkan-1.dll loaded successfully")
        except OSError:
            details.append("[WARN] Vulkan runtime: vulkan-1.dll not found in standard system paths")

        return True, "", details

    def manual_verify_setup(self):
        target = self.eboot_var.get().strip()
        if not target:
            messagebox.showerror("Error", "Please select eboot.bin or the game folder first.")
            return

        game_dir = resolve_game_dir(target)
        if game_dir is None:
            messagebox.showerror("Invalid Path", f"Could not find eboot.bin or eboot.elf in:\n{target}")
            return

        self.log("--- Running Pre-Launch Verification Check ---")
        ready, err_msg, details = self.verify_prelaunch(game_dir)
        for line in details:
            self.log(f"  {line}")

        if ready:
            self.log("[PRE-LAUNCH] All checks PASSED! System and game files are ready.")
            messagebox.showinfo("Verification Passed", "All components are ready for launch!\n\n" + "\n".join(details))
        else:
            self.log(f"[PRE-LAUNCH ERROR] {err_msg.splitlines()[0]}")
            messagebox.showerror("Pre-Launch Verification Failed", err_msg)

    def warn_unclean_eboot(self, game_dir):
        """With the game check bypassed (BB_SKIP_GAME_CHECK=1), a modified eboot.bin starts but the
        port cannot patch it: a warning, the launch goes on (from Supermedo/bloodborne_pc 155a270b,
        where it was only in the log)."""
        if os.environ.get("BB_SKIP_GAME_CHECK") != "1":
            return  # verify_prelaunch already refused it
        try:
            scripts_dir = str(APP_DIR / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import game_check
            clean = game_check.eboot_clean(str(game_dir))
        except Exception as ex:
            self.log(f"[PRE-LAUNCH] eboot.bin check skipped: {ex}")
            return
        if clean is not False:
            return
        text = ("Your eboot.bin is not the clean 1.09 one (modified, or from another dump). "
                + game_check.UNCLEAN_EBOOT_EFFECTS[0].upper() + game_check.UNCLEAN_EBOOT_EFFECTS[1:]
                + ".\n\nReplace eboot.bin with the one from an unmodified 1.09 update.")
        self.log(f"[PRE-LAUNCH WARNING] {text.splitlines()[0]}")
        messagebox.showwarning("Bloodborne", text)

    def blocked_by_running_instance(self) -> bool:
        """True while another bbport.exe is alive: a second copy exhausts RAM and VRAM.

        The launch stays blocked until the old process is gone, closed by hand or terminated here.
        """
        found = running_instances()
        if not found:
            return False
        lines = "\n".join(bb_guard.describe(i) for i in found)
        self.log(f"[PRE-LAUNCH] bbport.exe is already running ({lines.replace(chr(10), '; ')})")
        if not messagebox.askyesno(
                "Bloodborne is already running",
                f"bbport.exe is still running:\n\n{lines}\n\n"
                "A second copy would run out of memory, so the launch is blocked until it is gone.\n"
                "Terminate it now and continue?",
                icon="warning"):
            self.log("[PRE-LAUNCH] Launch cancelled: close the running bbport.exe first.")
            return True
        survivors = [i.pid for i in found if not bb_guard.terminate(i.pid)]
        if survivors:
            self.log(f"[PRE-LAUNCH ERROR] Could not terminate PID {', '.join(map(str, survivors))}")
            messagebox.showerror(
                "Cannot terminate bbport.exe",
                f"PID {', '.join(map(str, survivors))} did not exit (stuck in the GPU driver?).\n"
                "End it in Task Manager or restart Windows, then launch again.")
            return True
        self.log("[PRE-LAUNCH] Old bbport.exe terminated.")
        return False

    def log_coop_check(self, game_dir: Path):
        """Party on: scripts/coop_check.py's lines and fingerprint in the launcher log before the start. Log only: it
        never stops a launch (verify_prelaunch already refuses a wrong game)."""
        mode = self.party_mode()
        if mode not in ("host", "join"):
            return
        port = party_port(self.party_port_var.get())  # tk variable: read here, on the UI thread

        def work():
            # The check hashes the whole eboot image, decodes the party saves and binds the party port: seconds of
            # work that must not freeze the window when PLAY is pressed, so it runs here and reports through the log queue.
            try:
                scripts_dir = str(APP_DIR / "scripts")
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                import coop_check
                result = coop_check.run(str(game_dir), str(APP_DIR / "user"), APP_DIR / "out", port, APP_DIR)
                self.log_queue.put(f"[CO-OP CHECK] fingerprint: {coop_check.fingerprint_line(result['fingerprint'])}")
                for check in result["checks"]:
                    self.log_queue.put(f"[CO-OP CHECK] [{check['status'].upper()}] {check['id']}: {check['what']}")
                    if check["fix"] and check["status"] in (coop_check.WARN, coop_check.FAIL):
                        self.log_queue.put(f"[CO-OP CHECK]        fix: {check['fix']}")
            except Exception as ex:  # a report only
                self.log_queue.put(f"[CO-OP CHECK] skipped: {ex}")
        threading.Thread(target=work, daemon=True, name="coop-check").start()

    def warn_patch_party_overlap(self):
        """Party on: log the enabled patches that write the same bytes as a "Party: " patch (e.g. a 60 FPS++ of another
        patch list vs "Party: Fast rejoin"). The party patches win at build time; the player should know."""
        if str(self.settings.get("party_mode", "") or "") not in ("host", "join"):
            return
        try:
            scripts_dir = str(APP_DIR / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import patches as patches_mod
            hits = patches_mod.party_overlap_report(APP_DIR / "patches" / "Bloodborne.xml",
                                                    list(self.current_settings().get("enabled_patches", [])))
        except Exception as ex:  # a warning only
            self.log(f"[PATCHES] Party overlap check skipped: {ex}")
            return
        for name, party in hits:
            self.log(f"[PATCHES] WARNING: '{name}' writes the same game bytes as {', '.join(party)}. In a party the party "
                     f"patch wins on those bytes; if joining or the Chalice Dungeons misbehave, turn '{name}' off on every PC.")

    def apply_host_options(self, env: dict):
        """0.7.8: a join starts with the host's Max players / Guest lamps / Headstones / Guest services / Shared
        drop roll: the ones its announcement told (this launch only), else the ones a refused join left in
        user\\party_adopt.txt (read once). Your saved settings are not changed."""
        if self.party_mode() != "join" or not env.get("BB_PARTY"):
            return
        adopt = dict(self._adopt_env or {})
        path = party_user_dir() / "party_adopt.txt"
        if not adopt:
            try:
                if path.is_file() and datetime.now().timestamp() - path.stat().st_mtime <= PARTY_ADOPT_MAX_AGE_S:
                    adopt = parse_party_adopt(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                adopt = {}
        if adopt:
            changed = adopt_summary(adopt, env)
            for key, val in adopt.items():
                env[key] = val
            if adopt.get("BB_PARTY_MAX") in ("5", "6"):  # the host's 5 / 6 players: this start takes it, nothing is saved
                env["BB_PARTY_LARGE"] = "2" if adopt["BB_PARTY_MAX"] == "6" else "1"
            self.log("[PARTY] Joining with the host's options for this start: "
                     + (changed if changed else "same as yours") + " (your saved settings stay as they are).")
        try:
            path.unlink()  # read once
        except OSError:
            pass

    def launch_game(self, warper: bool = False):
        if self.proc is not None:
            return
        self._warper_run = warper

        if self.blocked_by_running_instance():
            return

        target = self.eboot_var.get().strip()
        if not target:
            messagebox.showerror("Error", "Please select eboot.bin or the game folder first.")
            return

        game_dir = resolve_game_dir(target)
        if game_dir is None:
            messagebox.showerror("Invalid Path", f"Could not find eboot.bin or eboot.elf in:\n{target}")
            return

        party_problems = [] if warper else self.party_problems()
        if party_problems:
            self.notebook.select(self.party_tab.page)
            messagebox.showerror("Party settings", "Fix the Party tab before launching:\n\n"
                                 + "\n".join(party_problems))
            return

        ready, err_msg, details = self.verify_prelaunch(game_dir)
        if not ready:
            self.log(f"[PRE-LAUNCH ERROR] Verification failed: {err_msg.splitlines()[0]}")
            messagebox.showerror("Pre-Launch Verification Failed", err_msg)
            return

        self.start_glyphdb_fetch()  # Noxde's glyph list, only with its checkbox on (background)
        self.log("[PRE-LAUNCH] Pre-flight verification passed:")
        for line in details:
            self.log(f"  {line}")
        self.warn_unclean_eboot(game_dir)
        self.warn_patch_party_overlap()
        if not warper:
            self.log_coop_check(game_dir)
        for name, stats in import_dropped_caches():
            if stats is None:
                self.log(f"Shader cache {name} in {cache_import_dir()}: not a cache archive (renamed .bad)")
            else:
                self.log(f"Shader cache {name} from {cache_import_dir()} merged: {stats['added']} new files, "
                         f"{stats['existing']} already present, {stats['gpu_skipped']} made for another GPU"
                         + (f" (GPU part used: {', '.join(stats['gpu_used'])})" if stats["gpu_used"] else ""))

        env = os.environ.copy()
        env["BB_FROM_LAUNCHER"] = "1"  # run.bat: do not reload launcher_settings.json
        # run.bat uses the Python running the launcher (3.10+ already), not its own search
        # (from Mrsuss60/bloodborne_pc_windows_port 1af887a). pythonw has no console output.
        py = Path(sys.executable)
        if py.name.lower() == "pythonw.exe" and (py.parent / "python.exe").exists():
            py = py.parent / "python.exe"
        if py.resolve().parent == APP_DIR / "python":
            # The release's bundled python\ folder: always hand run.bat that one (a PYTHON set in the
            # user's environment would otherwise win), and never write __pycache__ into it.
            env["PYTHON"] = str(py)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env.pop("PYTHONHOME", None)
            env.pop("PYTHONPATH", None)
        else:
            env.setdefault("PYTHON", str(py))
        for key, value in settings_env(self.current_settings()).items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        env["BB_GAME_DIR"] = str(game_dir)
        if not warper:
            self.apply_host_options(env)
        if self._vpn_join_addr and self.party_mode() == "join":
            env["BB_PARTY_CODE"] = self._vpn_join_addr  # a Nightwatch VPN lobby game: the address stays out of the UI
        if self._invade_launch and self.party_mode() == "join":
            env["BB_PARTY_INVADE"] = "1"      # this launch only: join as an invader, no password
            env.pop("BB_PARTY_PASSWORD", None)
            self.log("[PARTY] Starting as an invader (this start only): hostile to the host's party, no password sent.")
        if warper:
            warper_env(env, warper_paths())
        elif not self.offer_party_save_copy(env):
            self.log("[PARTY] Not started (party save copy cancelled).")
            return
        res_choice = self.res_var.get() if self.feat_res_scaling.get() else "Native (1080p, scaling off)"
        active_patches = sorted(list(self.enabled_patches))

        rotate_launcher_log()
        self.launch_time = datetime.now().timestamp()
        self._stop_requested = False
        try:
            self.log_fh = open(LOG_FILE, "w", encoding="utf-8")
        except OSError:
            self.log_fh = None

        features_str = (
            f"Features: FSR={'on' if self.feat_upscaler.get() else 'off'}, "
            f"ObjectMotion={'on' if self.feat_object_motion.get() else 'off'}, "
            f"Overlay={'on' if self.feat_overlay.get() else 'off'}, "
            f"FPSPatch={'on' if self.feat_fps_patch.get() else 'off'}, "
            f"FrameHooks={'on' if self.feat_frame_hooks.get() else 'off'}, "
            f"Mods={'on' if self.feat_mods.get() else 'off'}, "
            f"ResScaling={'on' if self.feat_res_scaling.get() else 'off'}, "
            f"Tracing={'on' if self.feat_tracing.get() else 'off'}, "
            f"Watchdog={'on' if self.feat_watchdog.get() else 'off'}, "
            f"DrawPrep={'on' if self.feat_draw_prep.get() else 'off'}, "
            f"WindowMode={self.window_mode_var.get()}, "
            f"OverlayPad={'on' if self.feat_overlay_pad.get() else 'off'}, "
            f"GameMenu={'on' if self.feat_game_menu.get() else 'off'}, "
            f"SkipOnlineChoice={'on' if self.feat_skip_network_choice.get() else 'off'}, "
            f"AsyncShaders={'on' if self.feat_async_shaders.get() else 'off'}, "
            f"GPL={'on' if self.feat_gpl.get() else 'off'}, "
            f"CompileIndicator={'on' if self.feat_compile_indicator.get() else 'off'}, "
            f"Precompile={'on' if self.feat_shader_precompile.get() else 'off'}, "
            f"Monitor={self.display_var.get()}, Controller={self.gamepad_var.get()}, "
            f"PreUpload={self.preupload_var.get()}, "
            f"FramesAhead={dict(FRAMES_AHEAD_CHOICES).get(self.frames_ahead_var.get(), '2')}"
        )

        self.hidden_count = 0
        self.log("=" * 50)
        self.log(f"Starting Bloodborne from: {game_dir}   [{datetime.now():%Y-%m-%d %H:%M:%S}]")
        self.log(f"FPS: {self.fps_var.get()} | Res: {res_choice} | Mods: {env['BB_MODS_ENABLED']}")
        self.log(features_str)
        self.log(f"XML Patches ({len(active_patches)} active): {', '.join(active_patches) if active_patches else 'None'}")
        if warper:
            self.log(f"World warper: building the shader cache on a copy of the save ({env['BB_USER_DIR']}); "
                     f"progress file {env['BB_WORLD_WARPER_STATE']}")
        elif env.get("BB_PARTY"):
            self.log(f"Party: {env['BB_PARTY']} | Name: {env['BB_PARTY_NAME']} | Port: {env['BB_PARTY_PORT']} | "
                     f"Max: {env['BB_PARTY_MAX']} | Auto: {env['BB_PARTY_AUTO']} | "
                     f"Seamless: {env['BB_PARTY_SEAMLESS']} | Save: {env['BB_PARTY_SAVE']} | "
                     f"UPnP: {env['BB_PARTY_UPNP']}"
                     + (f" | Code: {env['BB_PARTY_CODE']}" if env.get("BB_PARTY_CODE") else ""))
        else:
            self.log("Party: off")
        tracing_warning = party_tracing_warning(env.get("BB_PARTY") or "", self.feat_tracing.get())
        if tracing_warning:
            self.log(f"[WARNING] {tracing_warning}")
        self.log("=" * 50)

        cmd = ["cmd.exe", "/d", "/c", RUN_BAT.name] if os.name == "nt" else [str(RUN_BAT)]
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(APP_DIR),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW,
            )
        except Exception as ex:
            self.log(f"Launch Error: {ex}")
            self.proc = None
            self.close_log_file()
            return

        self.save_settings()
        self.launch_btn.config(state="disabled")
        self.warper_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        threading.Thread(target=self.reader_thread, args=(self.proc,), daemon=True).start()

    def reader_thread(self, proc: subprocess.Popen):
        try:
            for raw in iter(proc.stdout.readline, b""):
                self.log_queue.put(decode_line(raw).rstrip())
        except Exception as ex:
            self.log_queue.put(f"Launcher read error: {ex}")
        finally:
            try:
                proc.stdout.close()
            except OSError:
                pass
            self.log_queue.put(("exit", proc.wait()))

    def stop_game(self):
        proc = self.proc
        if proc is not None and proc.poll() is None and not getattr(self, "_stopping", False):
            self._stopping = True
            self._stop_requested = True  # a stopped game is no crash: no automatic support bundle
            self.stop_btn.config(state="disabled")

            def run():
                try:
                    stop_tree(proc, log=self.log_queue.put)
                finally:
                    self._stopping = False
            threading.Thread(target=run, daemon=True).start()

    def on_finished(self, rc: int):
        if self.hidden_count:
            self.log(f"({self.hidden_count} Vulkan warning lines hidden; full output is in launcher.log)")
        code = f"{rc}" if 0 <= rc < 256 else f"{rc} (0x{rc & 0xFFFFFFFF:08X})"
        self.log(f"Process finished with code: {code}")
        for instance in running_instances():
            self.log(f"[WARNING] bbport.exe is still running after the game ended "
                     f"({bb_guard.describe(instance)}); the next launch will ask to terminate it.")
        crashed = rc != 0 or new_crash_logs(getattr(self, "launch_time", None))
        self.proc = None
        self.close_log_file()
        if crashed and self.auto_support_bundle.get() and not getattr(self, "_stop_requested", False):
            self.write_support_bundle(None, note=f"automatic: the game ended with code {code}")
        self.launch_btn.config(state="normal")
        self.warper_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.refresh_game_settings(force=True)  # what was chosen in the game's menus
        self.after(1500, self.check_last_party_session)
        if getattr(self, "_warper_run", False):
            self._warper_run = False
            self.after(500, lambda: self.warper_finished(rc))

    # ---- World warper (Advanced > Shader cache builder) ----
    def build_shader_cache_warper(self):
        if self.proc is not None:
            messagebox.showinfo("World warper", "Close the game first.")
            return
        paths = warper_paths()
        progress = read_warper_progress(paths["state"])
        resume = False
        if paths["state"].is_file() and not progress["finished"] and (progress["done"] or progress["skipped"]):
            answer = messagebox.askyesnocancel(
                "World warper",
                f"A shader cache run stopped after {progress['done']} areas.\n\n"
                "Yes: continue it.\nNo: start over (a new copy of your save).")
            if answer is None:
                return
            resume = answer
        if not resume:
            if not messagebox.askokcancel(
                    "Build shader cache (world warper)",
                    "The game starts in a test mode that travels through every lamp and area by itself "
                    "(about 70 areas) and in each looks round, walks, uses the weapons and items and "
                    "fights a few enemies, so their shaders are compiled and cached.\n\n"
                    "- It takes a long time: about an hour. Leave the game window alone meanwhile.\n"
                    "- It plays on a COPY of your save folder (user\\world_warper\\savedata). Your own "
                    "saves are never changed.\n"
                    "- Stop cancels it; pressing this button again continues where it stopped.\n"
                    "- At the end the shader cache is exported as one .zip. It is made from the game's "
                    "shaders: share it only with people who own the game.\n\nStart?",
                    icon="warning"):
                return
        default = f"bloodborne_shader_cache_{datetime.now():%Y%m%d}.zip"
        target = filedialog.asksaveasfilename(title="Where to save the shader cache .zip at the end",
                                              defaultextension=".zip", initialfile=default,
                                              filetypes=[("Zip files", "*.zip")])
        if not target:
            return
        try:
            copied = prepare_warper_saves(paths, fresh=not resume)
        except FileNotFoundError:
            messagebox.showerror("World warper", "There is no save to copy yet (user\\savedata). Play past "
                                 "the opening first: the warper continues your save.")
            return
        except OSError as ex:
            messagebox.showerror("World warper", f"Could not copy the save folder:\n{ex}")
            return
        self.log(f"[WARPER] {'Continuing' if resume else 'Starting'} the shader cache run"
                 + (f" ({copied} save files copied to {paths['saves']})" if copied else "")
                 + f"; the .zip goes to {target}")
        self._warper_zip = Path(target)
        self._warper_restarts = 0
        self._warper_cancelled = False
        self.launch_game(warper=True)

    def warper_finished(self, rc: int):
        paths = warper_paths()
        progress = read_warper_progress(paths["state"])
        if progress["finished"]:
            try:
                count = export_shader_cache(self._warper_zip, shader_cache_root())
            except OSError as ex:
                self.log(f"[WARPER] Export failed: {ex}")
                messagebox.showerror("World warper", f"The run finished, but the export failed:\n{ex}")
                return
            self.log(f"[WARPER] Finished: {progress['done']} areas, {progress['skipped']} skipped, "
                     f"{progress['new_pipelines']} new pipelines; shader cache exported: {count} files -> "
                     f"{self._warper_zip}")
            messagebox.showinfo("World warper",
                                f"Done: {progress['done']} areas visited, {progress['new_pipelines']} new "
                                f"pipelines cached.\n\nThe shader cache was exported to:\n{self._warper_zip}\n\n"
                                "Share it only with people who own the game.")
            return
        if getattr(self, "_stop_requested", False):
            self.log(f"[WARPER] Stopped after {progress['done']} areas; press the button again to continue.")
            return
        self._warper_restarts += 1
        if self._warper_restarts > WARPER_MAX_RESTARTS:
            self.log(f"[WARPER] The game ended {WARPER_MAX_RESTARTS} times without finishing; stopped "
                     f"after {progress['done']} areas. Press the button again to continue.")
            return
        self.log(f"[WARPER] The game ended (code {rc}) after {progress['done']} areas; continuing "
                 f"(restart {self._warper_restarts} of {WARPER_MAX_RESTARTS}).")
        self.launch_game(warper=True)

    def save_support_bundle(self):
        """Advanced tab button: asks where, then writes the bundle in the background."""
        if support_bundle is None:
            messagebox.showerror("Support bundle", "scripts\\support_bundle.py is missing next to the launcher.")
            return
        default = support_bundle.default_zip_path(APP_DIR)
        path = filedialog.asksaveasfilename(title="Save support bundle", initialdir=str(default.parent),
                                            initialfile=default.name, defaultextension=".zip",
                                            filetypes=[("Zip files", "*.zip")])
        if path:
            self.write_support_bundle(Path(path), note="saved from the launcher")

    def write_support_bundle(self, path, note=""):
        """Writes the bundle on a thread (the GPU query and zipping take a few seconds); logs the result."""
        if support_bundle is None:
            self.log("[SUPPORT] scripts\\support_bundle.py is missing; no support bundle.")
            return
        target = Path(path) if path else support_bundle.default_zip_path(APP_DIR)
        settings = self.current_settings()
        self.log(f"[SUPPORT] Writing the support bundle {target} ...")

        def run():
            try:
                names = support_bundle.make_bundle(APP_DIR, target, settings=settings, note=note,
                                                   version=PORT_VERSION)
                self.log_queue.put(f"[SUPPORT] Support bundle saved: {target} ({len(names)} files). Send this "
                                   f"zip with your bug report; passwords, party codes and addresses are removed.")
                self.report_queue.put((target, settings.get("report_upload_url", "")))  # asked on the UI thread
            except Exception as ex:
                self.log_queue.put(f"[SUPPORT] Support bundle failed: {ex}")
        threading.Thread(target=run, daemon=True).start()

    def ask_report(self, target, url):
        """Opt-in upload (scripts/report_upload.py): only with an address in the settings, and only after a yes.
        Runs on the UI thread (poll_queue)."""
        url = (url or "").strip()
        if not url:
            return
        try:
            scripts_dir = str(APP_DIR / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import report_upload
            report_upload.check_url(url)
        except (ImportError, ValueError) as ex:
            self.log(f"[SUPPORT] Not sending the report: {ex}")
            return
        if not messagebox.askyesno("Send the report?",
                                   f"Send this support bundle to\n{url}\n\n{target}\n\nIt holds your logs and "
                                   "settings. Passwords, party codes, IP addresses and your Windows user name are removed, "
                                   "but the logs still hold the names of the players in your parties and the character "
                                   "names, and info.txt holds your hardware and Windows version (GPU, driver, memory). "
                                   "Saves and game files are never in it. Only send it to someone you trust with that."):
            return

        def send():
            try:
                name = report_upload.upload(url, target)
                self.log_queue.put(f"[SUPPORT] Report sent: {name}")
            except (OSError, ValueError) as ex:
                self.log_queue.put(f"[SUPPORT] Report not sent: {ex}")
        threading.Thread(target=send, daemon=True).start()

    def close_log_file(self):
        if self.log_fh:
            try:
                self.log_fh.close()
            except OSError:
                pass
            self.log_fh = None

    def on_close(self):
        if self.proc is not None and self.proc.poll() is None:
            if not messagebox.askokcancel("Quit", "Bloodborne is still running. Stop it and quit?"):
                return
            # Close the game normally first (up to 8 s), then quit; the window stays responsive.
            self.stop_game()
            self._quit_wait = 0

            def wait_then_quit():
                self._quit_wait += 1
                if (self.proc is not None and self.proc.poll() is None) and self._quit_wait < 100:
                    self.after(100, wait_then_quit)
                    return
                if self.proc is not None and self.proc.poll() is None:
                    kill_tree(self.proc)
                self.save_settings()
                self.destroy()
            self.after(100, wait_then_quit)
            return
        self.save_settings()
        self.destroy()


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--write-env":
        write_env_bat(Path(sys.argv[2]))
    else:
        if not acquire_single_instance():
            tk.Tk().withdraw()
            messagebox.showinfo("Bloodborne PC Launcher", "The launcher is already open.")
            sys.exit(0)
        BloodborneLauncher().mainloop()
