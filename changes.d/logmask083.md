### Fixed

- **A network address at the end of a log line printed in pieces could reach the log unmasked** the log drain wrote out an unfinished last line as soon as it went idle, so an address split across two writes ("10." then "8.0.2") was masked in halves and went out whole. An unfinished line now waits 30 ms for the rest before it is written, and the exit flush still waits for it.
