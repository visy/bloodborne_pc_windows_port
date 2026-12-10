### Fixed

- **Mergo's Wet Nurse: the darkness for a hunter who comes in, or gets up, while it is on** (wetnurse083b) The shared
  darkness was passed on only at the moment her hit marked a hunter, so a hunter who joined, got up or came through
  the fog while it was already on was left bright, and the games went back to telling her to enter and leave the
  darkness several times a second until her next hit. The hunter whose own hit marked them now repeats the state
  every few seconds while it lasts, so a late member takes it within seconds, and when the original runs out the
  copies are taken off at the same time instead of lingering for their own full length. A hunter who already has it
  ignores the repeat, and a copy never repeats, so the games do not keep sending to each other. `BB_PARTY_FIGHT_FX=0`
  still turns the sharing off.
