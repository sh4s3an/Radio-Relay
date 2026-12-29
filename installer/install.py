#!/usr/bin/env python3
"""Install Radio Relay for the current user. Standard library only."""

import argparse
import hashlib
import os
import shlex
import sys
import urllib.request
from pathlib import Path

VERSION = "1.1.0"
URL = ("https://github.com/StealthyBedouin/Radio-Relay/releases/download/"
       f"v{VERSION}/radio_relay.py")
# SHA-256 of radio_relay.py with LF line endings, as tagged.
SHA256 = "da508baa02143bba46a30bb330d4e81cdc495d5a508da84e66476930200fe86a"


def default_directory():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(base) / "RadioRelay"
    return Path.home() / ".local" / "share" / "radio-relay"


def read_program(local):
    """Return the verified program, from a local copy or the release download."""
    if local.is_file():
        data = local.read_bytes()
    else:
        print(f"Downloading {URL}")
        try:
            with urllib.request.urlopen(URL, timeout=30) as response:
                data = response.read(1024 * 1024)
        except OSError as error:
            raise SystemExit(
                f"Download failed: {error}\n"
                f"Download radio_relay.py from the v{VERSION} release page, "
                "put it next to install.py, and run this again.")
    data = data.replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit(f"radio_relay.py does not match version {VERSION}. "
                         "Nothing was installed.")
    return data


def write_launcher(directory):
    program = directory / "radio_relay.py"
    if os.name == "nt":
        launcher = directory / "radio_relay.bat"
        python = sys.executable.replace("%", "%%")
        # cmd.exe reads batch files in the console's OEM code page.
        launcher.write_text(
            f'@echo off\n"{python}" "%~dp0radio_relay.py" %*\n'
            "if errorlevel 1 pause\n", encoding="oem")
    else:
        launcher = directory / "radio-relay"
        launcher.write_text(
            f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
            f'{shlex.quote(str(program))} "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return launcher


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"Install Radio Relay {VERSION}.")
    parser.add_argument("--dir", type=Path, default=default_directory(),
                        help="install folder (default: %(default)s)")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 9):
        raise SystemExit("Radio Relay needs Python 3.9 or newer.")

    data = read_program(Path(__file__).resolve().with_name("radio_relay.py"))
    directory = args.dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "radio_relay.py").write_bytes(data)
    launcher = write_launcher(directory)
    print(f"Installed Radio Relay {VERSION} in {directory}")
    print(f"Start it with: {launcher}")


if __name__ == "__main__":
    main()
