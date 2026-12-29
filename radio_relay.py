"""Radio Relay: find an online radio stream and relay it to a local audio player."""

import argparse
import hashlib
import hmac
import http.client
import ipaddress
import os
import re
import secrets
import signal
import socket
import ssl
import sys
import threading
import time
import zlib
from collections import OrderedDict
from html import unescape
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

__version__ = "1.1.0"

HOST = "127.0.0.1"
PORT = 8765
TIMEOUT = 15
CLIENT_TIMEOUT = 60
PAGE_DEADLINE = 30
MAX_HTML_SIZE = 2_000_000
MAX_PLAYLIST_SIZE = 1_000_000
MAX_REDIRECTS = 5
MAX_IFRAME_DEPTH = 3
MAX_PLAYLIST_DEPTH = 3
MAX_CANDIDATES = 8
MAX_CLIENTS = 16
MAX_HLS_ENTRIES = 16384
HLS_REUSE_SECONDS = 60
CHUNK_SIZE = 65536
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"

STREAM_EXTENSIONS = (".m3u8", ".mp3", ".aac")
PLAYLIST_EXTENSIONS = (".m3u", ".pls")
LINK_EXTENSIONS = STREAM_EXTENSIONS + PLAYLIST_EXTENSIONS + (".ogg", ".opus")
PLAYLIST_TYPES = (
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "application/mpegurl",
    "audio/mpegurl",
    "audio/x-mpegurl",
    "audio/x-scpls",
    "application/pls+xml",
)
SEGMENT_EXTENSIONS = (".m3u8", ".ts", ".aac", ".mp3", ".mp4", ".m4a", ".m4s", ".vtt", ".key")
# Only these upstream headers reach the player; hop-by-hop headers and cookies never do.
RELAYED_HEADERS = (
    "Content-Type",
    "Content-Encoding",
    "Content-Range",
    "Accept-Ranges",
    "icy-br",
    "icy-description",
    "icy-genre",
    "icy-metaint",
    "icy-name",
    "icy-sr",
    "icy-url",
    "ice-audio-info",
)
# Types a browser will never run as a document; anything else is relabelled.
MEDIA_TYPE = re.compile(r"(?:audio|video)/[\w.-]+|application/(?:ogg|aacp|mp4|octet-stream)|text/vtt")
NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")
URL_SAFE = "/:@!$&'()*+,;=-._~%[]"
HLS_URI = re.compile(r'((?:^|[:,])(?:[A-Z0-9-]*-)?URI=)"([^"]*)"')


class RelayError(ValueError):
    """An error whose message is safe to show (it never contains a URL)."""


def describe_error(error):
    if isinstance(error, RelayError):
        return str(error)
    if isinstance(error, ssl.SSLCertVerificationError):
        return "The server's TLS certificate could not be verified."
    if isinstance(error, socket.gaierror):
        return "Could not resolve the server's host name."
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "The server took too long to respond."
    if isinstance(error, http.client.HTTPException):
        return "The server sent an invalid HTTP response."
    if isinstance(error, OSError):
        return "Could not reach the server."
    return "Unexpected error (" + type(error).__name__ + ")."


NETWORK_ERRORS = (OSError, ValueError, http.client.HTTPException, zlib.error)


# --- URL validation -----------------------------------------------------------


