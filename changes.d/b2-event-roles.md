### Fixed

- **B2 peer events checked their direction one op at a time** (CLS_AMG) only the kidnap and NG ops were refused when
  they came from the wrong side. The op a body is, and who may send it, are now one table (`party_b2_ops.h`) with a
  test; an op only a guest sends is dropped (and logged) when it comes from the host's slot, one only the host sends
  when it comes from a guest's. The slot is the link's own, not the game's session role. Nothing a real session sends
  changes. `BB_PARTY_B2_ROLES=0` turns the check off.
