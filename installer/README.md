# Radio Relay 1.1.0: quick start

You need Python 3.9 or newer and a radio player that accepts a custom stream URL.

## Install

1. Download `install.py` and `radio_relay.py` from the [v1.1.0 release](https://github.com/StealthyBedouin/Radio-Relay/releases/tag/v1.1.0) into the same folder.
2. In that folder, run:
   ```text
   python install.py
   ```
   Use `py` on Windows or `python3` on Linux and macOS if `python` is not found.

The installer prints where it put Radio Relay and how to start it. Use `--dir FOLDER` to choose another folder. It does not change your PATH or need administrator rights.

## Use

1. Start Radio Relay with the command the installer printed (on Windows, double-click `radio_relay.bat` in the install folder).
2. Paste a station webpage or stream URL.
3. In your radio player, add this station:
   ```text
   http://127.0.0.1:8765/stream
   ```
4. Keep Radio Relay running while you listen. Type `help` for commands or `q` to quit.

Stations can see your public IP address. Radio Relay does not make you anonymous. Use it only for streams you are allowed to listen to.

## Uninstall

Delete the install folder.
