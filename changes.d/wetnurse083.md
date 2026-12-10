### Fixed

- **Mergo's Wet Nurse: the darkness phase in a party** (player report, wetnurse083) Her darkness is a short hit
  around her that marks each hunter it reaches, and the game reads that mark on its own player to tell her to fight
  as she does in the dark. When the hit reached some hunters and not others (most easily: the host dead and waiting
  for the fight to end, or a hunter out of its reach), the games disagreed and told her to enter and leave the
  darkness several times a second for as long as it lasted, so the phase did not play as it does alone, and the
  arena was dark on one screen and lit on another. The mark is now shared in the party: when her hit marks one
  hunter in the fight, every other game in the fight marks its own hunter at once, so the darkness starts and ends
  for everyone together and she fights as in single player. The same holds for any other boss whose script works
  this way (it is found from the running script). `BB_PARTY_FIGHT_FX=0` turns the sharing off.
