### Added

- **Loading log for a stuck loading screen** (launcher *Diagnostics > Loading log (stuck loading screen)*, off by default, `BB_LOAD_TRACE=1`): when a loading screen stays up for 40 seconds (`BB_LOAD_WATCH_S`), the log gets a report of what the load is waiting for (the game's load step, the file loader and unpacking threads, the world blocks and map parts not ready, the files it keeps opening). If a warp never finishes loading, turn it on, repeat the warp and send the log.
