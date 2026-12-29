# Changelog

## [1.1.0] - Unreleased

### Added

- Real local audio relay: the player receives audio from `127.0.0.1` instead of a redirect. HLS playlists are rewritten so that segments and keys are relayed too.
- M3U and PLS playlists, with fallback to the next entry when one fails.
- Discovery through relative and protocol-relative URLs, `<base>`, escaped URLs in scripts, extensionless `<audio>` sources, and audio links.
- Direct streams without a file extension, and older SHOUTcast (`ICY 200 OK`) servers.
- `start`, `stop`, `status`, and `help` commands; `--port`, `--version`, `--allow-private`, and a URL argument.
- Windows launcher `start_radio_relay.bat`.
- Offline tests, a GitHub Actions workflow, `SECURITY.md`, and `CONTRIBUTING.md`.

### Changed

- Destinations on localhost and private networks are now blocked unless `--allow-private` is given.
- System and environment HTTP proxy settings are no longer used, so that destination addresses can be checked.

### Fixed

- Extensionless live streams are no longer downloaded as if they were web pages.
- Relative links on redirected pages resolve against the final address.
- On Windows, a second program can no longer share the relay's port.
- Error messages no longer include stream URLs.

### Security

- Protection against redirect and DNS-rebinding attacks on local networks, checks on the local `Host` header, a fixed response-header list, and limits on connections and download sizes.
- Station content cannot run as a web page if a browser opens the local address.

## [1.0.0] - 2026-12-27

First public release.

- Accept station webpage URLs and direct supported stream URLs.
- Extract supported stream URLs from static HTML and supported `stream-player` iframes.
- Provide a local HTTP redirect endpoint for desktop radio players.
- Allow station switching from the terminal.
- Document supported URL patterns, token limitations, and local-network behavior.
