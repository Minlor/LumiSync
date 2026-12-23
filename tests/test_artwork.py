import threading
import unittest
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage, QImageWriter, QPainter

from lumisync.sync import artwork


def _encode(image: QImage, image_format: str = "PNG") -> bytes:
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    if not QImageWriter(output, image_format.encode("ascii")).write(image):
        raise AssertionError(f"Could not create {image_format} artwork")
    return bytes(output.data().data())


def _sample_artwork(image_format: str = "PNG") -> bytes:
    image = QImage(90, 30, QImage.Format.Format_RGB32)
    with QPainter(image) as painter:
        painter.fillRect(0, 0, 30, 30, QColor(230, 30, 45))
        painter.fillRect(30, 0, 30, 30, QColor(25, 200, 90))
        painter.fillRect(60, 0, 30, 30, QColor(35, 80, 230))
    return _encode(image, image_format)


class ArtworkPaletteTests(unittest.TestCase):
    def test_extract_palette_finds_rich_dominant_colors(self):
        for image_format in ("PNG", "JPEG", "BMP", "WEBP"):
            with self.subTest(image_format=image_format):
                palette = artwork.extract_palette(_sample_artwork(image_format))
                self.assertGreaterEqual(len(palette), 3)
                self.assertTrue(any(r > g and r > b for r, g, b in palette))
                self.assertTrue(any(g > r and g > b for r, g, b in palette))
                self.assertTrue(any(b > r and b > g for r, g, b in palette))

    def test_neutral_gradient_keeps_aspect_ratio_and_palette_limit(self):
        image = QImage(511, 73, QImage.Format.Format_RGB32)
        with QPainter(image) as painter:
            for x in range(image.width()):
                value = x // 2
                painter.fillRect(x, 0, 1, image.height(), QColor(value, value, value))
        data = _encode(image)
        thumbnail = artwork._thumbnail(data)
        self.assertEqual(thumbnail.width(), 96)
        self.assertAlmostEqual(thumbnail.height(), 96 / 7, delta=1)
        palette = artwork.extract_palette(data, color_count=3)
        self.assertEqual(len(palette), 3)
        self.assertTrue(all(r == g == b for r, g, b in palette))
        self.assertEqual(artwork.extract_palette(data, color_count=0), [])

    def test_dominant_colour_preserves_the_average_of_close_shades(self):
        image = QImage(5, 3, QImage.Format.Format_RGB32)
        with QPainter(image) as painter:
            painter.fillRect(0, 0, 2, 3, QColor(200, 0, 0))
            painter.fillRect(2, 0, 2, 3, QColor(220, 0, 0))
            painter.fillRect(4, 0, 1, 3, QColor(0, 255, 0))
        self.assertEqual(artwork.extract_palette(_encode(image), color_count=1), [(227, 0, 0)])

    def test_extract_palette_handles_invalid_or_missing_artwork(self):
        self.assertEqual(artwork.extract_palette(None), [])
        self.assertEqual(artwork.extract_palette(b"not an image"), [])
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
               b'<rect width="10" height="10" fill="red"/></svg>')
        self.assertEqual(artwork.extract_palette(svg), [])

    def test_rejects_oversized_artwork_before_reading_pixels(self):
        data = _sample_artwork()
        with patch.object(artwork, "MAX_ARTWORK_BYTES", len(data) - 1):
            self.assertEqual(artwork.extract_palette(data), [])
        with patch.object(artwork, "MAX_ARTWORK_PIXELS", 90 * 30 - 1):
            self.assertEqual(artwork.extract_palette(data), [])

    def test_provider_updates_from_a_media_thumbnail(self):
        provider = artwork.ArtworkPaletteProvider(fetcher=_sample_artwork)

        colors = provider.refresh_now()

        self.assertGreaterEqual(len(colors), 3)

    def test_provider_clears_to_fallback_when_media_lookup_fails(self):
        def fail() -> bytes:
            raise RuntimeError("player disappeared")

        provider = artwork.ArtworkPaletteProvider(fetcher=fail)
        self.assertEqual(provider.refresh_now(), ())

    def test_get_colors_never_waits_for_the_media_provider(self):
        release = threading.Event()

        def wait_for_release() -> bytes:
            release.wait(timeout=1.0)
            return _sample_artwork()

        provider = artwork.ArtworkPaletteProvider(fetcher=wait_for_release)
        self.assertEqual(provider.get_colors(), ())
        release.set()
        worker = provider._worker
        if worker is not None:
            worker.join(timeout=1.0)
        self.assertGreaterEqual(len(provider.get_colors()), 3)


if __name__ == "__main__":
    unittest.main()
