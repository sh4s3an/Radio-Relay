# Contributing

Thank you for helping. Bug reports and small, focused pull requests are welcome.

## Reporting a bug

Include your operating system, Python version, audio player, the Radio Relay version (`python radio_relay.py --version`), and the message shown in the terminal. Remove access tokens from any URL you share.

Report security problems as described in [SECURITY.md](SECURITY.md).

## Changing the code

- Keep Radio Relay a single script that needs only the Python standard library.
- Support Python 3.9 and newer.
- Add or update tests for behavior you change. Tests must run offline against local mock servers.
- Do not add telemetry, tracking, accounts, or requests to services unrelated to the selected station.
- Only add support for streams that are publicly offered. Do not add ways around logins, paywalls, or DRM.

Run the tests from the project folder:

```text
python -m unittest -v
```

GitHub Actions runs the same command on Windows, Linux, and macOS.

By contributing, you agree that your contribution is released under the [MIT License](LICENSE).
