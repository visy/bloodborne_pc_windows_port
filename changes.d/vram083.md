### Changed

- **Texture quality "Auto" now halves textures on 4 GB cards too** (small-VRAM FPS reports) Auto used to step down only at 3 GB of video memory or less, so the 3.16 GB, 3.87 GB and 4 GB cards of the reports kept full textures, filled their video memory in busy areas and the driver moved the rest into system memory (6-45 FPS until the next reload). Auto now halves up to 4.25 GB; a fixed Full / Half / Quarter choice is unchanged. `BB_AUTO_HALF_MAX_MB=3072` gives the old limit back.

### Fixed

- **Video memory stayed full on 3-4 GB cards because the texture cleanup watched the wrong size** (small-VRAM FPS reports) on cards up to 4 GB the cleanup took its limits from the card's total memory, but the driver only lets the game keep 2.6-3.4 GB of it (the system and desktop hold the rest), so old textures were only freed after the driver had already moved memory to system memory. The limits now come from what the driver gives the game at that moment. `BB_GC_LOW_HEAP=1` restores the old limits.
- **A new texture on a full card went to system memory instead of replacing an unused one** (small-VRAM FPS reports) when the card's budget was full the driver quietly placed the new texture in system memory, where the GPU read it over the PCIe bus every frame. Unused textures are now freed first and the texture is made in video memory; only when nothing can be freed does it go past the budget as before. `BB_VRAM_RECLAIM=0` restores the old behaviour.
