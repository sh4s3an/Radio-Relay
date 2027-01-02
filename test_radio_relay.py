"""Offline tests. All servers are local mocks; no live station is contacted."""

import contextlib
import gzip
import hashlib
import http.client
import io
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import radio_relay as rr
from installer import install

AUDIO = b"ID3" + bytes(range(256)) * 64


class Upstream(BaseHTTPRequestHandler):
    """Serves whatever the test registered in server.routes."""

    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers)))
        route = self.server.routes.get(self.path)
        if route is None:
            self.send_error(404)
            return
        if callable(route):
            route(self)
            return
        status, headers, body = route
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class MockServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def page(html):
    return 200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8")


def audio(body=AUDIO, **headers):
    return 200, dict({"Content-Type": "audio/mpeg"}, **headers), body


def redirect(location):
    return 302, {"Location": location}, b""


def raw(response_bytes):
    def send(handler):
        handler.wfile.write(response_bytes)
        handler.close_connection = True

    return send


class Base(unittest.TestCase):
    def setUp(self):
        self.mock = MockServer(("127.0.0.1", 0), Upstream)
        self.mock.routes = {}
        self.mock.requests = []
        thread = threading.Thread(target=self.mock.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(self.mock.server_close)
        self.addCleanup(self.mock.shutdown)
        self.output = io.StringIO()
        redirected = contextlib.redirect_stdout(self.output)
        redirected.__enter__()
        self.addCleanup(redirected.__exit__, None, None, None)

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.mock.server_address[1], path)

    def start_relay(self, path):
        relay = rr.Relay(port=0, allow_private=True)
        relay.set_station(self.url(path))
        relay.start()
        self.addCleanup(relay.stop)
        return relay

    def get(self, relay, path="/stream", method="GET", headers=None):
        port = relay.server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        return response, response.read()


class UrlTests(unittest.TestCase):
    def test_normalizes(self):
        self.assertEqual(rr.normalize_url(" example.com/a "), "https://example.com/a")
        self.assertEqual(rr.normalize_url("example.com:8000/x#frag"), "https://example.com:8000/x")
        self.assertEqual(rr.normalize_url("http://bücher.example/café?q=ü"),
                         "http://xn--bcher-kva.example/caf%C3%A9?q=%C3%BC")

    def test_brackets_only_hold_ipv6_addresses(self):
        self.assertEqual(rr.normalize_url("http://[2606:4700::1111]:8000/a"), "http://[2606:4700::1111]:8000/a")
        for value in ("http://[nonsense]/", "http://[127.0.0.1]/", "http://a[::1]/", "http://[::1]a/"):
            with self.subTest(value=value), self.assertRaises(rr.RelayError):
                rr.normalize_url(value)

    def test_rejects_bad_input(self):
        for value in ("", "ftp://x/y", "file:///etc/passwd", "javascript:alert(1)", "mailto:a@b.c",
                      "http://user:pw@host/", "http://host:99999/", "http://host:0/", "http://",
                      "http://[nonsense]/", "http://a b/", "http://host/\r\nX: y"):
            with self.subTest(value=value), self.assertRaises(rr.RelayError):
                rr.normalize_url(value)

    def test_address_classes(self):
        for address in ("127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                        "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "::1", "::",
                        "fe80::1", "fc00::1", "fec0::1", "::ffff:127.0.0.1", "2002:7f00:1::",
                        "64:ff9b::a00:1", "ff02::1"):
            with self.subTest(address=address):
                self.assertFalse(rr.is_public_address(address))
        for address in ("8.8.8.8", "2606:4700:4700::1111", "64:ff9b::808:808"):
            with self.subTest(address=address):
                self.assertTrue(rr.is_public_address(address))


