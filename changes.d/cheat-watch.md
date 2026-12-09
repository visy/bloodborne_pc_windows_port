### Added

- **Host option: log a member whose vitals no unmodified game shows** (CLS_AMG) *Log suspicious party vitals (host)*
  (System > Party Settings > My party: Chat & markers, launcher My Party tab, `party_cheat_watch`, off by default; env
  `BB_PARTY_CHEAT_WATCH=1`). When on, the host's log notes once per kind and member a Blood Echoes level over 544, a max
  HP over 5000 or a max stamina over 2000 as `party link: cheat watch (suspected|likely) ...`. The member's name is in that
  line. Report only: nobody is refused, kicked or banned. The limits follow the Yharnam Together team's cheat watch
  (shadNet, GPL-2.0-or-later), cut down to what a peer-to-peer host receives.
