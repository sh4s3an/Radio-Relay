# Radio Relay
**Version 1.0.0** · A small, dependency-free Python tool for finding radio stream URLs and making them available to desktop radio players through a local address. 
##### Made with the help of AI.

## Reason of creation:

I wanted to add more radio stations to Traydio, but some were not easy to find or add using custom stream URLs. So I started exploring their websites using Firefox Developer Tools, inspecting network requests, HTML elements, and embedded players.

I discovered one station's RadioJar stream through network requests, while another used HLS streaming. By inspecting its embedded iframe and viewing its page source, I managed to find the master playlist. After getting both stations working, I realized some stream links contained temporary access tokens that could expire.

I wondered: **why not automate the whole process?**

And so, this tool was bestowed upon this earth!

<img width="215" height="215" alt="f9f9927115a6ed2de7f68214c47b2e67" src="https://github.com/user-attachments/assets/d5e54795-169b-4a18-ad76-ff8bccfe7b48" />

## How it works under the hood:

1. Enter a station webpage URL or a direct stream URL in the terminal.
2. **Radio Relay** checks the page for a supported stream URL and follows supported `stream-player` iframes.
3. It starts a local HTTP server at `127.0.0.1:8765`.
4. Add `http://127.0.0` to your **radio player.** (if it supports URLs.)
5. Whenever the player requests `/stream`, **Radio Relay** checks the selected URL again and responds with an HTTP redirect to the stream.

**Radio Relay** does **not** carry, record, or convert the audio. The player connects directly to the station's streaming server after the redirect.

## Requirements (3):

- Python 3.9 or newer
- An internet connection
- A desktop radio player that accepts a custom HTTP stream URL

No third-party Python packages are required.

## Run it:

1. Download this repository or clone it to your computer.
2. Open a terminal in the project folder.
3. Run:
   ```powershell
   python radio_relay.py
   ```
4. Paste a station webpage URL or direct stream URL when prompted.
5. Add this local address to your desktop radio player as a custom station to tune in your :
   ```text
   http://127.0.0
   ```
6. Keep **Radio Relay** running while listening. To switch stations, paste another station URL into the terminal, then stop and play the station again in your player.
7. Enter `q` to quit.

## Supported URL patterns

- Direct `.m3u8`, `.mp3`, and `.aac` URLs.
- Direct URLs hosted on `radiojar.com` or its subdomains.
- Stream URLs found in static HTML `source`, `audio`, `video`, and `embed` elements.
- Pages that embed a `stream-player` iframe containing a supported stream URL.

This is **not** a universal radio extractor. A website may require JavaScript, authentication, a private API, or a player structure that **Radio Relay** does not understand.

## Token and playback limitations

- **Radio Relay** fetches the selected webpage again when the player requests `/stream`. This can obtain a fresh signed URL when the webpage generates one during that request.
- Refreshing is not guaranteed. It depends on how the station website and streaming provider issue their URLs.
- A direct stream URL is returned as supplied. If it contains an expired token, **Radio Relay** cannot refresh it unless you enter the webpage that generates a fresh URL.
- HLS playback depends on the desktop player's HLS support. **Radio Relay** only redirects; it does not convert HLS into MP3 or AAC.
- The local address only works while **Radio Relay** is running on the same computer.

## Run the tests

The test suite uses mocked webpage responses and does not contact live radio stations:
```powershell
python -m unittest discover -s tests -v
```

## Network and privacy

The server listens on `127.0.0.1` (loopback), not on your public network interface. It is intended for applications running on the same computer. Only enter station URLs from websites you trust. Do not change the host to `0.0.0.0` unless you understand the implications of exposing the relay to other devices.

**Radio Relay** does not save station URLs or stream links to disk, nor does it collect geolocation data. It also avoids printing signed stream URLs that may contain temporary tokens. However, station websites will still see your public IP address when the program fetches their webpages.

## License

Released under the MIT License. See [LICENSE](LICENSE).

## Version

The first public release is **v1.0.0**. See [CHANGELOG.md](CHANGELOG.md) for the release notes.