class SsrfTests(Base):
    def test_private_destinations_blocked_by_default(self):
        self.mock.routes["/a.mp3"] = audio()
        for url in (self.url("/a.mp3"), self.url("/page"), "http://localhost/a.mp3",
                    "http://[::1]/a.mp3", "http://169.254.169.254/latest"):
            with self.subTest(url=url), self.assertRaisesRegex(rr.RelayError, "private"):
                rr.discover(url)
        self.assertEqual(self.mock.requests, [])

    def test_redirect_to_private_address_blocked(self):
        self.mock.routes["/start"] = redirect("http://10.0.0.1/secret")
        real = rr.is_public_address
        with mock.patch.object(rr, "is_public_address", lambda a: a == "127.0.0.1" or real(a)):
            with self.assertRaisesRegex(rr.RelayError, "private"):
                rr.open_url(self.url("/start"))
        self.assertEqual(len(self.mock.requests), 1)

    def test_dns_rebinding_cannot_change_the_vetted_address(self):
        self.mock.routes["/x"] = audio()
        port = self.mock.server_address[1]
        real_getaddrinfo = socket.getaddrinfo
        answers = iter(["127.0.0.1", "10.0.0.1"])
        lookups = []

        def rebinding(host, *args, **kwargs):
            if host != "radio.example":
                return real_getaddrinfo(host, *args, **kwargs)
            lookups.append(host)
            return real_getaddrinfo(next(answers), *args, **kwargs)

        with mock.patch.object(rr.socket, "getaddrinfo", rebinding), \
                mock.patch.object(rr, "is_public_address", lambda a: a == "127.0.0.1"):
            with rr.open_url("http://radio.example:%d/x" % port) as upstream:
                self.assertEqual(upstream.response.read(), AUDIO)
        self.assertEqual(lookups, ["radio.example"])
        self.assertEqual(self.mock.requests[0][1]["Host"], "radio.example:%d" % port)

    def test_any_private_answer_rejects_the_host(self):
        answers = [(2, 1, 6, "", ("8.8.8.8", 80)), (2, 1, 6, "", ("127.0.0.1", 80))]
        with mock.patch.object(rr.socket, "getaddrinfo", return_value=answers):
            with self.assertRaises(rr.RelayError):
                rr.resolve_addresses("mixed.example", 80, False)

    def test_tls_verifies_the_host_name_not_the_address(self):
        context = mock.Mock()
        with mock.patch.object(rr.ssl, "create_default_context", return_value=context), \
                mock.patch.object(rr.socket, "create_connection") as connect:
            rr._connect("https://radio.example/a", ["8.8.8.8"])
        self.assertEqual(connect.call_args[0][0], ("8.8.8.8", 443))
        context.wrap_socket.assert_called_once_with(connect.return_value, server_hostname="radio.example")


