import re
import threading
from html import unescape
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

__version__ = "1.0.0"

HOST = "127.0.0.1"
PORT = 8765
TIMEOUT = 15
MAX_HTML_SIZE = 2_000_000
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
STREAM_EXTENSIONS = (".m3u8", ".mp3", ".aac")
MAX_IFRAME_DEPTH = 3

active_target = None
active_target_lock = threading.Lock()


class SourceParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = []
        self.iframes = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        source = values.get("src")
        if not source:
            return
        source = unescape(source.strip())
        if tag in ("source", "audio", "video", "embed"):
            self.sources.append(source)
        elif tag == "iframe":
            self.iframes.append(source)


def normalize_url(value):
    value = value.strip()
    if not value:
        raise ValueError("Enter a station URL.")
    if "://" in value and not value.lower().startswith(("http://", "https://")):
        raise ValueError("Only HTTP and HTTPS URLs are supported.")
    if not value.lower().startswith(("http://", "https://")):
        value = "https://" + value

    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Enter a valid HTTP or HTTPS URL.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing embedded credentials are not supported.")
    return value


def is_stream_url(url):
    parsed = urlsplit(url)
    path = parsed.path.lower()
    host = (parsed.hostname or "").lower()
    return path.endswith(STREAM_EXTENSIONS) or host == "radiojar.com" or host.endswith(".radiojar.com")


def fetch_html(url):
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=TIMEOUT) as response:
        content = response.read(MAX_HTML_SIZE + 1)
    if len(content) > MAX_HTML_SIZE:
        raise ValueError("The page is too large to inspect.")
    return content.decode("utf-8", errors="ignore")


def extract_stream_url(page_url, depth=0):
    page_url = normalize_url(page_url)
    if is_stream_url(page_url):
        return page_url
    if depth >= MAX_IFRAME_DEPTH:
        raise ValueError("Too many embedded player pages.")

    html = fetch_html(page_url)
    parser = SourceParser()
    parser.feed(html)

    for source in parser.sources:
        candidate = urljoin(page_url, source)
        if is_stream_url(candidate):
            return candidate

    raw_urls = re.findall(r"https?://[^\s\"'<>\\]+", html, re.IGNORECASE)
    for raw_url in raw_urls:
        candidate = unescape(raw_url).rstrip(")]},;.")
        if is_stream_url(candidate):
            return candidate

    for iframe in parser.iframes:
        iframe_url = urljoin(page_url, iframe)
        if "stream-player" in iframe_url.lower():
            try:
                return extract_stream_url(iframe_url, depth + 1)
            except ValueError:
                continue

    raise ValueError("No supported stream URL was found on that page.")


def get_active_target():
    with active_target_lock:
        return active_target


def set_active_target(url):
    global active_target
    with active_target_lock:
        active_target = url


class RelayHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != "/stream":
            self.send_error(404, "Not found")
            return

        target = get_active_target()
        if not target:
            self.send_error(503, "No station selected")
            return

        try:
            stream_url = extract_stream_url(target)
            self.send_response(302)
            self.send_header("Location", stream_url)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            print("[Relay] Sent stream redirect.")
        except Exception as error:
            self.send_response(502)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Could not find a working stream. Check the station page and try again.\n")
            print("[Relay]", describe_error(error))

    def log_message(self, *_):
        pass


def describe_error(error):
    if isinstance(error, HTTPError):
        return "The station website returned HTTP " + str(error.code) + "."
    if isinstance(error, URLError):
        return "Could not reach the station website: " + str(error.reason)
    return str(error)


def main():
    print(f"Radio Relay v{__version__}")
    print("Enter a station webpage URL or a direct stream URL.")

    while True:
        try:
            entered = input("Station URL (or q to quit): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if entered.lower() in ("q", "quit", "exit"):
            return

        try:
            station_url = normalize_url(entered)
            extract_stream_url(station_url)
            set_active_target(station_url)
            break
        except Exception as error:
            print("Error:", describe_error(error))

    try:
        server = ThreadingHTTPServer((HOST, PORT), RelayHandler)
    except OSError as error:
        print("Could not start the local server:", error)
        return

    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("Ready for Traydio:", f"http://{HOST}:{PORT}/stream")
    print("Paste another station URL to switch stations, or enter q to quit.")

    try:
        while True:
            entered = input("> ").strip()
            if entered.lower() in ("q", "quit", "exit"):
                break
            if not entered:
                continue

            try:
                station_url = normalize_url(entered)
                extract_stream_url(station_url)
                set_active_target(station_url)
                print("Station updated. Stop and play Traydio again to tune in.")
            except Exception as error:
                print("Error:", describe_error(error))
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        server.shutdown()
        server.server_close()
        print("Radio Relay stopped.")


if __name__ == "__main__":
    main()
