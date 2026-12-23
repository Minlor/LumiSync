"""Render sign-in codes with Qt, including in the offline integration check."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from qrcode import QRCode


def sign_in_qr(data: str) -> QImage:
    code = QRCode()
    code.add_data(data)
    rows = code.get_matrix()  # Includes the four-module white border.
    # Draw whole modules so scaling cannot introduce grey edges or uneven widths.
    scale = max(1, 230 // len(rows))
    size = len(rows) * scale
    image = QImage(size, size, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        for y, row in enumerate(rows):
            for x, dark in enumerate(row):
                if dark:
                    painter.fillRect(x * scale, y * scale, scale, scale, Qt.GlobalColor.black)
    finally:
        painter.end()
    return image