class DiscoveryTests(Base):
    def discover(self, path):
        return rr.discover(self.url(path), allow_private=True)

    def test_relative_base_and_protocol_relative_sources(self):
        self.mock.routes["/radio/page"] = page(
            '<base href="/media/"><audio src="live.mp3?a=1&amp;b=2"></audio>'
            '<source src="//cdn.example/b.aac">')
        self.assertEqual(self.discover("/radio/page"),
                         [self.url("/media/live.mp3?a=1&b=2"), "http://cdn.example/b.aac"])

    def test_relative_urls_resolve_against_redirected_page(self):
        self.mock.routes["/old"] = redirect("/new/page")
        self.mock.routes["/new/page"] = page('<video src="s.m3u8"></video>')
        self.assertEqual(self.discover("/old"), [self.url("/new/s.m3u8")])

    def test_escaped_url_in_script_and_extensionless_audio_tag(self):
        self.mock.routes["/js"] = page('<script>x={"u":"https:\\/\\/cdn.example\\/a.m3u8"}</script>')
        self.mock.routes["/tag"] = page('<audio src="/listen"></audio>')
        self.assertEqual(self.discover("/js"), ["https://cdn.example/a.m3u8"])
        self.assertEqual(self.discover("/tag"), [self.url("/listen")])

    def test_stream_player_iframe_and_playlist_link(self):
        self.mock.routes["/s"] = page('<iframe src="/stream-player/1"></iframe>')
        self.mock.routes["/stream-player/1"] = page('<source src="/live.mp3">')
        self.mock.routes["/links"] = page('<a href="listen.pls">Listen</a><a href="/about">About</a>')
        self.assertEqual(self.discover("/s"), [self.url("/live.mp3")])
        self.assertEqual(self.discover("/links"), [self.url("/listen.pls")])

    def test_extensionless_direct_stream_is_not_read_as_a_page(self):
        def endless(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "audio/aacp")
            handler.end_headers()
            with contextlib.suppress(OSError):
                while True:
                    handler.wfile.write(b"x" * 1024)
                    time.sleep(0.01)

        self.mock.routes["/live"] = endless
        started = time.monotonic()
        self.assertEqual(self.discover("/live"), [self.url("/live")])
        self.assertLess(time.monotonic() - started, 3)

    def test_gzip_page_and_non_utf8_charset(self):
        body = gzip.compress('<p>é</p><source src="/é.mp3">'.encode("latin-1"))
        self.mock.routes["/z"] = 200, {"Content-Type": "text/html; charset=latin-1",
                                       "Content-Encoding": "gzip"}, body
        self.assertEqual(self.discover("/z"), [self.url("/%C3%A9.mp3")])

    def test_failures_are_reported(self):
        self.mock.routes["/empty"] = page("<p>nothing</p>")
        self.mock.routes["/big"] = page("x" * 5000)
        self.mock.routes["/loop"] = redirect("/loop")
        self.mock.routes["/garbage"] = raw(b"nonsense\r\n\r\n")
        for path, message in (("/empty", "No supported"), ("/loop", "too many"), ("/missing", "404")):
            with self.subTest(path=path), self.assertRaisesRegex(rr.RelayError, message):
                self.discover(path)
        with mock.patch.object(rr, "MAX_HTML_SIZE", 1000), self.assertRaisesRegex(rr.RelayError, "large"):
            self.discover("/big")
        with self.assertRaises(http.client.HTTPException) as caught:
            self.discover("/garbage")
        self.assertEqual(rr.describe_error(caught.exception), "The server sent an invalid HTTP response.")

    def test_parse_playlists(self):
        pls = "[playlist]\r\nFile1=/a\r\nTitle1=A\r\nfile2=http://x.example/b\r\n"
        self.assertEqual(rr.parse_playlist(pls, "http://h.example/d/l.pls"),
                         ["http://h.example/a", "http://x.example/b"])
        m3u = "\ufeff#EXTM3U\n#EXTINF:-1,Ünï\nrelative.mp3\nfile:///etc/passwd\n"
        self.assertEqual(rr.parse_playlist(m3u, "http://h.example/d/l.m3u"),
                         ["http://h.example/d/relative.mp3"])


