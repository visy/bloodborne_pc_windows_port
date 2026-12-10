### Fixed

- **A host with Radmin and the Nightwatch VPN both connected no longer locks out one of the two groups of friends**
  (NW-04fab46). With *Host over a VPN* on Auto the game used to take the Nightwatch tunnel whenever it was up and
  switch to tunnel-only mode, so friends on Radmin (and on the Internet code) could not join. Now the tunnel is the
  chosen address only when it is the only VPN up. With another VPN up too, that one stays the address in the codes and
  the Nightwatch tunnel address is shown beside it in the game log, the in-game Network line and the launcher's VPN
  row, so friends on the tunnel paste that address and everyone can land. A VPN that is installed but not connected is
  still ignored, and choosing a VPN by name or Off is unchanged. `BB_PARTY_VPN_PICK=0` brings back the old choice.
  See docs/party/nightwatch_vpn.md.
