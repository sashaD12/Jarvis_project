"""HTTPS requests that load the root certificates once per process.

requests lets OpenSSL read the certificate file again for every new connection. On the author's
Windows PC that took about 1 s each time, and 5-8 s with a busy disk. From memory it takes 0.1-0.5 s.
"""
import ssl
from functools import lru_cache
from pathlib import Path
from threading import Lock

import certifi
import requests
from requests.adapters import HTTPAdapter

_lock = Lock()


@lru_cache(maxsize=1)
def _load_context() -> ssl.SSLContext:
    roots = Path(certifi.where()).read_text(encoding="ascii", errors="ignore")
    return ssl.create_default_context(cadata=roots)


def _context() -> ssl.SSLContext:
    with _lock:
        return _load_context()


class _Adapter(HTTPAdapter):
    def init_poolmanager(self, *args: object, **kwargs: object) -> None:
        super().init_poolmanager(*args, ssl_context=_context(), **kwargs)

    def cert_verify(self, conn: object, url: str, verify: object, cert: object) -> None:
        super().cert_verify(conn, url, verify, cert)
        if verify is True:
            conn.ca_certs = None  # The shared context already has these roots.


def _request(method: str, url: str, **kwargs: object) -> requests.Response:
    # A connection kept open could hang after sleep or a network change, so each request gets its own.
    with requests.Session() as session:
        if url.startswith("https://"):
            session.mount("https://", _Adapter())
        return session.request(method, url, **kwargs)


def get(url: str, **kwargs: object) -> requests.Response:
    return _request("GET", url, **kwargs)


def post(url: str, **kwargs: object) -> requests.Response:
    return _request("POST", url, **kwargs)
