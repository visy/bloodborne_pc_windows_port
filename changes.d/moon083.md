### Fixed
- **The Moon Presence's ending is reachable when the host falls in the same moment she does** (NW-caceb74). When the host's death
  was taken within seconds of the guests' killing blow, the game had no boss fight left to count it in, so the host was put
  up at its lamp instead of where it fell; the arena's fog wall (the boss room's wall, which the game takes down only on a
  load) then stood between the host and the tree, the ending never started and neither player could go back. Such a death
  now counts as one in the fight: the host waits until the defeat is saved and gets up in the arena, where the ending starts
  as usual. `BB_PARTY_HOST_DEATH_AFTER_KILL=0` switches the fix off (testing).