class StreamingTests(Base):
    def test_relays_audio_bytes_and_safe_headers(self):
        self.mock.routes["/a.mp3"] = audio(**{
            "icy-name": "Test FM", "icy-metaint": "8192", "Set-Cookie": "id=1", "Keep-Alive": "timeout=5",
            "X-Private": "no"})
        relay = self.start_relay("/a.mp3")
        response, body = self.get(relay, headers={"Icy-MetaData": "1", "Cookie": "c=1", "Referer": "http://x/"})
        self.assertEqual((response.status, body), (200, AUDIO))
        self.assertEqual(response.getheader("Content-Type"), "audio/mpeg")
        self.assertEqual(response.getheader("icy-name"), "Test FM")
        self.assertEqual(response.getheader("icy-metaint"), "8192")
        for name in ("Location", "Set-Cookie", "Keep-Alive", "X-Private"):
            self.assertIsNone(response.getheader(name), name)
        sent = self.mock.requests[-1][1]
        self.assertEqual(sent["Icy-MetaData"], "1")
        self.assertNotIn("Cookie", sent)
        self.assertNotIn("Referer", sent)

    def test_browser_cannot_run_station_content(self):
        svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
        for content_type in ("image/svg+xml", "video/x+xml", "audio/mpeg, image/svg+xml"):
            self.mock.routes["/a.mp3"] = 200, {"Content-Type": content_type}, svg
            response, _ = self.get(self.start_relay("/a.mp3"))
            self.assertEqual(response.getheader("Content-Type"), "application/octet-stream", content_type)
            self.assertIn("sandbox", response.getheader("Content-Security-Policy"))
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")

    def test_head_and_range(self):
        def ranged(handler):
            if handler.headers.get("Range") == "bytes=0-2":
                handler.send_response(206)
                handler.send_header("Content-Type", "audio/mpeg")
                handler.send_header("Content-Range", "bytes 0-2/%d" % len(AUDIO))
                handler.send_header("Content-Length", "3")
                handler.end_headers()
                handler.wfile.write(AUDIO[:3])
            else:
                handler.send_response(200)
                handler.send_header("Content-Type", "audio/mpeg")
                handler.send_header("Content-Length", str(len(AUDIO)))
                handler.end_headers()
                handler.wfile.write(AUDIO)

        self.mock.routes["/a.mp3"] = ranged
        relay = self.start_relay("/a.mp3")
        response, body = self.get(relay, method="HEAD")
        self.assertEqual((response.status, body), (200, b""))
        response, body = self.get(relay, headers={"Range": "bytes=0-2"})
        self.assertEqual((response.status, body), (206, b"ID3"))

    def test_chunked_and_shoutcast_upstreams(self):
        self.mock.routes["/c.mp3"] = raw(
            b"HTTP/1.1 200 OK\r\nContent-Type: audio/mpeg\r\nTransfer-Encoding: chunked\r\n\r\n"
            b"3\r\nabc\r\n3\r\ndef\r\n0\r\n\r\n")
        self.mock.routes["/i.mp3"] = raw(b"ICY 200 OK\r\nicy-name: Old\r\nContent-Type: audio/mpeg\r\n\r\nsound")
        relay = self.start_relay("/c.mp3")
        response, body = self.get(relay)
        self.assertEqual(body, b"abcdef")
        self.assertIsNone(response.getheader("Transfer-Encoding"))
        relay.set_station(self.url("/i.mp3"))
        response, body = self.get(relay)
        self.assertEqual((response.status, response.getheader("icy-name"), body), (200, "Old", b"sound"))

    def test_data_arrives_before_the_upstream_finishes(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(handler):
            handler.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Type: audio/mpeg\r\n\r\nfirst")
            release.wait(5)

        self.mock.routes["/live.mp3"] = slow
        relay = self.start_relay("/live.mp3")
        sock = socket.create_connection(("127.0.0.1", relay.server.server_address[1]), timeout=3)
        self.addCleanup(sock.close)
        sock.sendall(b"GET /stream HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n" % relay.server.server_address[1])
        received = b""
        while b"first" not in received:
            received += sock.recv(1024)
        self.assertFalse(release.is_set())

        started = time.monotonic()
        relay.stop()
        self.assertLess(time.monotonic() - started, 4, "stop must interrupt a stalled stream")

    def endless(self, handler):
        handler.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Type: audio/mpeg\r\n\r\n")
        try:
            while True:
                handler.wfile.write(b"x" * 8192)
        except OSError:
            self.upstream_closed.set()

    def test_player_disconnect_releases_the_upstream(self):
        self.upstream_closed = threading.Event()
        self.mock.routes["/live.mp3"] = self.endless
        relay = self.start_relay("/live.mp3")
        port = relay.server.server_address[1]
        sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        sock.sendall(b"GET /stream HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n" % port)
        sock.recv(1024)
        sock.close()
        self.assertTrue(self.upstream_closed.wait(5))
        with relay.server.idle:
            self.assertTrue(relay.server.idle.wait_for(lambda: relay.server.active == 0, 5))
        self.assertEqual(relay.server.tracker.sockets, set())
        self.assertNotIn("Traceback", self.output.getvalue())

    def test_connection_limit_and_recovery(self):
        self.mock.routes["/a.mp3"] = audio()
        with mock.patch.object(rr.RelayServer.__init__, "__defaults__", (2,)):
            relay = self.start_relay("/a.mp3")
        port = relay.server.server_address[1]
        idle = [socket.create_connection(("127.0.0.1", port), timeout=3) for _ in range(2)]
        for sock in idle:
            self.addCleanup(sock.close)
        response, _ = self.get(relay)
        self.assertEqual(response.status, 503)
        for sock in idle:
            sock.close()
        with relay.server.idle:
            self.assertTrue(relay.server.idle.wait_for(lambda: relay.server.active == 0, 5))
        self.assertEqual(self.get(relay)[0].status, 200)

    def test_concurrent_players(self):
        self.mock.routes["/a.mp3"] = audio()
        relay = self.start_relay("/a.mp3")
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.get(relay)[1])) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(results, [AUDIO] * 6)

    def test_playlist_failover(self):
        self.mock.routes["/list.pls"] = 200, {"Content-Type": "audio/x-scpls"}, (
            b"[playlist]\nFile1=/dead\nFile2=/web\nFile3=/good\n")
        self.mock.routes["/web"] = page("<html>error</html>")
        self.mock.routes["/good"] = audio()
        relay = self.start_relay("/list.pls")
        self.assertEqual(self.get(relay)[1], AUDIO)

    def test_station_page_is_reread_for_fresh_tokens(self):
        tokens = iter(range(1, 9))

        def station(handler):
            body = b'<source src="/a.mp3?t=%d">' % next(tokens)
            handler.send_response(200)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        self.mock.routes["/station"] = station
        for number in (2, 3):
            self.mock.routes["/a.mp3?t=%d" % number] = audio()
        relay = self.start_relay("/station")
        self.assertEqual(self.get(relay)[1], AUDIO)
        self.assertEqual(self.get(relay)[1], AUDIO)
        self.assertEqual(self.mock.requests[-1][0], "/a.mp3?t=3")

    def test_upstream_errors_are_generic_and_do_not_leak_urls(self):
        self.mock.routes["/a.mp3?token=SECRET"] = 403, {}, b"denied"
        relay = self.start_relay("/a.mp3?token=SECRET")
        response, body = self.get(relay)
        self.assertEqual(response.status, 502)
        self.assertNotIn(b"SECRET", body)
        self.assertNotIn("SECRET", self.output.getvalue() + relay.status())
        self.assertIn("403", self.output.getvalue())

    def test_local_request_validation(self):
        self.mock.routes["/a.mp3"] = audio()
        relay = self.start_relay("/a.mp3")
        self.assertEqual(relay.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.get(relay, headers={"Host": "evil.example"})[0].status, 403)
        for path in ("/", "/streams", "/hls/unknown", "/hls/../x", "/stream/http://example.com/"):
            with self.subTest(path=path):
                self.assertEqual(self.get(relay, path)[0].status, 404)
        self.assertEqual(self.get(relay, method="POST")[0].status, 501)
        relay.station = None
        self.assertEqual(self.get(relay)[0].status, 503)