def normalize_url(value):
    value = value.strip()
    if not value:
        raise RelayError("Enter a station URL.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise RelayError("URLs cannot contain control characters.")
    if not value.lower().startswith(("http://", "https://")):
        # "host:8000/path" is allowed; "mailto:x" and "ftp://x" are not.
        if "://" in value.split("?")[0] or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:(?!\d)", value):
            raise RelayError("Only HTTP and HTTPS URLs are supported.")
        value = "https://" + value

    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
        if not host or port == 0:
            raise ValueError
        # Python before 3.11.4 accepts anything in brackets; only an IPv6 address belongs there.
        authority = parts.netloc.rpartition("@")[2]
        if ("[" in authority or "]" in authority) and not re.fullmatch(
            r"\[[^\[\]]*:[^\[\]]*\](:\d*)?", authority
        ):
            raise ValueError
        if ":" in host:
            ipaddress.ip_address(host.split("%")[0])
            netloc = "[" + host + "]"
        else:
            host = host.encode("idna").decode("ascii")
            if not re.fullmatch(r"[A-Za-z0-9._-]+", host):
                raise ValueError
            netloc = host
    except (ValueError, UnicodeError):
        raise RelayError("Enter a valid HTTP or HTTPS URL.") from None

    if parts.username is not None or parts.password is not None:
        raise RelayError("URLs containing embedded credentials are not supported.")
    if port is not None:
        netloc += ":" + str(port)
    path = quote(parts.path, safe=URL_SAFE)
    query = quote(parts.query, safe=URL_SAFE + "?")
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


def is_stream_url(url):
    parsed = urlsplit(url)
    path = parsed.path.lower()
    host = (parsed.hostname or "").lower()
    return path.endswith(STREAM_EXTENSIONS) or host == "radiojar.com" or host.endswith(".radiojar.com")


def url_extension(url):
    return os.path.splitext(urlsplit(url).path.lower())[1]


def is_public_address(text):
    address = ipaddress.ip_address(text.split("%")[0])
    if address.version == 6:
        # Judge IPv6 forms that embed an IPv4 address by that IPv4 address.
        if address.ipv4_mapped:
            address = address.ipv4_mapped
        elif address.sixtofour:
            address = address.sixtofour
        elif address.teredo or address.is_site_local:
            return False
        elif address in NAT64_PREFIX:
            address = ipaddress.ip_address(int(address) & 0xFFFFFFFF)
    return address.is_global and not (address.is_multicast or address.is_reserved or address.is_unspecified)


def resolve_addresses(host, port, allow_private):
    """Resolve once and vet every answer; callers connect only to these addresses."""
    addresses = []
    for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise RelayError("Could not resolve the server's host name.")
    if not allow_private and not all(is_public_address(address) for address in addresses):
        raise RelayError(
            "Blocked a connection to a local or private network address. "
            "Use --allow-private only for local development."
        )
    return addresses


def port_of(parts):
    return parts.port or (443 if parts.scheme == "https" else 80)


def check_destination(url, allow_private):
    parts = urlsplit(url)
    resolve_addresses(parts.hostname, port_of(parts), allow_private)


# --- Outgoing HTTP ------------------------------------------------------------


class IcyResponse(http.client.HTTPResponse):
    """Accept the "ICY 200 OK" status line used by older SHOUTcast servers."""

    def _read_status(self):
        if self.fp.peek(4)[:4] != b"ICY ":
            return super()._read_status()
        fields = self.fp.readline(65537).split(None, 2)
        if len(fields) < 2 or not fields[1].isdigit():
            raise http.client.BadStatusLine("ICY")
        reason = fields[2].strip().decode("latin-1") if len(fields) > 2 else ""
        return "HTTP/1.0", int(fields[1]), reason


class Upstream:
    def __init__(self, url, connection, sock, response, tracker):
        self.url = url
        self.connection = connection
        self.sock = sock
        self.response = response
        self.tracker = tracker

    def header(self, name):
        return self.response.getheader(name)

    @property
    def content_type(self):
        return (self.header("Content-Type") or "").split(";")[0].strip().lower()

    def close(self):
        if self.tracker:
            self.tracker.discard(self.sock)
        self.response.close()
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _connect(url, addresses):
    parts = urlsplit(url)
    port = port_of(parts)
    last_error = None
    for address in addresses:
        sock = None
        try:
            sock = socket.create_connection((address, port), timeout=TIMEOUT)
            if parts.scheme == "https":
                # Connect by vetted IP, but verify the certificate against the host name.
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname)
            connection = http.client.HTTPConnection(parts.hostname, port, timeout=TIMEOUT)
            connection.response_class = IcyResponse
            connection.sock = sock
            return connection, sock
        except OSError as error:
            last_error = error
            if sock:
                sock.close()
    raise last_error


