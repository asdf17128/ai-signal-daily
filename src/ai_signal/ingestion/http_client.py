from __future__ import annotations

import time
from typing import Any

import httpx

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
}


class HttpClient:
    """Resilient synchronous HTTP client with retry and polite defaults."""

    def __init__(self, timeout: float = 20.0, max_retries: int = 3) -> None:
        self.max_retries = max_retries
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers=DEFAULT_HEADERS,
        )

    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self._client.get(url, params=params, headers=headers)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries - 1:
                    time.sleep(1.5 * (2**attempt))
                    continue
                resp.raise_for_status()
                return resp
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt < self.max_retries - 1:
                    time.sleep(1.0 * (2**attempt))
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def get_text(self, url: str, **kwargs: Any) -> str:
        return self.get(url, **kwargs).text

    def get_json(self, url: str, **kwargs: Any) -> Any:
        return self.get(url, **kwargs).json()

    def download_to_file(
        self,
        url: str,
        dest_path: str | Any,
        *,
        max_bytes: int = 260 * 1024 * 1024,
        timeout: float = 120.0,
    ) -> int:
        """Stream a remote media file to disk safely with a hard byte cap."""
        written = 0
        with self._client.stream("GET", url, timeout=timeout) as resp:
            resp.raise_for_status()
            with open(dest_path, "wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError(f"Audio download exceeded {max_bytes} bytes limit")
                    fh.write(chunk)
        return written

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
