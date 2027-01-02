<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/user-attachments/assets/043cee8f-247e-41b9-85ec-d28ad2e508ef" />
    <source media="(prefers-color-scheme: light)" srcset="https://github.com/user-attachments/assets/deb5dedc-9518-423f-b8e4-ecadcfeb47f4" />
    <img width="512" height="512" alt="Radio Relay Logo" src="https://github.com/user-attachments/assets/deb5dedc-9518-423f-b8e4-ecadcfeb47f4" />
  </picture>

  <h1>*Radio Relay_</h1>

  <p>
    <strong>A lightweight, dependency-free Python tool that resolves online radio stream URLs and serves them locally to desktop radio players.</strong>
  </p>

  <p>
    <img alt="Version 1.1.0" src="https://img.shields.io/badge/version-1.1.0-181717?style=flat-square" />
    <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-181717?style=flat-square&logo=python&logoColor=white" />
    <img alt="Zero Dependencies" src="https://img.shields.io/badge/dependencies-none-181717?style=flat-square" />
    <img alt="MIT License" src="https://img.shields.io/badge/license-MIT-181717?style=flat-square" />
  </p>

  <p>
    <a href="#how-it-works-under-the-hood">How It Works</a> ·
    <a href="#run-it">Quick Start</a> ·
    <a href="#supported-url-patterns">Supported Streams</a> ·
    <a href="#network-and-privacy">Privacy & Security</a>
  </p>

  <sub>Built with AI assistance.</sub>

</div>


---

## Reason of creation:

I wanted to add more radio stations to Traydio, but some were not easy to find or add using custom stream URLs. So I started exploring their websites using Firefox Developer Tools, inspecting network requests, HTML elements, and embedded players.

I discovered one station's RadioJar stream through network requests, while another used HLS streaming. By inspecting its embedded iframe and viewing its page source, I managed to find the master playlist. After getting both stations working, I realized some stream links contained temporary access tokens that could expire.

I wondered: **why not automate the whole process?**

And so, this tool was bestowed upon this earth.

## How it works under the hood:

1. Enter a station webpage URL, a stream URL, or a playlist URL in the terminal.
2. **Radio Relay** looks for a stream in the page and follows `stream-player` iframes.
3. It starts a local HTTP server at `127.0.0.1:8765`.
4. Add `http://127.0.0.1:8765/stream` to your **radio player.** (if it supports URLs.)
5. When the player requests `/stream`, **Radio Relay** looks up the stream, connects to it, and passes the audio through to your player.

**Radio Relay** does **not** record or convert the audio. It passes the data along in small chunks as it arrives, and the streaming server talks to Radio Relay instead of your player.

## Features

- Finds streams in station pages, including relative links, URLs inside scripts, and embedded `stream-player` pages.
- Accepts direct MP3, AAC, Ogg, HLS (`.m3u8`), M3U, and PLS URLs, including live streams without a file extension and older SHOUTcast servers.
- Tries the next stream when one in the list fails.
- Relays HLS variants, segments, and keys, not only the first playlist.
- Re-reads the station page to pick up fresh temporary tokens.
- Small terminal interface to choose, start, stop, and check the relay.

## Requirements (3):

- Python 3.9 or newer
- An internet connection
- A desktop radio player that accepts a custom HTTP stream URL

No third-party Python packages are required.

## Run it:

1. Download this repository as a ZIP and extract it, or clone it:
   ```text
   git clone https://github.com/StealthyBedouin/Radio-Relay.git
   cd Radio-Relay
   ```
2. Check your Python version (3.9 or newer):
   ```text
   python --version
   ```
3. Run it:
   ```text
   python radio_relay.py
   ```
   On Linux and macOS, use `python3` if `python` is not found. On Windows you can also double-click `start_radio_relay.bat`.
4. Paste a station webpage URL or stream URL when prompted.
5. Add this local address to your desktop radio player as a custom station to tune in:
   ```text
   http://127.0.0.1:8765/stream
   ```
6. Keep **Radio Relay** running while listening. To switch stations, paste another station URL into the terminal, then stop and play the station again in your player.
7. Enter `q` to quit.

There is nothing to install. To update, download or pull the newer version; to remove it, delete the folder.

### Commands

