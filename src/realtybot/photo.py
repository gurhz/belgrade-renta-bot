"""Перцептивный хеш фото — главный сигнал дедупа между площадками."""
from __future__ import annotations

import io
from typing import Iterable

from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True


def dhash(data: bytes, size: int = 8) -> int:
    """64-битный difference hash. Устойчив к ресайзу, сжатию и лёгкой обрезке."""
    img = Image.open(io.BytesIO(data)).convert("L")
    img = img.resize((size + 1, size), Image.LANCZOS)
    px = list(img.getdata())
    bits = 0
    for row in range(size):
        base = row * (size + 1)
        for col in range(size):
            bits = (bits << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def similar(a: int, b: int, tolerance: int = 6) -> bool:
    return hamming(a, b) <= tolerance


def best_match(a: int, others: Iterable[int], tolerance: int = 6) -> int | None:
    for other in others:
        if similar(a, other, tolerance):
            return other
    return None
