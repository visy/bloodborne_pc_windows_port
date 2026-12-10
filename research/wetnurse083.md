# Mergo's Wet Nurse in a party: the darkness phase (wetnurse083, NW-00a8167)

Loopback, 2 players (host + guest), fresh test save, the host walks in, the guest takes the fog. Game ids below are
references for the hand-written notes; the fix reads everything it needs from the running script.

## The fight's parts

- Map m26_00. Three characters: the body (entity 2600800), the clone (2600801) and the HP pool (2600802, the boss
  bar). Event 12604802 links them: EMEVD 2004[33] (damage link) body -> pool and clone -> pool, 2004[12] makes the
  body and the clone immortal (data module +0x200 bit 0), 2004[28] sets the net update authority.
- The 2004 dispatcher is 0x17ba6a0: case 0x21 (the link) calls chr1's vfunc +0x6b8 with chr2's handle (chr2 +8),
  case 0xc writes the immortal bit. `ChrOfEntity` is 0x13C97A0. The SpEffect list of a chr is at +0x1C8 (node: id
  +0x40, next +0x58); ApplySpEffect is the chr's vfunc +0x3F0. The 2003 dispatcher is 0x17c0420 (case 5 fires a
  bullet from a chr: 0x1a40780 on chr +0x3b0 -> +0x60).

## What syncs (measured, 30 fps)

- A guest's R1 on the body lowers the body's link target, the pool, by the same amount on both games. The body
  itself stays at full HP on both (immortal, damage goes to the pool). The earlier lead ("the guest's damage does
  not reach the HP the host's AI reads, so the HP-weighted darkness act never comes") is wrong on both counts.
- A host write of the pool's HP shows on the guest's game.
- The body's SpEffect 5631 (set by the script) shows on both games whichever game's script set it.
- Her animations (3011 the cast) play on both games.

## How the darkness really works

- AI script 551000 (Lua 5.0 bytecode, disassembled). The darkness act is **Act08** (animation 3011), not the
  HP-weighted one: it sets Number1 = 1 and timer 2 = 120 s. Its weight is 15-20, zero while timer 0 (30 s, set when
  the AI first wakes) or timer 2 runs or while she is in the dark, and **100 when Number1 == 0, timer 0 is over and
  she is not in the dark**. So the first darkness comes 30-100 s into the fight whatever her HP is. Act09
  (animation 3012, weight 20 x (1 - HP rate), timer 1 = 20 s) is another attack. The HP rate the AI reads is the
  body's own (always 1.0: immortal), on the host as in single player.
- `EventRequest == 100` puts the AI in darkness mode (register R11 = 1; the weights of Act07 and Act12 are x R11).
- Animation 3011 runs behavior 255100700 -> **Bullet 551104**: life 0.1 s, hit radius 40 m, penetrates the map,
  SpEffect 5630 on what it hits (50 s). The body's own state is SpEffect 5631 (50 s, stateInfo 210 -> the darkness
  effect on her).
- Event **12604810** ("boss darkness") runs in every game for itself: `4[5]` waits until the *local player*
  (entity 10000) has SpEffect 5630 -> `2004[8]` puts 5631 on the body -> `2004[17]` AI command 100 -> waits until
  the local player has lost 5630 -> AI command 110 -> restarts. Event 12604840 (the clone's attack) needs flag
  12604803 (pool <= 70 %) and 5631 on the body. The same pattern is in the chalice copy of the fight (m29, event
  12904858).

## What does not sync (the bug)

The link between "a player was hit by the cast" and "the boss is in the dark" is read from each game's own player,
while the event itself moves in step on both games (measured with `BB_PARTY_EMEVD_TRACE_ALL=12604810`; where the
step is carried was not traced).

- Both players alive in reach: both get 5630 in the same frame (measured ~4.5 s after 3011 starts), each game runs
  the event once: command 100, 50 s later command 110. This is why the fight mostly works.
- **The players disagree** (one has 5630, the other does not): the event loops on both games for as long as the
  effect lasts: wait-has passes, 5631 on the body, command 100, wait-has-not passes, command 110, restart, about
  8 times a second. Counted over one 50 s darkness: 751 AI commands with the effect on the guest only and the host
  alive (run `guestfx`, `BB_PARTY_FIGHT_FX=0`), 980 over two darknesses with **the host dead in the boss limbo and
  her own cast** (run `hostdead`, fix off: the natural case, nothing put on anyone). Her AI is thrown in and out of
  darkness mode the whole time, so the phase does not play as alone. In that run the living guest's screen was
  dark and the dead host's (spectating) was lit.
- A dead player's chr does not take the cast's effect. `god` (chr +0x1E1 bit 14) does not stop it; a quickstep's
  frames were not tried.

## The fix (party_fightfx)

`gpu/shim/party/party_fightfx_rules.h` (pure, `tests/test_party_fightfx.cpp`), `party_fightfx.cpp`.

- The EMEVD dispatch hook (`seamless_rules.cpp`, `EmevdDispatch`) hands every `4[5]` to `NoteEffectWait`: a wait for
  an effect on entity 10000 that is followed within 3 records by `2004[17]` names a party-wide fight effect. No id
  table: both games learn 5630 from event 12604810 at the map's load.
- `Tick` (director tick): when such an effect comes on the local player while a boss bar is up, EVENT `fight_fx`
  goes to the host (a guest) or to all (the host); the host relays a guest's to the other guests. A receiver in the
  fight that knows the effect and does not have it applies it to its own player with the game's ApplySpEffect; the
  game's own script takes it from there (5631, AI command, the end 50 s later).
- A shared apply does not go out again (3 s after an own apply). `BB_PARTY_FIGHT_FX=0` turns it off.

Measured with the fix (smoke phase `wn`, 30 / 60 / 90 fps): effect on the guest -> on the host 0.01-0.3 s later,
one AI command 100 on the host 0.01-0.04 s after the guest's effect, both effects end within 0.2 s, one command
110. A dead host in the limbo takes the shared effect (the game's ApplySpEffect works on the dead chr) and the
event runs once (run `deadfx`, and `hostdead` with her own cast: one command where the fix-off run looped). Her own
next cast lands on both; each game then refuses the other's notice ("this player has it").

## Late members and the end (wetnurse083b)

- The origin (the game whose player got the effect from the boss) repeats the state every 4 s while it has it and the
  bar is up (`"st":1`); a member lacking it applies it (a game that has it ignores it silently; copies never repeat).
  Measured (phase `wnl`: the guest's player loses 5630 mid-darkness, as a late member would lack it): the guest has it
  back 2.7-3.4 s later. Without the end notice the copy lasted its full 50 s from the apply, 24 s past the original,
  and the games looped again in between (461 commands over the run); the origin now also sends the end (`"off":1`) and
  a copy is taken off with it (RemoveSpEffect): both end within 1 s, one command from the convergence to the end.
- Not measured: a real join / revive / fog entry (the harness's bar is up on the guest as soon as the host's is, so
  the fog entry is never "late"); the lacking effect is made with test aid `guest_mark=-5630`.
- The report's overlay "cropped ~5 % short of the right and bottom edges at 1920x1080": not reproduced. Windows of
  888x500, 1920x1080 at output_res 1920x1080 (scene render 1920x1080, upscaler off) and 2560x1080 at output_res
  2560x1080 (scene 2556x1080): the dark vignette reaches all four edges (edge columns / rows as dark as the interior).

## Open

- Which natural situation the reporter met is not known.
- A copy outlives a lost end notice by up to its own 50 s.