def open_url(url, allow_private=False, headers=None, tracker=None):
    """GET a URL, validating the destination of the request and of every redirect."""
    url = normalize_url(url)
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        addresses = resolve_addresses(parts.hostname, port_of(parts), allow_private)
        connection, sock = _connect(url, addresses)
        if tracker:
            tracker.add(sock)
        try:
            request_headers = {
                "Host": parts.netloc,
                "User-Agent": USER_AGENT,
                "Accept": "*/*",
                "Accept-Encoding": "identity",
                "Connection": "close",
            }
            request_headers.update(headers or {})
            path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
            connection.request("GET", path, headers=request_headers)
            response = connection.getresponse()
        except BaseException:
            if tracker:
                tracker.discard(sock)
            connection.close()
            raise

        upstream = Upstream(url, connection, sock, response, tracker)
        if response.status in (301, 302, 303, 307, 308):
            location = response.getheader("Location")
            upstream.close()
            if not location:
                raise RelayError("The server sent a redirect without a destination.")
            # http.client decodes headers as Latin-1; recover UTF-8 redirect targets.
            try:
                location = location.encode("latin-1").decode("utf-8")
            except UnicodeError:
                pass
            url = normalize_url(urljoin(url, location.strip()))
            continue
        if response.status not in (200, 206):
            upstream.close()
            raise RelayError("The server returned HTTP " + str(response.status) + ".")
        return upstream
    raise RelayError("The server redirected too many times.")


def read_limited(upstream, limit, prefix=b""):
    deadline = time.monotonic() + PAGE_DEADLINE
    content = bytearray(prefix)
    while len(content) <= limit:
        chunk = upstream.response.read1(CHUNK_SIZE)
        if not chunk:
            break
        content += chunk
        if time.monotonic() > deadline:
            raise RelayError("The server took too long to send the page.")
    encoding = (upstream.header("Content-Encoding") or "").lower()
    if encoding not in ("", "identity", "gzip", "deflate"):
        raise RelayError("The server used an unsupported content encoding.")
    if encoding in ("gzip", "deflate") and len(content) <= limit:
        content = zlib.decompressobj(zlib.MAX_WBITS | 32).decompress(bytes(content), limit + 1)
    if len(content) > limit:
        raise RelayError("The page or playlist is too large to inspect.")
    return bytes(content)


def decode_text(upstream, content):
    charset = upstream.response.headers.get_content_charset() or "utf-8"
    try:
        return content.decode(charset, errors="ignore").lstrip("\ufeff")
    except (LookupError, ValueError):
        return content.decode("utf-8", errors="ignore").lstrip("\ufeff")


# --- Discovery and playlists --------------------------------------------------


class SourceParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.base = None
        self.sources = []
        self.iframes = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "base" and self.base is None:
            self.base = values.get("href")
        elif tag == "a" and values.get("href"):
            self.links.append(values["href"].strip())
        source = (values.get("src") or "").strip()
        if not source:
            return
        if tag in ("source", "audio", "video", "embed"):
            declared = (values.get("type") or "").lower()
            self.sources.append((source, tag == "audio" or declared.startswith("audio/")))
        elif tag == "iframe":
            self.iframes.append(source)


def looks_like_playlist(prefix):
    start = prefix.lstrip(b"\xef\xbb\xbf \t\r\n")[:10].lower()
    return start.startswith((b"#extm3u", b"[playlist]"))


def looks_like_html(upstream, prefix):
    start = prefix.lstrip(b"\xef\xbb\xbf \t\r\n")[:14].lower()
    return upstream.content_type in ("text/html", "application/xhtml+xml") or start.startswith(
        (b"<!doctype html", b"<html")
    )


def looks_like_audio(upstream, prefix):
    content_type = upstream.content_type
    if content_type.startswith(("audio/", "video/")) or content_type in ("application/ogg", "application/aacp"):
        return True
    if upstream.header("icy-metaint") or upstream.header("icy-name") or upstream.header("icy-br"):
        return True
    return prefix.startswith((b"ID3", b"OggS", b"fLaC")) or (
        len(prefix) > 1 and prefix[0] == 0xFF and prefix[1] & 0xE0 == 0xE0
    )


