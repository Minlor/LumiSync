"""Two-action prompt shared by the download and restart steps."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QVBoxLayout, QWidget,
)

from ..resources.icons import IconKey, icon


def confirm_update(parent: QWidget, *, heading: str, message: str, action: str) -> bool:
    dialog = QDialog(parent)
    dialog.setWindowTitle("LumiSync Update")
    dialog.setAccessibleName(heading)
    dialog.setAccessibleDescription(message)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    layout = QVBoxLayout(dialog)
    layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    content = QFrame()
    content.setObjectName("UpdateContent")
    content.setMinimumWidth(428)
    row = QHBoxLayout(content)
    row.setContentsMargins(24, 24, 24, 24)
    row.setSpacing(16)
    logo = QLabel()
    logo.setPixmap(icon(IconKey.APP).pixmap(48, 48))
    row.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)

    text = QVBoxLayout()
    text.setSpacing(6)
    for value, role in ((heading, "header"), (message, "pageDescription")):
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setProperty("role", role)
        label.setWordWrap(True)
        text.addWidget(label)
    row.addLayout(text, 1)
    layout.addWidget(content)

    buttons = QHBoxLayout()
    buttons.setContentsMargins(24, 16, 24, 16)
    buttons.setSpacing(8)
    primary = QPushButton(action)
    primary.setProperty("role", "primary")
    primary.setDefault(True)
    primary.clicked.connect(dialog.accept)
    buttons.addWidget(primary, 1)
    later = QPushButton("Later")
    later.clicked.connect(dialog.reject)
    buttons.addWidget(later, 1)
    layout.addLayout(buttons)

    return dialog.exec() == QDialog.DialogCode.Accepted