| Type this | What happens |
|---|---|
| a URL | Selects the station and starts the relay |
| `start` | Starts the relay again with the current station |
| `stop` | Stops the relay and disconnects players |
| `status` | Shows the relay state, address, and station host name |
| `help` | Lists the commands |
| `q`, `quit`, `exit` | Quits (Ctrl+C also works) |

### Options

```text
python radio_relay.py [url] [--port N] [--allow-private] [--version]
```

- `url` selects a station at startup. Put it in quotes if it contains `&`.
- `--port N` uses another local port; use the same number in your player.
- `--allow-private` permits stations on your own computer or local network. It turns off an important protection, so use it only for local development.

## Supported URL patterns

- Direct `.m3u8`, `.mp3`, and `.aac` URLs.
- Direct URLs hosted on `radiojar.com` or its subdomains.
- `.m3u` and `.pls` playlists, and URLs that answer with audio or a playlist.
- Stream URLs found in static HTML `source`, `audio`, `video`, and `embed` elements, or written in the page's scripts.
- Pages that embed a `stream-player` iframe containing a supported stream URL.
- Links to audio or playlist files, when nothing else is found on the page.

This is **not** a universal radio extractor. A website may require JavaScript, authentication, a private API, or a player structure that **Radio Relay** does not understand. It does not handle DRM, DASH, XSPF, ASX, or HLS `EXT-X-DEFINE` variables. Use it only for streams you are allowed to listen to.

## Token and playback limitations

- **Radio Relay** fetches the selected webpage again when the player requests `/stream`. This can obtain a fresh signed URL when the webpage generates one during that request. HLS playlist refreshes reuse the result for up to 60 seconds.
- Refreshing is not guaranteed. It depends on how the station website and streaming provider issue their URLs. If an HLS station stops after its token expires, stop and play it again.
- A direct stream URL is used as supplied. If it contains an expired token, **Radio Relay** cannot refresh it unless you enter the webpage that generates a fresh URL.
- Your player must support the stream's format, including HLS for HLS stations. **Radio Relay** does not convert audio.
- If a live stream drops, press play again in your player.
- The local address only works while **Radio Relay** is running on the same computer.
- Up to 16 connections are served at once.

## Network and privacy

**What it connects to:** only the hosts needed for the station you choose: the URL you enter and the players, playlists, redirects, streams, segments, and keys that lead from it. These can include third parties such as streaming CDNs. Host names are looked up with your system's DNS.

**What others see:** station and streaming servers see your **public IP address**, as they would if you opened them in a browser. **Radio Relay does not make you anonymous.** It sends a browser-like `User-Agent`, and passes on only your player's `Range` and stream-title (`Icy-MetaData`) requests. It does not use your system's HTTP proxy settings (a system-wide VPN still applies).

**What it does not do:** no telemetry, analytics, tracking, geolocation, or accounts, and nothing is sent to the Collective of Good or any other third party of its own. It saves no station URLs, stream links, or cookies to disk, and does not print signed stream URLs.

**Protections:** the server listens only on `127.0.0.1` (loopback), so other computers cannot reach it, and requests with an unexpected `Host` header are refused. Station pages cannot make it connect to your computer or local network unless you use `--allow-private`. Other programs on your computer can use the local address while it runs. Only enter station URLs from websites you trust. See [SECURITY.md](SECURITY.md).

## Troubleshooting

| Problem | What to try |
|---|---|
| `No supported stream URL was found` | The page may build its player with JavaScript. Find the stream URL in your browser's developer tools (Network tab) and paste that. |
| Player shows an error | A direct URL is only contacted when the player connects. Read the `[Relay]` message in the terminal. |
| Port may be in use | Close the other copy of Radio Relay, or run with `--port 8766`. |
| Blocked a local or private network address | The station resolves to a local address. Some DNS filters, proxies, or VPNs do this. |
| TLS certificate could not be verified | Check your computer's clock. On macOS with Python from python.org, run `Install Certificates.command`. |
| `python` is not recognized | Install Python 3.9 or newer, or try `py` (Windows) or `python3` (Linux, macOS). |
| You need an HTTP proxy to reach the internet | Proxies are not supported. |

## Tests

```text
python -m unittest -v
```

The tests run offline against local mock servers. The GitHub Actions workflow runs them on Windows, Linux, and macOS.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Released under the MIT License. See [LICENSE](LICENSE).

## Version

The current version is **v1.1.0**, not yet released. See [CHANGELOG.md](CHANGELOG.md) for the release notes.
