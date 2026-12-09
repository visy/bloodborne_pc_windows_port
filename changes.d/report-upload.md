### Added

- **Opt-in report upload** (CLS_AMG) with `report_upload_url` set in `launcher_settings.json` (no default address, https
  only), the launcher offers to send a support bundle and asks every time. The question says what is in it: the logs
  still hold the names of the players in your parties and your character names, and `info.txt` your hardware and Windows
  version; passwords, party codes, addresses and your Windows user name are removed. `scripts/report_receiver.py`
  receives the reports; it checks every upload is a sane zip and, with `--trusted-proxy`, counts its hourly limit per
  sender behind a web server.
