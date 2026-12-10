### Changed

- **Fewer shader builds and upload stalls in play** (Supermedo/bloodborne_pc 4c59e630, preload083) The pipelines
  that carry object motion (the temporal upscalers) took the session's buffer addresses as constants inside the
  shader, so they were never kept in the shader cache and were built again at every start. They now take the
  addresses when the pipeline is made, so the start-up precompile preloads them; every cached variant of a loaded
  shader is loaded too, instead of being translated at the first draw that needs it (a burst of builds right after a
  load). On graphics cards with 7 GB of video memory or more (and 8 GB of RAM or more) the upload and scratch memory
  is also made at start-up, not while you play. The shader cache is rebuilt once at the first start. Switches (all
  on by default): `BB_MOTION_PRELOAD=0`, `BB_FILL_PERMUTATIONS=0`, `BB_STAGING_PREWARM=0`.
