### Added

- **Co-op hook site table** (CLS_AMG) the balance, progress, item, enemy AI, boss clear, story, NPC talk and drop roll hooks are now listed in one table with their
  offsets and original bytes. A test checks the table against the game's executable, the launcher's patch build warns
  when an enabled patch writes over a hook the co-op needs. No change in what is installed.
