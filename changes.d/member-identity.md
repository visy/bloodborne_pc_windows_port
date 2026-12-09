### Fixed

- **A name was enough to take a kept player's slot** (CLS_AMG) a joiner with no resume token took the slot of a
  member whose connection was gone just by using that member's name. Now only from the address that member last
  connected from (or, for a slot restored after a host restart, from anywhere). Anyone else gets "the name is
  already in the party".
- **A kicked player could rename and come back** (CLS_AMG) a kick now also bans the member's resume token and,
  when it is a public IPv4 address (not LAN, loopback, CGNAT or VPN), its address, for the rest of the session. That
  address ban reaches everybody behind the same public address (a household), and a guest whose public address changed
  while it was away must wait for its slot to time out before the name is free again. `BB_PARTY_MEMBER_IDENTITY=0` turns
  both changes off.
