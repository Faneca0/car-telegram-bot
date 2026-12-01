"""Build a historical side-by-side from OCR-associated listing photos."""
from PIL import Image, ImageDraw, ImageOps

from history_sources import day


def image_hash(image):
    small = ImageOps.grayscale(image).resize((9, 8), Image.Resampling.LANCZOS)
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (small.getpixel((x, y)) > small.getpixel((x + 1, y)))
    return bits


def side_by_side(photos):
    ordered = sorted((stamp, index, image) for index, (image, stamp) in enumerate(photos) if day(stamp))
    for start, _, first in ordered:
        first_hash = image_hash(first)
        for end, _, last in reversed(ordered):
            if end <= start or (first_hash ^ image_hash(last)).bit_count() < 5:
                continue
            canvas = Image.new('RGB', (960, 400), '#eef2f4')
            draw = ImageDraw.Draw(canvas)
            for x, stamp, original in ((0, start, first), (480, end, last)):
                image = ImageOps.contain(original, (470, 370), Image.Resampling.LANCZOS)
                canvas.paste(image, (x + (480 - image.width) // 2, (370 - image.height) // 2))
                draw.text((x + 8, 380), 'Anuncio: ' + stamp, fill='#17252b')
            return canvas, f'Publicações de {start} e {end} · associação indicativa por OCR'
    return None
