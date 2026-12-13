"""Offline ASGI contract checks. Run with the wrapper beside this file."""
import asyncio
import sys
import types
import unittest
from unittest.mock import patch

with patch.dict(sys.modules, {"tv_fast_v32": types.SimpleNamespace(app=None)}):
    import stremio_movie_cors_360 as wrapper


WEB = b"https://web.stremio.com"
LOCAL = "/stream/movie/afzlib:" + "d" * 24 + ".json"
ALLOW = b"access-control-allow-origin"


class CorsTests(unittest.TestCase):
    def request(self, path=LOCAL, origins=(WEB,), method="GET", status=200,
                mime=b"application/json; charset=utf-8", extra=(), typ="http"):
        src = [(b"content-type", mime), (b"x-afz-device-class", b"tv"), *extra]
        payload = b'{"streams":[{"name":"AFZ Play Best"}]}'
        data = {"type": typ, "method": method, "path": path,
                "headers": [(b"origin", v) for v in origins]}
        messages = []

        async def original(scope, receive, send):
            self.assertIs(data, scope)
            await send({"type": "http.response.start", "status": status, "headers": src})
            await send({"type": "http.response.body", "body": payload})

        async def capture(message):
            messages.append(message)

        with patch.object(wrapper, "tv_app", original):
            asyncio.run(wrapper.app(data, None, capture))
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1]["body"], payload)
        self.assertEqual(messages[0]["status"], status)
        headers = messages[0]["headers"]
        self.assertEqual(headers[:len(src)], src)
        self.assertNotIn(b"access-control-allow-credentials", dict(headers))
        return headers

    def test_read_list(self):
        for request in ({}, {"path": "/stream/movie/tt11460992.json"}, {"method": "HEAD"}):
            with self.subTest(request=request):
                hdr = self.request(**request)
                self.assertEqual([v for k, v in hdr if k == ALLOW], [WEB])
                self.assertIn((b"vary", b"Origin"), hdr)

    def test_other_origins(self):
        for origins in [(), (b"null",), (b"http://web.stremio.com",),
                        (WEB+b".test",), (WEB, WEB), (b"https://example.org",)]:
            with self.subTest(origins=origins):
                headers = self.request(origins=origins)
                self.assertNotIn(ALLOW, dict(headers))
                self.assertIn((b"vary", b"Origin"), headers)

    def test_out_of_scope(self):
        for path in ["/manifest.json", "/catalog/movie/afz_local_ready.json",
                     "/stream/series/tt11460992.json", "/stream/movie/tt12345.json/x",
                     "/stream/movie/afzlib:invalid.json", "/media/sample",
                     "/auto-stream/tt11460992/best", "/admin", "/setup"]:
            with self.subTest(path=path):
                self.assertEqual(len(self.request(path=path)), 2)

    def test_never_extend_other_responses(self):
        for args in [{"method":"POST"}, {"method":"OPTIONS"}, {"method":"DELETE"},
                     {"typ":"websocket"}, {"status":302}, {"status":404}, {"status":503},
                     {"mime":b"video/mp4"}, {"mime":b"text/html"}]:
            self.assertEqual(len(self.request(**args)), 2)

    def test_respect_existing_policy(self):
        self.assertEqual(len(self.request(extra=[(ALLOW,b"https://example.org")])), 3)
        for val in [b"Accept, ORIGIN", b"*"]:
            self.assertEqual(len(self.request(extra=[(b"vary",val)])), 4)


if __name__ == "__main__":
    unittest.main()
