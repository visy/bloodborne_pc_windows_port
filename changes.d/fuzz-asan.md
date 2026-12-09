### Added

- **Coverage-guided party fuzzing** (CLS_AMG) developers can build libFuzzer targets with
  AddressSanitizer and UBSan for the parsers of other players' data; saved crash inputs are replayed
  by the security test.

### Fixed

- **Party fuzzer under clang** (CLS_AMG) the fuzz builds now compile and run with clang on Windows.
- **Party tests in one command and in CI** (CLS_AMG) `scripts/run_party_tests.py`, `scripts/fuzz_party.py` and a GitHub
  workflow running both.
