"""Локальный мок-API с JPEG-фото квартир для офлайн-тестов дедупа.

Поднимает `http.server` на 127.0.0.1 со свободным портом и отдаёт:

* ``/img/<slug>/<variant>`` — JPEG-«фотографию» квартиры в нужном варианте;
* ``/listing/<slug>`` — минимальную HTML-карточку с ``og:image`` и парой ``<img>``.

Картинка детерминирована: один и тот же slug всегда даёт один и тот же кадр
(seed — sha256 от имени, без `random` из глобального состояния и без сети).
Все варианты считаются от одного базового кадра и кешируются в памяти.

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

# светло-тёплые тона стен: яркость подобрана так, чтобы +12 % не уходили в клиппинг
WALL_TINTS = ((238, 226, 208), (226, 216, 200), (214, 210, 198), (232, 218, 212))
SOFA_TINTS = ((58, 78, 84), (74, 66, 88), (88, 74, 56), (48, 68, 62), (70, 82, 74))
FLOOR_TINTS = ((150, 112, 78), (128, 98, 72), (112, 94, 78), (160, 128, 94))


def _seed(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode("utf-8")).digest()[:8], "big")


def _lum(rgb: tuple[int, int, int]) -> int:
    return round(0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2])


def _tone(base: tuple[int, int, int], delta: int) -> tuple[int, int, int]:
    """Сдвигает яркость тона, сохраняя оттенок."""
    return tuple(max(0, min(255, c + delta)) for c in base)


def _hgradient(width: int, height: int, left: tuple[int, int, int], right: tuple[int, int, int]) -> Image.Image:
    """Горизонтальный градиент: даёт dHash устойчивый знак перепада даже на стене."""
    strip = Image.new("RGB", (width, 1))
    draw = ImageDraw.Draw(strip)
    for x in range(width):
        t = x / max(1, width - 1)
        draw.point((x, 0), tuple(round(a + (b - a) * t) for a, b in zip(left, right)))
    return strip.resize((width, height), Image.BILINEAR)


def _base_image(name: str) -> Image.Image:
    """Детерминированная «фотография» квартиры: стена, окно, диван, стол, ковёр."""
    rng = random.Random(_seed(name))

    wall_tint = rng.choice(WALL_TINTS)
    # свет падает с одной стороны; направление — главный источник различий между slug
    left_lum = rng.randint(150, 178)
    right_lum = rng.randint(202, 226)
    if rng.random() < 0.5:
        left_lum, right_lum = right_lum, left_lum
    wall_left = _tone(wall_tint, left_lum - _lum(wall_tint))
    wall_right = _tone(wall_tint, right_lum - _lum(wall_tint))

    img = _hgradient(W, WALL_BOTTOM, wall_left, wall_right)

    floor_tint = rng.choice(FLOOR_TINTS)
    floor_lum = rng.randint(96, 138)
    floor_left = _tone(floor_tint, floor_lum - _lum(floor_tint))
    floor_right = _tone(floor_tint, floor_lum + rng.randint(-34, 42) - _lum(floor_tint))
    floor = _hgradient(W, H - WALL_BOTTOM, floor_left, floor_right)
    img.paste(floor, (0, WALL_BOTTOM))

    draw = ImageDraw.Draw(img)

    # плинтус и доски пола: тонкие линии при ресайзе в 9x8 почти не влияют на хеш
    draw.rectangle([0, WALL_BOTTOM - 6, W, WALL_BOTTOM], fill=_tone(floor_tint, -55))
    for x in range(0, W, 58):
        draw.line([(x, WALL_BOTTOM + 8), (x + rng.randint(-4, 4), H)], fill=_tone(floor_tint, -40), width=2)

    # ковёр — крупное пятно яркости в нижней части кадра
    rug_light = rng.random() < 0.5
    rug = _tone(floor_tint, rng.randint(55, 80) if rug_light else rng.randint(-55, -35))
    draw.ellipse([W * 0.12, H * 0.80, W * 0.88, H * 1.02], fill=rug)

    # окно на одной из сторон: яркое пятно — сильный сигнал для dHash
    wx0 = 0.045 if rng.random() < 0.5 else 0.70
    wx1 = wx0 + 0.255
    wy0, wy1 = 0.10, 0.52
    box = [W * wx0, H * wy0, W * wx1, H * wy1]
    draw.rectangle(box, fill=(62, 60, 56))
    sky_top = _tone((186, 206, 224), rng.randint(-8, 10))
    sky_bottom = _tone((214, 226, 236), rng.randint(-6, 8))
    inner = [box[0] + 8, box[1] + 8, box[2] - 8, box[3] - 8]
    sky = _hgradient(int(inner[2] - inner[0]), int(inner[3] - inner[1]), sky_top, sky_bottom)
    img.paste(sky, (int(inner[0]), int(inner[1])))
    mid_x = (inner[0] + inner[2]) / 2
    mid_y = (inner[1] + inner[3]) / 2
    draw = ImageDraw.Draw(img)
    draw.line([(mid_x, inner[1]), (mid_x, inner[3])], fill=(70, 68, 64), width=6)
    draw.line([(inner[0], mid_y), (inner[2], mid_y)], fill=(70, 68, 64), width=6)
    draw.rectangle(inner, outline=(70, 68, 64), width=5)

    # картина на противоположной стене
    px0 = 0.62 if wx0 < 0.5 else 0.10
    draw.rectangle([W * px0, H * 0.13, W * (px0 + 0.17), H * 0.33], fill=(58, 54, 50))
    draw.rectangle([W * px0 + 7, H * 0.13 + 7, W * (px0 + 0.17) - 7, H * 0.33 - 7],
                   fill=_tone(wall_tint, rng.randint(-55, -25)))
    draw.polygon(
        [
            (W * px0 + 12, H * 0.30),
            (W * (px0 + 0.085), H * 0.18),
            (W * (px0 + 0.16), H * 0.30),
        ],
        fill=_tone(wall_tint, rng.randint(10, 35)),
    )

    # диван: тёмная масса слева, подушки светлее
    sofa_tint = rng.choice(SOFA_TINTS)
    sx0, sx1 = 0.05, 0.49
    sy0, sy1 = 0.53, 0.83
    draw.rectangle([W * sx0, H * sy0, W * sx1, H * sy1], fill=_tone(sofa_tint, -12))
    draw.rectangle([W * sx0, H * (sy0 + 0.09), W * sx1, H * sy1], fill=sofa_tint)
    draw.rectangle([W * sx0, H * sy1 - 10, W * sx1, H * sy1], fill=_tone(sofa_tint, -25))
    cushion = _tone(sofa_tint, rng.randint(55, 85))
    draw.rectangle([W * (sx0 + 0.04), H * (sy0 + 0.10), W * (sx0 + 0.17), H * (sy1 - 0.05)], fill=cushion)
    draw.rectangle([W * (sx1 - 0.17), H * (sy0 + 0.10), W * (sx1 - 0.04), H * (sy1 - 0.05)], fill=cushion)

    # стол справа
    table_tint = _tone(floor_tint, rng.randint(20, 45))
    tx0, tx1 = 0.60, 0.88
    ty0, ty1 = 0.69, 0.80
    draw.rectangle([W * tx0, H * ty0, W * tx1, H * ty1], fill=table_tint)
    draw.rectangle([W * tx0, H * ty0, W * tx1, H * ty0 + 12], fill=_tone(table_tint, 26))
    for leg in (tx0 + 0.02, tx1 - 0.04):
        draw.rectangle([W * leg, H * ty1, W * leg + 8, H * 0.87], fill=_tone(table_tint, -45))
    draw.rectangle([W * 0.70, H * 0.64, W * 0.74, H * 0.69], fill=_tone(table_tint, 40))  # ваза

    # торшер в углу
    lamp_x = 0.93 if wx0 < 0.5 else 0.04
    draw.rectangle([W * lamp_x, H * 0.34, W * lamp_x + 5, H * 0.86], fill=(74, 72, 68))
    draw.polygon(
        [
            (W * lamp_x - 0.045, H * 0.34),
            (W * (lamp_x + 0.055), H * 0.34),
            (W * (lamp_x + 0.035), H * 0.24),
            (W * (lamp_x - 0.025), H * 0.24),
        ],
        fill=(234, 226, 200),
    )

    # половина квартир — зеркальные композиции: dHash у них заведомо другой
    if rng.random() < 0.5:
        img = ImageOps.mirror(img)
    return img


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


def _watermark(img: Image.Image) -> Image.Image:
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = int(W * 0.02), int(H * 0.855), int(W * 0.32), int(H * 0.975)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=10, fill=(20, 20, 20, 92))
    try:
        font = ImageFont.load_default(size=34)
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    draw.text((x0 + 14, y0 + 10), "MOCK", font=font, fill=(255, 255, 255, 140))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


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
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="mockapi", daemon=True)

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
