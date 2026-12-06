import sys
sys.path.insert(0, "/home/coolyo/afz-nuvio-catalog-20261016/origin")
from origin_noh3_r2 import app
from afz_imdb_ratings import install_fastapi
install_fastapi(app)

from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "HEAD"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)