def collect_urls(references, base_url):
    urls = []
    for reference in references:
        try:
            url = normalize_url(urljoin(base_url, reference))
        except ValueError:
            continue
        if url not in urls:
            urls.append(url)
    return urls


def parse_playlist(text, base_url):
    """Return the entries of an M3U or PLS playlist as absolute URLs."""
    lines = [line.strip() for line in text.lstrip("\ufeff").splitlines()]
    if any(line.lower() == "[playlist]" for line in lines[:5]):
        matches = (re.match(r"(?i)file\d+\s*=\s*(.+)", line) for line in lines)
        entries = [match.group(1) for match in matches if match]
    else:
        entries = [line for line in lines if line and not line.startswith("#")]
    return collect_urls(entries, base_url)[:MAX_CANDIDATES]


def is_media_link(url):
    return is_stream_url(url) or url_extension(url) in PLAYLIST_EXTENSIONS


def parse_page(html, page_url):
    """Return (media URLs, player iframes, audio links) found in a page."""
    parser = SourceParser()
    parser.feed(html)
    try:
        base = urljoin(page_url, parser.base or "")
    except ValueError:
        base = page_url

    found = []
    for source, is_audio in parser.sources:
        for url in collect_urls([source], base):
            if is_media_link(url) or (is_audio and url_extension(url) not in (".html", ".htm")):
                found.append(url)

    # Also scan scripts and JSON, where slashes are often escaped.
    text = html.replace("\\/", "/").replace("\\u0026", "&")
    for raw_url in re.findall(r"https?://[^\s\"'<>\\]+", text, re.IGNORECASE):
        url = unescape(raw_url).rstrip(")]},;.")
        found.extend(url for url in collect_urls([url], base) if is_media_link(url))

    iframes = [url for url in collect_urls(parser.iframes, base) if "stream-player" in url.lower()]
    links = [url for url in collect_urls(parser.links, base) if url_extension(url) in LINK_EXTENSIONS]
    return list(dict.fromkeys(found))[:MAX_CANDIDATES], iframes[:MAX_CANDIDATES], links[:MAX_CANDIDATES]


def discover(url, allow_private=False, depth=0):
    """Return candidate stream or playlist URLs for a station page or direct URL."""
    url = normalize_url(url)
    if is_stream_url(url) or url_extension(url) in PLAYLIST_EXTENSIONS:
        check_destination(url, allow_private)
        return [url]
    if depth >= MAX_IFRAME_DEPTH:
        raise RelayError("Too many embedded player pages.")

    with open_url(url, allow_private) as upstream:
        # Keep the entered URL for direct streams so redirects (and tokens) stay fresh.
        if upstream.content_type in PLAYLIST_TYPES or upstream.content_type.startswith(("audio/", "video/")):
            return [url]
        prefix = upstream.response.read1(CHUNK_SIZE)
        if looks_like_playlist(prefix):
            return [url]
        if not looks_like_html(upstream, prefix) and looks_like_audio(upstream, prefix):
            return [url]
        html = decode_text(upstream, read_limited(upstream, MAX_HTML_SIZE, prefix))
        page_url = upstream.url

    found, iframes, links = parse_page(html, page_url)
    if found:
        return found
    for iframe in iframes:
        try:
            return discover(iframe, allow_private, depth + 1)
        except NETWORK_ERRORS:
            continue
    if links:
        return links
    raise RelayError("No supported stream URL was found on that page.")


