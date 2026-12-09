### Fixed
- **Invaders refused by level at the title screen** (vladtepes22) a player who connected from the title was judged by
  the title's placeholder level (10) and refused by a high-level host before picking a character. The level is now
  only sent once a character is loaded; the in-world level check still holds the host's range.
