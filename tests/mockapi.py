"""Локальный мок-API с JPEG-фото квартир для офлайн-тестов дедупа.

Поднимает `http.server` на 127.0.0.1 со свободным портом и отдаёт:

* ``/img/<slug>/<variant>`` — JPEG-«фотографию» квартиры в нужном варианте;
* ``/listing/<slug>`` — минимальную HTML-карточку с ``og:image`` и парой ``<img>``.

Картинка детерминирована: один и тот же slug всегда даёт один и тот же кадр
(seed — sha256 от имени, глобальный `random` не используется). Все варианты
считаются от одного базового кадра и кешируются в памяти.

Сцена собрана так, чтобы 8 % кроп не ломал dHash: фон — горизонтальный
градиент, объекты — крупные тёмные зоны с границами, проверенными перебором
(граница не попадает между точками сетки 9x8 исходника и его кропа).
Яркость палитры фиксирована, меняется только оттенок.

    with serve() as api:
        api.img_url("flat-a", "crop")
        api.listing_url("flat-a")
"""
from __future__ import annotations

import hashlib
import html
import random
import threading
import urllib.parse
from contextlib import contextmanager
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

W, H = 640, 420
WALL_BOTTOM = int(H * 0.62)
JPEG_QUALITY = 88
VARIANTS = ("base", "crop", "resize", "q40", "bright", "watermark", "flip")

# Границы тёмной зоны (доля ширины). Перебор по сетке dHash показал, что при
# 8 % кропе эти границы не пересекают ни одну пару соседних отсчётов.
LAYOUTS = (
    (0.10, 0.38),
    (0.10, 0.44),
    (0.16, 0.60),
    (0.16, 0.70),
    (0.18, 0.50),
    (0.28, 0.48),
    (0.28, 0.60),
    (0.38, 0.50),
    (0.38, 0.54),
    (0.38, 0.60),
    (0.38, 0.80),
    (0.42, 0.70),
)

# оттенки; яркость каждой палитры приводится к фиксированному значению
WALL_TINTS = ((238, 226, 208), (214, 222, 230), (226, 214, 222), (222, 226, 210))
FLOOR_TINTS = ((170, 138, 104), (150, 126, 112), (162, 122, 96), (176, 150, 118))
DARK_TINTS = ((58, 66, 78), (70, 58, 52), (52, 70, 64), (66, 62, 54))

WALL_LEFT_LUMA = 160
WALL_RIGHT_LUMA = 205
FLOOR_LEFT_LUMA = 120
FLOOR_RIGHT_LUMA = 155
BLOCK_LUMA = 66


def _seed(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode("utf-8")).digest()[:8], "big")


def _luma(rgb: tuple[int, int, int]) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _shade(tint: tuple[int, int, int], target: float) -> tuple[int, int, int]:
    """Цвет того же оттенка с заданной яркостью."""
    k = target / max(1.0, _luma(tint))
    return tuple(max(0, min(255, round(c * k))) for c in tint)


def _hgradient(width: int, height: int, left: tuple[int, int, int], right: tuple[int, int, int]) -> Image.Image:
    """Горизонтальный градиент: даёт dHash устойчивый знак перепада даже на стене."""
    strip = Image.new("RGB", (width, 1))
    draw = ImageDraw.Draw(strip)
    for x in range(width):
        t = x / max(1, width - 1)
        draw.point((x, 0), tuple(round(a + (b - a) * t) for a, b in zip(left, right)))
    return strip.resize((width, height), Image.BILINEAR)


@lru_cache(maxsize=64)
def _base_image(name: str) -> Image.Image:
    """Детерминированная «фотография»: стена, пол, тёмное окно-диван, торшер."""
    seed = _seed(name)
    rng = random.Random(seed)
    layout = LAYOUTS[seed % len(LAYOUTS)]

    wall = _shade(rng.choice(WALL_TINTS), 228)
    img = _hgradient(W, H, _shade(wall, WALL_LEFT_LUMA), _shade(wall, WALL_RIGHT_LUMA))

    floor = _shade(rng.choice(FLOOR_TINTS), 150)
    img.paste(_hgradient(W, H - WALL_BOTTOM, _shade(floor, FLOOR_LEFT_LUMA),
                         _shade(floor, FLOOR_RIGHT_LUMA)), (0, WALL_BOTTOM))

    draw = ImageDraw.Draw(img)
    dark = _shade(rng.choice(DARK_TINTS), BLOCK_LUMA)
    x0, x1 = layout
    draw.rectangle([W * x0, 0, W * x1, H], fill=dark)

    # плинтус и доски пола — тонкие линии, на хеш почти не влияют
    draw.rectangle([0, WALL_BOTTOM - 6, W, WALL_BOTTOM], fill=_shade(floor, 64))
    for x in range(0, W, 64):
        draw.line([(x, WALL_BOTTOM + 10), (x, H - 4)], fill=_shade(floor, 108), width=2)

    # торшер в свободном углу: тонкий столб и светлый абажур
    lamp_x = 0.94 if x0 < 0.5 else 0.05
    draw.rectangle([W * lamp_x, H * 0.36, W * lamp_x + 3, H * 0.86], fill=_shade(dark, 90))
    draw.polygon(
        [
            (W * (lamp_x - 0.035), H * 0.30),
            (W * (lamp_x + 0.04), H * 0.30),
            (W * (lamp_x + 0.025), H * 0.20),
            (W * (lamp_x - 0.02), H * 0.20),
        ],
        fill=_shade(floor, 205),
    )
    return img