def open_media(url, allow_private=False, headers=None, tracker=None, reject_html=True, depth=0):
    """Open a URL, following M3U/PLS playlists to the first working entry.

    Returns ("hls", playlist_text, final_url) or ("stream", upstream, first_chunk).
    """
    headers = dict(headers or {})
    if url_extension(url) in PLAYLIST_EXTENSIONS + (".m3u8",):
        headers.pop("Range", None)
    upstream = open_url(url, allow_private, headers, tracker)
    try:
        prefix = upstream.response.read1(CHUNK_SIZE)
        is_playlist = (
            looks_like_playlist(prefix)
            or upstream.content_type in PLAYLIST_TYPES
            or url_extension(upstream.url) in PLAYLIST_EXTENSIONS + (".m3u8",)
        )
        if not is_playlist:
            if reject_html and looks_like_html(upstream, prefix):
                raise RelayError("The stream URL returned a web page instead of audio.")
            return "stream", upstream, prefix
        text = decode_text(upstream, read_limited(upstream, MAX_PLAYLIST_SIZE, prefix))
    except BaseException:
        upstream.close()
        raise

    final_url = upstream.url
    upstream.close()
    if "#EXT-X-" in text:
        return "hls", text, final_url
    if depth >= MAX_PLAYLIST_DEPTH:
        raise RelayError("Playlists are nested too deeply.")
    return open_first(
        parse_playlist(text, final_url), allow_private, headers, tracker, reject_html, depth + 1
    )


def open_first(urls, allow_private=False, headers=None, tracker=None, reject_html=True, depth=0):
    last_error = RelayError("The playlist has no usable entries.")
    for url in urls:
        try:
            return open_media(url, allow_private, headers, tracker, reject_html, depth)
        except NETWORK_ERRORS as error:
            last_error = error
    raise last_error


# --- HLS ----------------------------------------------------------------------


class HlsRegistry:
    """Maps opaque local paths to upstream URLs, so the relay is not an open proxy."""

    def __init__(self, limit=MAX_HLS_ENTRIES):
        self.limit = limit
        self.secret = secrets.token_bytes(32)
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def register(self, url):
        extension = url_extension(url)
        name = hmac.new(self.secret, url.encode(), hashlib.sha256).hexdigest()[:32]
        name += extension if extension in SEGMENT_EXTENSIONS else ""
        with self.lock:
            self.entries[name] = url
            self.entries.move_to_end(name)
            while len(self.entries) > self.limit:
                self.entries.popitem(last=False)
        return "/hls/" + name

    def lookup(self, name):
        with self.lock:
            return self.entries.get(name)

    def rewrite(self, playlist, base_url):
        """Point every URI in an HLS playlist at this relay."""

        def local(reference):
            absolute = urljoin(base_url, reference)
            scheme = urlsplit(absolute).scheme.lower()
            if scheme in ("data", "skd"):
                return absolute
            if scheme not in ("http", "https"):
                raise RelayError("The playlist refers to an unsupported kind of URL.")
            return self.register(normalize_url(absolute))

        lines = []
        for line in playlist.splitlines():
            line = line.strip()
            if line.startswith("#"):
                line = HLS_URI.sub(lambda match: match.group(1) + '"' + local(match.group(2)) + '"', line)
            elif line:
                line = local(line)
            lines.append(line)
        return "\n".join(lines) + "\n"


# --- Local server -------------------------------------------------------------


class Station:
    def __init__(self, url, candidates):
        self.url = url
        self.candidates = candidates
        self.resolved_at = time.monotonic()
        self.reuse = False


class SocketTracker:
    """Remembers open sockets so that stopping the relay can interrupt them."""

    def __init__(self):
        self.sockets = set()
        self.lock = threading.Lock()
        self.closing = False

    def add(self, sock):
        with self.lock:
            self.sockets.add(sock)
            closing = self.closing
        if closing:
            self._shutdown(sock)

    def discard(self, sock):
        with self.lock:
            self.sockets.discard(sock)

    def close_all(self):
        with self.lock:
            self.closing = True
            sockets = list(self.sockets)
        for sock in sockets:
            self._shutdown(sock)

    @staticmethod
    def _shutdown(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
            if os.name == "nt":
                # Windows does not wake a blocked read until the handle is closed.
                socket.close(sock.detach())
        except OSError:
            pass


class RelayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, port, relay, max_clients=MAX_CLIENTS):
        self.relay = relay
        self.max_clients = max_clients
        self.active = 0
        self.idle = threading.Condition()
        self.tracker = SocketTracker()
        super().__init__((HOST, port), RelayHandler)

    def server_bind(self):
        if os.name == "nt":
            # Without this, Windows lets a second program share the port.
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        with self.idle:
            full = self.active >= self.max_clients
            if not full:
                self.active += 1
        if full:
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
                # Drain the request so that closing does not reset the connection.
                request.recv(CHUNK_SIZE)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        self.tracker.add(request)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.tracker.discard(request)
            with self.idle:
                self.active -= 1
                self.idle.notify_all()

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionError, TimeoutError, socket.timeout)):
            print("[Relay]", describe_error(error))

    def close(self):
        self.shutdown()
        self.tracker.close_all()
        self.server_close()
        with self.idle:
            self.idle.wait_for(lambda: self.active == 0, timeout=5)


