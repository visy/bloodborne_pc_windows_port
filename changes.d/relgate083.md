### Changed
- Release tooling: `build_release.py` now builds and runs every native unit test after the build and stops the release when one fails or is missing (`--skip-native-tests` turns it off). The support-report receiver now reads the body before refusing a report (limit or full disk), so the sender gets the answer instead of a connection reset.