class HlsTests(Base):
    MASTER = ('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",URI="audio/list.m3u8"\n'
              '#EXT-X-STREAM-INF:BANDWIDTH=1\nvariant.m3u8\n')
    MEDIA = ('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n#EXT-X-TARGETDURATION:4\n'
             '#EXTINF:4,\nseg1.ts?sig=abc\n')

    def test_every_hls_request_goes_through_the_relay(self):
        hls = {"Content-Type": "application/vnd.apple.mpegurl"}
        self.mock.routes.update({
            "/h/master.m3u8": (200, hls, self.MASTER.encode()),
            "/h/variant.m3u8": (200, hls, self.MEDIA.encode()),
            "/h/key.bin": (200, {"Content-Type": "application/octet-stream"}, b"0123456789abcdef"),
            "/h/seg1.ts?sig=abc": (200, {"Content-Type": "video/mp2t"}, b"SEGMENT"),
        })
        relay = self.start_relay("/h/master.m3u8")
        response, master = self.get(relay)
        self.assertEqual(response.getheader("Content-Type"), "application/vnd.apple.mpegurl")
        lines = master.decode().splitlines()
        self.assertNotIn(b"variant.m3u8", master)
        self.assertRegex(lines[1], r'URI="/hls/[0-9a-f]{32}\.m3u8"$')
        _, media = self.get(relay, lines[-1])
        self.assertNotIn(b"sig=abc", media)
        media_lines = media.decode().splitlines()
        key = media_lines[1].split('URI="')[1].rstrip('"')
        self.assertEqual(self.get(relay, key)[1], b"0123456789abcdef")
        self.assertEqual(self.get(relay, media_lines[-1])[1], b"SEGMENT")

    def test_media_playlist_polling_reuses_resolution(self):
        self.mock.routes["/station"] = page('<source src="/m.m3u8">')
        self.mock.routes["/m.m3u8"] = 200, {}, self.MEDIA.encode()
        relay = self.start_relay("/station")
        self.get(relay)
        self.get(relay)
        self.assertEqual([path for path, _ in self.mock.requests].count("/station"), 2)

    def test_registry_is_bounded_and_rejects_local_schemes(self):
        registry = rr.HlsRegistry(limit=2)
        paths = [registry.register("http://h.example/%d.ts" % n) for n in range(3)]
        self.assertIsNone(registry.lookup(paths[0][5:]))
        self.assertEqual(len(registry.entries), 2)
        with self.assertRaises(rr.RelayError):
            registry.rewrite("#EXTM3U\nfile:///etc/passwd\n", "http://h.example/a.m3u8")


