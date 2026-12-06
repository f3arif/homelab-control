"""Exercise the deployed AFZ origin wrapper over loopback HTTP."""
import json
import runpy
import socket
import sys
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

candidate = Path(sys.argv.pop(1))
payload = {"metas": [{"id": "tt1234567", "name": "Fixture movie"}]}

class BrowserCatalogResponseTest(unittest.TestCase):
    def setUp(self):
        origin = types.ModuleType("origin_noh3_r2")
        ratings = types.ModuleType("afz_imdb_ratings")
        origin.app = FastAPI()

        @origin.app.api_route("/{path:path}", methods=["GET", "HEAD", "POST"])
        def route(path: str, request: Request):
            if request.method == "POST":
                return JSONResponse({"error": "owner action required"}, status_code=403)
            if path == "unavailable":
                return JSONResponse({"error": "upstream unavailable"}, status_code=503)
            if path == "range":
                return Response(b"fixture", status_code=206, headers={
                    "Content-Range": "bytes 0-6/7", "Accept-Ranges": "bytes"})
            return JSONResponse(payload)

        def install_fastapi(app):
            @app.middleware("http")
            async def ratings_marker(request, call_next):
                response = await call_next(request)
                response.headers["X-AFZ-Ratings-Fixture"] = "preserved"
                return response

        ratings.install_fastapi = install_fastapi
        with patch.dict(sys.modules, {"origin_noh3_r2": origin, "afz_imdb_ratings": ratings}):
            live = runpy.run_path(str(candidate))
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(live["app"], log_level="error", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 3
        while not self.server.started and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.server.started)

    def tearDown(self):
        self.server.should_exit = True
        self.thread.join(3)
        self.sock.close()

    def request(self, method, path, headers):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}" + path,
                                         method=method, headers=headers)
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def test_web_client_can_read_forwarded_catalog_and_ratings(self):
        status, headers, body = self.request("GET", "/catalog/movie/afz_local_ready.json",
                                             {"Origin": "https://web.stremio.com"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("access-control-allow-origin"), "*")
        self.assertEqual(headers.get("x-afz-ratings-fixture"), "preserved")
        self.assertEqual(json.loads(body), payload)

    def test_unavailable_source_remains_visible_to_browser(self):
        status, headers, body = self.request("GET", "/unavailable",
                                             {"Origin": "https://web.stremio.com"})
        self.assertEqual(status, 503)
        self.assertEqual(headers.get("access-control-allow-origin"), "*")
        self.assertEqual(json.loads(body), {"error": "upstream unavailable"})

    def test_range_preflight_and_byte_headers(self):
        status, _, _ = self.request("OPTIONS", "/range", {
            "Origin": "https://web.stremio.com",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Range"})
        self.assertEqual(status, 200)
        status, headers, body = self.request("GET", "/range", {
            "Origin": "https://web.stremio.com", "Range": "bytes=0-6"})
        self.assertEqual(status, 206)
        self.assertEqual(body, b"fixture")
        self.assertEqual(headers["content-range"], "bytes 0-6/7")
        self.assertIn("Content-Range", headers.get("access-control-expose-headers", ""))

    def test_browser_write_is_rejected_by_preflight_and_existing_route(self):
        status, _, _ = self.request("OPTIONS", "/catalog/movie/afz_local_ready.json", {
            "Origin": "https://web.stremio.com",
            "Access-Control-Request-Method": "POST"})
        self.assertEqual(status, 400)
        status, _, body = self.request("POST", "/catalog/movie/afz_local_ready.json",
                                       {"Origin": "https://web.stremio.com"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body), {"error": "owner action required"})

if __name__ == "__main__":
    unittest.main()
