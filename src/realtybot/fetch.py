"""Загрузка страниц: HTTP -> curl_cffi -> Playwright.

Порядок важен: браузер — дорогой, включаем только когда лёгкий клиент не дал данных.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

from .config import PROXY_URL, ROOT

log = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "sr-RS,sr;q=0.9,en;q=0.8,ru;q=0.7",
    "Cache-Control": "no-cache",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}

try:  # опционально
    from curl_cffi import requests as _cffi
    HAS_CFFI = True
except Exception:  # pragma: no cover
    _cffi = None
    HAS_CFFI = False

try:  # опционально
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except Exception:  # pragma: no cover
    sync_playwright = None
    HAS_PLAYWRIGHT = False


class FetchError(RuntimeError):
    pass


class Fetcher:
    def __init__(self, timeout: float = 25.0, retries: int = 2, cache_dir: Path | None = None):
        self.timeout = timeout
        self.retries = retries
        self.cache_dir = cache_dir
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    # --- http ---------------------------------------------------------

    def _http(self, url: str, proxy: str | None = None) -> tuple[int, str]:
        proxy = proxy if proxy is not None else PROXY_URL
        if HAS_CFFI:
            proxies = {"http": proxy, "https": proxy} if proxy else None
            resp = _cffi.get(url, headers=HEADERS, impersonate="chrome", timeout=self.timeout, proxies=proxies)
            return resp.status_code, resp.text
        with httpx.Client(headers=HEADERS, timeout=self.timeout, follow_redirects=True, proxy=proxy or None) as client:
            resp = client.get(url)
            return resp.status_code, resp.text

    def get(self, url: str, force_browser: bool = False, proxy: str | None = None,
            headless: bool = True, profile: str = "") -> str:
        cached = self._cache_read(url)
        if cached and not force_browser:
            return cached

        if not force_browser:
            for attempt in range(self.retries + 1):
                try:
                    status, text = self._http(url, proxy)
                    if status == 200 and len(text) > 1000:
                        self._cache_write(url, text)
                        return text
                    log.warning("http %s -> %s (%s bytes)", url, status, len(text))
                except Exception as exc:  # noqa: BLE001
                    log.warning("http %s failed: %s", url, exc)
                time.sleep(1.5 * (attempt + 1))

        last_error: Exception | None = None
        for attempt in range(2):
            try:
                text = self._browser(url, proxy, headless, profile)
                self._cache_write(url, text)
                return text
            except FetchError as exc:
                last_error = exc
                log.warning("browser %s failed (attempt %s): %s", url, attempt + 1, str(exc)[:120])
                time.sleep(2)
        raise last_error  # type: ignore[misc]
    # --- browser ------------------------------------------------------

    def _navigate(self, page, url: str) -> str:
        page.goto(url, wait_until="commit", timeout=45_000)
        for state in ("domcontentloaded", "networkidle"):
            try:
                page.wait_for_load_state(state, timeout=15_000 if state == "domcontentloaded" else 8_000)
            except Exception:  # noqa: BLE001
                pass
        page.wait_for_timeout(1500)
        return page.content()

    def _browser(self, url: str, proxy: str | None = None,
                 headless: bool = True, profile: str = "") -> str:
        if not HAS_PLAYWRIGHT:
            raise FetchError("нужен browser-режим, но playwright не установлен")
        proxy = proxy if proxy is not None else PROXY_URL
        proxy_cfg = {"server": proxy} if proxy else None
        args = ["--disable-blink-features=AutomationControlled"]
        try:
            with sync_playwright() as pw:
                if profile:
                    path = Path(profile)
                    if not path.is_absolute():
                        path = ROOT / path
                    path.mkdir(parents=True, exist_ok=True)
                    context = pw.chromium.launch_persistent_context(
                        str(path),
                        channel="chrome",
                        headless=headless,
                        proxy=proxy_cfg,
                        user_agent=UA,
                        locale="sr-RS",
                        viewport={"width": 1280, "height": 800},
                        args=args + ["--window-position=-32000,-32000"],
                    )
                    try:
                        return self._navigate(context.new_page(), url)
                    finally:
                        context.close()

                browser = pw.chromium.launch(headless=headless, args=args, proxy=proxy_cfg)
                try:
                    ctx = browser.new_context(
                        user_agent=UA,
                        locale="sr-RS",
                        viewport={"width": 1440, "height": 900},
                    )
                    return self._navigate(ctx.new_page(), url)
                finally:
                    browser.close()
        except Exception as exc:  # noqa: BLE001
            raise FetchError(f"browser fetch failed for {url}: {exc}") from exc

    # --- cache --------------------------------------------------------

    def _cache_key(self, url: str) -> str:
        import hashlib

        return hashlib.sha1(url.encode()).hexdigest()[:20]

    def _cache_read(self, url: str) -> str | None:
        if not self.cache_dir:
            return None
        path = self.cache_dir / f"{self._cache_key(url)}.html"
        return path.read_text(encoding="utf-8", errors="ignore") if path.exists() else None

    def _cache_write(self, url: str, text: str) -> None:
        if not self.cache_dir:
            return
        (self.cache_dir / f"{self._cache_key(url)}.html").write_text(text, encoding="utf-8")


def fetch_image(url: str, timeout: float = 20.0) -> bytes:
    """Фото тянем обычным httpx: реферер и куки площадок не нужны."""
    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": UA}) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.content