class CliTests(Base):
    def test_commands_start_status_stop(self):
        self.mock.routes["/a.mp3"] = audio()
        entries = ["start", "status", "bad url", self.url("/a.mp3"), "status", "stop", "status",
                   "start", "help", "q"]
        with mock.patch("builtins.input", side_effect=entries):
            self.assertEqual(rr.main(["--port", "0", "--allow-private"]), 0)
        text = self.output.getvalue()
        for expected in ("Enter a station URL first", "Station: none", "Error:", "Relay: running at http://127.0.0.1:",
                         "Relay: stopped", "Commands:", "Radio Relay stopped."):
            self.assertIn(expected, text)

    def test_port_in_use_is_reported(self):
        self.mock.routes["/a.mp3"] = audio()
        relay = self.start_relay("/a.mp3")
        other = rr.Relay(relay.server.server_address[1], allow_private=True)
        self.assertFalse(rr.start_relay(other))
        self.assertIn("may be in use", self.output.getvalue())

    def test_restart_on_the_same_port(self):
        self.mock.routes["/a.mp3"] = audio()
        relay = self.start_relay("/a.mp3")
        relay.port = relay.server.server_address[1]
        self.get(relay)
        relay.stop()
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", relay.port), timeout=1).close()
        relay.start()
        self.assertEqual(self.get(relay)[1], AUDIO)

    def test_script_starts_and_exits(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "radio_relay.py")
        result = subprocess.run([sys.executable, script, "--port", "0"], input="q\n",
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Radio Relay stopped.", result.stdout)


class InstallerTests(unittest.TestCase):
    def test_installs_only_the_expected_program(self):
        program = b"print('radio')\n"
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "radio_relay.py")
            target = Path(folder, "target")
            with mock.patch.object(install, "__file__", str(Path(folder, "install.py"))), \
                    mock.patch.object(install, "SHA256",
                                      hashlib.sha256(program).hexdigest()), \
                    contextlib.redirect_stdout(io.StringIO()):
                source.write_bytes(b"something else\n")
                with self.assertRaises(SystemExit):
                    install.main(["--dir", str(target)])
                self.assertFalse(target.exists())

                source.write_bytes(program.replace(b"\n", b"\r\n"))
                install.main(["--dir", str(target)])
            self.assertEqual((target / "radio_relay.py").read_bytes(), program)
            launcher = "radio_relay.bat" if os.name == "nt" else "radio-relay"
            result = subprocess.run([str(target / launcher)], capture_output=True,
                                    timeout=30)
            self.assertEqual((result.returncode, result.stdout.strip()), (0, b"radio"))


if __name__ == "__main__":
    unittest.main()
