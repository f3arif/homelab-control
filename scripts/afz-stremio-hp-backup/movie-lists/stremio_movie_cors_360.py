"""Give the Stremio WebView read access to movie list JSON on the private edge."""
import re

from tv_fast_v32 import app as tv_app

WEB = b"https://web.stremio.com"
MOVIE_LIST = re.compile(r"/stream/movie/(?:afzlib:[a-f0-9]{24}|tt[0-9]{5,10})\.json")


async def app(scope, receive, send):
    if (scope["type"] != "http" or scope["method"] not in ("GET", "HEAD")
            or not MOVIE_LIST.fullmatch(scope["path"])):
        return await tv_app(scope, receive, send)

    origins = [v for k, v in scope["headers"] if k.lower() == b"origin"]

    async def send_list(message):
        if message["type"] == "http.response.start" and message["status"] == 200:
            headers = list(message.get("headers", ()))
            fields = {k.lower(): v for k, v in headers}
            mime = fields.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
            if mime == b"application/json" and b"access-control-allow-origin" not in fields:
                # Vary on every eligible variant, including responses to native clients.
                vary = {s.strip().lower() for k, v in headers if k.lower() == b"vary"
                        for s in v.split(b",")}
                if not vary.intersection({b"*", b"origin"}):
                    headers.append((b"vary", b"Origin"))
                if origins == [WEB]:
                    headers.append((b"access-control-allow-origin", WEB))
                message = dict(message, headers=headers)
        await send(message)

    return await tv_app(scope, receive, send_list)
