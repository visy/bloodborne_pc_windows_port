### Fixed
- **A guest's own save keeps its own quest progress** (NW-79470ce) while summoned in a friend's world: the host's NPC
  quest steps used to be written over the guest's own NPC states (and could be saved by a quit to desktop or a window
  close), so NPCs seemed gone from the chapel. Now the guest's own NPC states stay in its save (the friend's world still
  shows the friend's), anything else that takes an own flag away while summoned is put back, and an NPC the guest had
  not met still follows the host. Off: `BB_PARTY_GUEST_KEEP_OWN=0`.
- **A guest's copy of the host's world no longer comes up empty after a warp during a re-join** (NW-3f9e317): the host's
  world is copied into the guest's game again once the map load has finished (doors, bosses, beasts as the host has them).
  Off: `BB_PARTY_MIRROR_AFTER_LOAD=0`.