class RelayHandler(BaseHTTPRequestHandler):
    server_version = "RadioRelay/" + __version__
    sys_version = ""
    timeout = CLIENT_TIMEOUT

    def do_GET(self):
        self.responded = False
        port = str(self.server.server_address[1])
        # Rejecting other Host values blocks DNS-rebinding attacks from web pages.
        if self.headers.get("Host", "").lower() not in (HOST + ":" + port, "localhost:" + port):
            self.send_error(403, "Forbidden")
            return

        path = urlsplit(self.path).path
        relay = self.server.relay
        hls_url = None
        if path.startswith("/hls/"):
            hls_url = relay.hls.lookup(path[len("/hls/"):])
            if not hls_url:
                self.send_error(404, "Not found")
                return
        elif path != "/stream":
            self.send_error(404, "Not found")
            return
        elif not relay.station:
            self.send_error(503, "No station selected")
            return

        headers = {}
        byte_range = self.headers.get("Range", "")
        if re.fullmatch(r"bytes=\d*-\d*", byte_range):
            headers["Range"] = byte_range
        if self.headers.get("Icy-MetaData") == "1":
            headers["Icy-MetaData"] = "1"

        try:
            if hls_url:
                result = open_media(hls_url, relay.allow_private, headers, self.server.tracker, reject_html=False)
            else:
                result = relay.open_station(headers, self.server.tracker)
            if result[0] == "hls":
                self.send_playlist(relay.hls.rewrite(result[1], result[2]))
            else:
                self.send_stream(result[1], result[2])
        except NETWORK_ERRORS as error:
            if self.server.tracker.closing:
                return
            if self.responded:
                if not isinstance(error, (ConnectionError, TimeoutError, socket.timeout)):
                    print("[Relay] Stream interrupted:", describe_error(error))
                return
            print("[Relay]", describe_error(error))
            self.send_text(502, "Could not open the stream. Check the station and try again.\n")

    do_HEAD = do_GET

    def end_headers(self):
        # A browser pointed at the relay must never run station content as a page.
        self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def send_text(self, status, message):
        body = message.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_playlist(self, playlist):
        body = playlist.encode("utf-8")
        self.responded = True
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_stream(self, upstream, data):
        with upstream:
            self.responded = True
            self.send_response(upstream.response.status)
            names = RELAYED_HEADERS
            if not upstream.response.chunked:
                names += ("Content-Length",)
            for name in names:
                value = upstream.header(name)
                if value is not None:
                    if name == "Content-Type":
                        media = value.split(";")[0].strip().lower()
                        if "," in value or not MEDIA_TYPE.fullmatch(media):
                            value = "application/octet-stream"
                    self.send_header(name, value.replace("\r", " ").replace("\n", " "))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            # Relay chunk by chunk; live streams have no end and are never buffered whole.
            while data:
                self.wfile.write(data)
                data = upstream.response.read1(CHUNK_SIZE)

    def log_message(self, *_):
        pass


