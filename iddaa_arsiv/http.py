"""Hata toleranslı, rate-limit dostu HTTP istemcisi (yalnızca standart kütüphane)."""
from __future__ import annotations

import json
import logging
import random
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

log = logging.getLogger(__name__)

USER_AGENT = "iddaa-arsiv/1.0 (+personal archive; low-frequency)"
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class FetchError(RuntimeError):
    pass


class HttpClient:
    def __init__(self, timeout=20.0, max_retries=4, backoff_base=2.0, min_interval=3.0,
                 headers: dict | None = None, opener=None, sleep=time.sleep):
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.min_interval = min_interval
        self.headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep
        self._last_hit: dict[str, float] = {}

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        wait = self.min_interval - (time.monotonic() - self._last_hit.get(host, -1e9))
        if wait > 0:
            self._sleep(wait)
        self._last_hit[host] = time.monotonic()

    def get_json(self, url: str):
        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle(url)
            delay = self.backoff_base ** attempt + random.uniform(0, 1)
            try:
                req = urllib.request.Request(url, headers=self.headers)
                with self._open(req, timeout=self.timeout) as resp:
                    body = resp.read()
                return json.loads(body.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_err = exc
                if exc.code not in RETRY_STATUS:
                    raise FetchError(f"HTTP {exc.code} (tekrar denenmeyecek): {url}") from exc
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if retry_after and str(retry_after).isdigit():
                    delay = max(delay, min(int(retry_after), 300))
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_err = exc
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise FetchError(f"Yanıt JSON değil (şema/kaynak değişmiş olabilir): {url}") from exc
            if attempt < self.max_retries:
                log.warning("İstek başarısız (%s), %.1fs sonra tekrar [%d/%d]: %s",
                            last_err, delay, attempt + 1, self.max_retries, url)
                self._sleep(delay)
        raise FetchError(f"{self.max_retries + 1} denemede alınamadı: {url} ({last_err})")
