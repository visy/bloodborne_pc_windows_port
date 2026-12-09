### Added

- **Coverage-guided party fuzzing** (CLS_AMG) developers can build libFuzzer targets with
  AddressSanitizer and UBSan for the parsers of other players' data; saved crash inputs are replayed
  by the security test.

### Fixed

- **Party fuzzer under clang** (CLS_AMG) the fuzz builds now compile and run with clang on Windows.
- **Party tests in one command** (CLS_AMG) `scripts/run_party_tests.py` and `scripts/fuzz_party.py` run every party unit test and fuzz target.
