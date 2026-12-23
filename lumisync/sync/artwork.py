"""Non-blocking color palettes from the current media artwork (Windows, Linux)."""

from __future__ import annotations

import asyncio
import colorsys
import sys
import threading
import time
from typing import Callable

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageReader

from .audio import RGB


MAX_ARTWORK_BYTES = 8 * 1024 * 1024
MAX_ARTWORK_PIXELS = 4096 * 4096
_ARTWORK_FORMATS = {b"png", b"jpeg", b"webp", b"gif", b"bmp"}


def _thumbnail(data: bytes) -> QImage:
    """Read the first raster frame on the worker, without a GUI application."""
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    if reader.format().data() not in _ARTWORK_FORMATS:
        return QImage()
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > MAX_ARTWORK_PIXELS:
        return QImage()
    if max(size.width(), size.height()) > 96:
        target = size.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(target.expandedTo(QSize(1, 1)))
    return reader.read().convertToFormat(QImage.Format.Format_RGBA8888)


def _dominant_colors(image: QImage, limit: int) -> list[tuple[int, RGB]]:
    # RGBA8888 has no row padding. Group nearby shades by the top three
    # bits of each channel, but keep the original mean RGB of each group.
    pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(-1, 4)[:, :3]
    bins = (pixels >> 5) @ np.array([64, 8, 1])
    counts = np.bincount(bins)
    occupied = np.flatnonzero(counts)
    top = occupied[np.argsort(counts[occupied])[-limit:]]
    sums = np.stack([np.bincount(bins, weights=channel)[top] for channel in pixels.T], axis=1)
    means = np.rint(sums / counts[top, None]).astype(int)
    return [(int(counts[index]), (r, g, b)) for index, (r, g, b) in zip(top, means.tolist())]


def extract_palette(image_bytes: bytes | None, color_count: int = 6) -> list[RGB]:
    """Extract a compact, saturated palette from encoded cover artwork."""
    if not image_bytes or len(image_bytes) > MAX_ARTWORK_BYTES or color_count <= 0:
        return []

    image = _thumbnail(image_bytes)
    if image.isNull():
        return []

    candidates: list[tuple[float, RGB]] = []
    for population, (red, green, blue) in _dominant_colors(image, max(8, min(32, color_count * 3))):
        hue, saturation, value = colorsys.rgb_to_hsv(
            red / 255.0,
            green / 255.0,
            blue / 255.0,
        )
        if value < 0.08:
            continue

        # Preserve genuinely neutral artwork, but give existing hues enough
        # saturation and luminance to remain recognizable on an LED strip.
        if saturation >= 0.08:
            saturation = min(1.0, max(0.38, saturation * 1.16))
        value = min(1.0, max(0.34, value * 1.08))
        enriched = colorsys.hsv_to_rgb(hue, saturation, value)
        r, g, b = (round(channel * 255) for channel in enriched)
        score = float(population) * (0.35 + saturation) * (0.30 + value)
        candidates.append((score, (r, g, b)))

    palette: list[RGB] = []
    for _score, color in sorted(candidates, reverse=True):
        if all(
            sum((first - second) ** 2 for first, second in zip(color, existing))
            >= 34**2
            for existing in palette
        ):
            palette.append(color)
        if len(palette) >= color_count:
            break
    return palette


async def _current_artwork_bytes() -> bytes | None:
    if sys.platform != "win32":
        return None

    # Import only on Windows so Linux installs can still import music sync.
    from winrt.windows.media.control import (  # type: ignore[import-not-found]
        GlobalSystemMediaTransportControlsSessionManager,
    )
    from winrt.windows.storage.streams import (  # type: ignore[import-not-found]
        DataReader,
    )

    manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
    session = manager.get_current_session() if manager is not None else None
    if session is None:
        return None
    properties = await session.try_get_media_properties_async()
    thumbnail = properties.thumbnail if properties is not None else None
    if thumbnail is None:
        return None

    stream = await thumbnail.open_read_async()
    reader = None
    try:
        size = min(int(stream.size), MAX_ARTWORK_BYTES)
        if size <= 0:
            return None
        reader = DataReader(stream.get_input_stream_at(0))
        loaded = int(await reader.load_async(size))
        if loaded <= 0:
            return None
        payload = bytearray(loaded)
        reader.read_bytes(payload)
        return bytes(payload)
    finally:
        if reader is not None:
            try:
                reader.detach_stream()
            except (OSError, RuntimeError):
                pass
            reader.close()
        stream.close()


def read_current_artwork_bytes() -> bytes | None:
    """Read the current media thumbnail; called on the palette worker thread.

    Windows asks the system media session through winrt on a private event
    loop. Linux asks the MPRIS player on the D-Bus session bus. Other platforms
    have no source and report ``None``, as does every failure.
    """
    if sys.platform.startswith("linux"):
        try:
            from .mpris_artwork import read_artwork_bytes

            return read_artwork_bytes()
        except Exception:
            return None
    try:
        return asyncio.run(_current_artwork_bytes())
    except (ImportError, OSError, RuntimeError):
        return None


class ArtworkPaletteProvider:
    """Poll artwork in the background and expose the most recent palette."""

    def __init__(
        self,
        poll_interval: float = 8.0,
        fetcher: Callable[[], bytes | None] = read_current_artwork_bytes,
    ) -> None:
        self.poll_interval = max(1.0, float(poll_interval))
        self._fetcher = fetcher
        self._colors: tuple[RGB, ...] = ()
        self._next_poll = 0.0
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()

    def get_colors(self) -> tuple[RGB, ...]:
        """Return immediately, starting a refresh in the background if due."""
        worker_to_start = None
        with self._lock:
            now = time.monotonic()
            if now >= self._next_poll and (
                self._worker is None or not self._worker.is_alive()
            ):
                self._next_poll = now + self.poll_interval
                worker_to_start = threading.Thread(
                    target=self._refresh_worker,
                    name="LumiSyncArtworkPalette",
                    daemon=True,
                )
                self._worker = worker_to_start
            colors = self._colors
        if worker_to_start is not None:
            worker_to_start.start()
        return colors

    def refresh_now(self) -> tuple[RGB, ...]:
        """Refresh synchronously; primarily useful for tests and diagnostics."""
        try:
            colors = tuple(extract_palette(self._fetcher()))
        except Exception:
            # Media providers are external to LumiSync. A player disappearing
            # mid-read should simply activate the palette's automatic fallback.
            colors = ()
        with self._lock:
            self._colors = colors
        return colors

    def _refresh_worker(self) -> None:
        try:
            self.refresh_now()
        finally:
            with self._lock:
                self._worker = None