def _watermark(img: Image.Image) -> Image.Image:
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    x0, y0 = int(W * 0.02), int(H * 0.855)
    draw.rounded_rectangle(
        [x0, y0, x0 + int(W * 0.28), y0 + int(H * 0.11)],
        radius=10,
        fill=(20, 20, 20, 70),
    )
    try:
        font = ImageFont.load_default(size=30)
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    draw.text((x0 + 14, y0 + 8), "MOCK", font=font, fill=(255, 255, 255, 120))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def _apply_variant(img: Image.Image, variant: str) -> tuple[Image.Image, int]:
    if variant == "base":
        return img, JPEG_QUALITY
    if variant == "crop":
        cut_x, cut_y = int(W * 0.08), int(H * 0.08)
        return img.crop((cut_x, cut_y, W - cut_x, H - cut_y)), JPEG_QUALITY
    if variant == "resize":
        return img.resize((W // 2, H // 2), Image.LANCZOS), JPEG_QUALITY
    if variant == "q40":
        return img, 40
    if variant == "bright":
        return ImageEnhance.Brightness(img).enhance(1.12), JPEG_QUALITY
    if variant == "watermark":
        return _watermark(img), JPEG_QUALITY
    if variant == "flip":
        return ImageOps.mirror(img), JPEG_QUALITY
    raise KeyError(variant)


@lru_cache(maxsize=128)
def image_bytes(name: str, variant: str) -> bytes:
    """JPEG для пары (slug, вариант). Кеш в памяти — сервер не пересчитывает кадры."""
    if variant not in VARIANTS:
        raise KeyError(variant)
    img, quality = _apply_variant(_base_image(name), variant)
    buf = BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=False, subsampling=2)
    return buf.getvalue()


def _valid_slug(slug: str) -> bool:
    return 1 <= len(slug) <= 64 and all(c.isalnum() or c in "-_." for c in slug)


def listing_html(base_url: str, slug: str) -> str:
    """Минимальная карточка объявления: og:image + пара <img>, как у площадок."""
    base = f"{base_url}/img/{urllib.parse.quote(slug)}/base"
    resized = f"{base_url}/img/{urllib.parse.quote(slug)}/resize"
    safe = html.escape(slug)
    return f"""<!doctype html>
<html lang="sr">
<head>
<meta charset="utf-8">
<title>Stan {safe}, Beograd</title>
<meta property="og:image" content="{html.escape(base)}">
<meta property="og:title" content="Stan {safe}">
</head>
<body>
<h1>Stan {safe}</h1>
<p>450 EUR, 45 m2, 2 sobe</p>
<img src="{html.escape(base)}" alt="soba">
<img src="{html.escape(resized)}" alt="kuhinja">
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MockAPI/1.0"
    # без буфера заголовки и тело уходят двумя пакетами, и на Windows
    # клиент ждёт ~200 мс (delayed ACK) на каждый запрос
    wbufsize = 64 * 1024
    disable_nagle_algorithm = True

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/")]
        try:
            if len(parts) == 3 and parts[0] == "img" and _valid_slug(parts[1]):
                if parts[2] in VARIANTS:
                    self._send(200, "image/jpeg", image_bytes(parts[1], parts[2]))
                    return
            elif len(parts) == 2 and parts[0] == "listing" and _valid_slug(parts[1]):
                page = listing_html(self.server.base_url, parts[1]).encode("utf-8")  # type: ignore[attr-defined]
                self._send(200, "text/html; charset=utf-8", page)
                return
        except Exception:  # noqa: BLE001 — мок не должен ронять тест трейсбеком сервера
            pass
        self._send(404, "text/plain; charset=utf-8", b"not found")

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


class MockAPI:
    """Живой сервер на 127.0.0.1. Использовать через :func:`serve`."""

    def __init__(self) -> None:
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="mockapi",
            daemon=True,
        )

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def img_url(self, slug: str, variant: str = "base") -> str:
        return f"{self.base_url}/img/{urllib.parse.quote(slug)}/{variant}"

    def listing_url(self, slug: str) -> str:
        return f"{self.base_url}/listing/{urllib.parse.quote(slug)}"

    def start(self) -> "MockAPI":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> "MockAPI":
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.stop()


@contextmanager
def serve():
    """Контекстный менеджер: поднять мок на свободном порту и погасить на выходе."""
    with MockAPI() as api:
        yield api
