# Security Policy

## Supported versions

Only the latest version on the default branch receives security fixes.

## Reporting a vulnerability

Please do not post exploit details, private URLs, or access tokens in a public issue.

1. If the repository's **Security** tab offers **Report a vulnerability**, use it. This sends a private report to the maintainers.
2. If that button is not available, open an issue that only asks the maintainers for a private way to report a security problem.

Include the Radio Relay version, your operating system and Python version, and the steps to reproduce the problem. Use a test server or redacted URLs.

This is a small volunteer project, so no response time is promised.

## Scope

In scope: `radio_relay.py` and the files shipped with it. Examples include:

- reaching localhost or private network addresses without `--allow-private`;
- using the local server to fetch URLs that did not come from the selected station;
- access from another computer, or from a web page, that the protections below should prevent;
- leaking signed URLs or other data to the console or to other parties.

Out of scope: station websites, streaming providers, audio players, and Python itself.

## Protections

- The server listens only on `127.0.0.1` and rejects requests whose `Host` header is not `127.0.0.1` or `localhost` with the right port.
- Every outgoing request and redirect is limited to HTTP or HTTPS. The host name is resolved once, every returned address must be public, and the connection is made to that checked address.
- HTTPS certificates are verified against the host name.
- HLS paths are random-keyed identifiers for URLs found in playlists. Clients cannot ask the relay to fetch an arbitrary URL.
- Only a fixed list of response headers is passed to the player. Cookies are never stored or forwarded.
- Responses are marked so that a web browser will not run station content as a page: non-media types are relabelled, with `Content-Security-Policy: sandbox` and `nosniff`.
- Page size, playlist size, redirect depth, simultaneous connections, and the HLS address table are limited.

## Known limitations

- Any program or user account on the same computer can use the local address while the relay runs. There is no password.
- Stream data is passed to your audio player unchanged. A malicious stream could target a flaw in the player, so keep it updated.
- Timeouts apply to each network operation. A server that sends response headers extremely slowly can delay a request for longer than the timeout.
- A network that translates public-looking addresses to internal ones (for example a custom NAT64 prefix) is outside what the address check can detect.
- `--allow-private` switches off the private-address protection. Use it only for local development.
- The project has not had an independent security audit.

## Disclosure

Please give the maintainers a reasonable chance to release a fix before publishing details. Fixes are noted in [CHANGELOG.md](CHANGELOG.md).
