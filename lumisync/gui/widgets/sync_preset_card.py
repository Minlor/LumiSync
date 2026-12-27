"""Save and recall the current mode's tuning without starting a stream."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QMenu, QMessageBox, QPushButton, QWidget

from ..controllers.sync_controller import SyncController
from .product_controls import ProductComboBox
from .settings_card import SettingsCard


class SyncPresetCard(SettingsCard):
    def __init__(self, controller: SyncController, mode: str) -> None:
        controls = QWidget()
        super().__init__("layers.svg", "Preset", control=controls)
        self.controller = controller
        self.mode = mode
        self._description = (
            "Save brightness and screen tuning."
            if mode == "monitor" else "Save brightness, reaction, palette and music tuning."
        )
        layout = QHBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.combo = ProductComboBox()
        self.combo.setAccessibleName(f"{mode.capitalize()} sync preset")
        self.combo.setFixedWidth(172)
        # Activation also fires when reselecting a preset to undo live edits.
        self.combo.activated.connect(self._apply)
        layout.addWidget(self.combo)
        self.save_button = QPushButton("Save as…")
        self.save_button.clicked.connect(self._save_as)
        layout.addWidget(self.save_button)
        self.manage_button = QPushButton("Manage")
        menu = QMenu(self.manage_button)
        self.update_action = menu.addAction("Update preset", self._update)
        self.rename_action = menu.addAction("Rename…", self._rename)
        self.delete_action = menu.addAction("Delete…", self._delete)
        self.manage_button.setMenu(menu)
        layout.addWidget(self.manage_button)
        controller.preset_selected.connect(self._refresh)
        controller.tuning_changed.connect(self._show_edits)
        self._refresh(mode, "")

    def _refresh(self, mode: str, name: str) -> None:
        if mode != self.mode:
            return
        names = self.controller.preset_names(mode)
        self.combo.clear()
        self.combo.setPlaceholderText("Choose preset" if names else "No presets")
        self.combo.addItems(names)
        # Let long names share a prefix without making the card itself wider.
        width = self.combo.width()
        for index, item in enumerate(names):
            width = max(width, self.combo.fontMetrics().horizontalAdvance(item) + 60)
            self.combo.setItemData(index, f"<span>{escape(item)}</span>", Qt.ItemDataRole.ToolTipRole)
        self.combo.view().setMinimumWidth(min(width, self.screen().availableGeometry().width()))
        self.combo.setCurrentIndex(self.combo.findText(name))
        self.combo.setToolTip(self.combo.currentData(Qt.ItemDataRole.ToolTipRole) or "")
        self.combo.setEnabled(bool(names))
        self.manage_button.setEnabled(bool(name))
        self._show_edits()

    def _show_edits(self) -> None:
        name = self.combo.currentText()
        edited = bool(name) and not self.controller.preset_matches(self.mode, name)
        self.update_action.setEnabled(edited)
        description = (
            "Edited. Choose this preset again to restore it." if edited else self._description
        )
        if self.description_label.text() != description:
            self.set_description(description)
            self.combo.setAccessibleDescription(description)

    def _apply(self, index: int) -> None:
        self.controller.apply_preset(self.mode, self.combo.itemText(index))

    def _save_as(self) -> None:
        self._prompt_name()

    def _rename(self) -> None:
        self._prompt_name(self.combo.currentText())

    def _prompt_name(self, old_name: str = "") -> None:
        title = "Rename preset" if old_name else f"Save {self.mode.capitalize()} preset"
        name = old_name
        while True:
            name, accepted = QInputDialog.getText(self, title, "Preset name", text=name)
            if not accepted:
                return
            try:
                if old_name:
                    self.controller.rename_preset(self.mode, old_name, name)
                else:
                    self.controller.save_preset(self.mode, name)
                return
            except ValueError as exc:
                QMessageBox.warning(self, title, str(exc))

    def _update(self) -> None:
        name = self.combo.currentText()
        answer = QMessageBox.question(
            self, "Update preset",
            f"<p>Replace the settings in <b>{escape(name)}</b> with your current tuning?</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.save_preset(self.mode, name, replace=True)

    def _delete(self) -> None:
        name = self.combo.currentText()
        answer = QMessageBox.question(
            self, "Delete preset",
            f"<p>Delete <b>{escape(name)}</b>? Your current tuning will stay in use.</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.delete_preset(self.mode, name)
