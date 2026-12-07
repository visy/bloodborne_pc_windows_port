### Added

- **Co-op check** (CLS_AMG) `scripts/coop_check.py` checks the game files, the patches against the co-op hooks, the
  party save and the party port before a session, and prints a one-line fingerprint two players can compare to see
  what differs (`--compare`) before they launch. It only reads.
  With a party mode set, the launcher also logs these lines when PLAY is pressed (log only, it never stops a start).
