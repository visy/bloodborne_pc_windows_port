### Fixed

- **A party link frame could be 16 MiB whatever it was** (CLS_AMG) a ping, an ack, a roster or a vitals frame from a peer
  was allowed as much as an event. Each frame type now has its own bound (a ping 64 bytes, a roster 16 KiB, a command
  256 KiB, an RPC 4 MiB); events and progress keep 16 MiB. A frame over its bound drops the connection as a bad length does. `BB_PARTY_FRAME_LIMITS=0` turns the new bounds off.