class Relay:
    def __init__(self, port=PORT, allow_private=False):
        self.port = port
        self.allow_private = allow_private
        self.station = None
        self.hls = HlsRegistry()
        self.server = None
        self.thread = None

    @property
    def address(self):
        port = self.server.server_address[1] if self.server else self.port
        return "http://" + HOST + ":" + str(port) + "/stream"

    def set_station(self, url):
        url = normalize_url(url)
        self.station = Station(url, discover(url, self.allow_private))
        return self.station

    def open_station(self, headers, tracker):
        station = self.station
        if station.reuse and time.monotonic() - station.resolved_at < HLS_REUSE_SECONDS:
            try:
                return open_first(station.candidates, self.allow_private, headers, tracker)
            except NETWORK_ERRORS:
                pass
        # Look the page up again, so that pages issuing signed URLs give a fresh one.
        station.candidates = discover(station.url, self.allow_private)
        station.resolved_at = time.monotonic()
        result = open_first(station.candidates, self.allow_private, headers, tracker)
        # Players poll HLS media playlists often; do not re-read the page every time.
        station.reuse = result[0] == "hls" and "#EXTINF" in result[1]
        return result

    def start(self):
        if self.server:
            return
        self.server = RelayServer(self.port, self)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.1,), daemon=True)
        self.thread.start()

    def stop(self):
        if not self.server:
            return
        self.server.close()
        self.thread.join(timeout=5)
        self.server = None
        self.thread = None

    def status(self):
        if self.server:
            lines = ["Relay: running at " + self.address, "Connections: " + str(self.server.active)]
        else:
            lines = ["Relay: stopped"]
        if self.station:
            # Host name only: paths and queries may contain access tokens.
            lines.append("Station: " + urlsplit(self.station.url).hostname)
            lines.append("Streams found: " + str(len(self.station.candidates)))
        else:
            lines.append("Station: none")
        return "\n".join(lines)


# --- Command line -------------------------------------------------------------


HELP = """Commands:
  <URL>    Select a station (web page, stream, or M3U/PLS playlist) and start relaying
  start    Start the local relay
  stop     Stop the relay and disconnect players
  status   Show the relay state and playback address
  help     Show this list
  q        Quit"""


def start_relay(relay):
    try:
        relay.start()
    except OSError:
        print(
            "Could not start the local server. Port " + str(relay.port)
            + " may be in use; close the other program or use --port."
        )
        return False
    print("Ready. Add this address to your radio player:", relay.address)
    return True


def select_station(relay, url):
    try:
        station = relay.set_station(url)
    except NETWORK_ERRORS as error:
        print("Error:", describe_error(error))
        return
    print("Station selected (" + str(len(station.candidates)) + " stream URL(s) found).")
    if relay.server:
        print("Stop and play the station again in your player to tune in:", relay.address)
    else:
        start_relay(relay)


def run_command(relay, entered):
    """Handle one line of input. Returns False when the user wants to quit."""
    command = entered.lower()
    if command in ("q", "quit", "exit"):
        return False
    if command == "help":
        print(HELP)
    elif command == "status":
        print(relay.status())
    elif command == "stop":
        relay.stop()
        print("Relay stopped.")
    elif command == "start":
        if not relay.station:
            print("Enter a station URL first.")
        elif relay.server:
            print("Already running at", relay.address)
        else:
            start_relay(relay)
    elif entered:
        select_station(relay, entered)
    return True


def port_number(value):
    port = int(value)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return port


def main(argv=None):
    parser = argparse.ArgumentParser(description="Relay an online radio stream to a player on this computer.")
    parser.add_argument("url", nargs="?", help="station web page, stream, or playlist URL")
    parser.add_argument("--port", type=port_number, default=PORT, help="local port (default: %(default)s)")
    parser.add_argument(
        "--allow-private",
        action="store_true",
        help="local development only: allow stations on localhost and private networks",
    )
    parser.add_argument("--version", action="version", version="Radio Relay " + __version__)
    options = parser.parse_args(argv)

    relay = Relay(options.port, options.allow_private)
    print("Radio Relay v" + __version__)
    if options.allow_private:
        print("Warning: local and private network destinations are allowed.")
    print("Enter a station URL, or type help for commands.")

    try:
        if options.url:
            select_station(relay, options.url)
        while True:
            prompt = "> " if relay.station else "Station URL (or q to quit): "
            if not run_command(relay, input(prompt).strip()):
                break
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        relay.stop()
        print("Radio Relay stopped.")
    return 0


def _interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    sys.exit(main())
