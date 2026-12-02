import io

from PIL import Image, ImageDraw

from realtybot.photo import dhash, hamming


def make_image(seed: int, size=(640, 480)) -> bytes:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    for i in range(12):
        x = (seed * 37 + i * 53) % size[0]
        y = (seed * 71 + i * 29) % size[1]
        draw.rectangle([x, y, x + 120, y + 90], fill=(i * 20 % 255, seed * 31 % 255, i * 40 % 255))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_same_image_same_hash():
    data = make_image(1)
    assert dhash(data) == dhash(data)


def test_resize_and_recompress_keeps_hash():
    data = make_image(2)
    img = Image.open(io.BytesIO(data)).resize((320, 240))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=60)
    assert hamming(dhash(data), dhash(buf.getvalue())) <= 6


def test_different_images_differ():
    assert hamming(dhash(make_image(3)), dhash(make_image(99))) > 6
