"""Named sync tuning, isolated from real hardware and the user profile."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox, QWidget

from lumisync.config.options import BRIGHTNESS, SYNC
from lumisync.config.sync_settings import SyncSettings
from lumisync.gui.app_settings import app_settings
from lumisync.gui.controllers.sync_controller import SyncController
from lumisync.gui.views.modes_view import ModesView
from lumisync.gui.views.settings_page import SettingsPage
from lumisync.sync import audio


class SyncPresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"LUMISYNC_SETTINGS_INI": str(directory / "test.ini")}))
        self.enterContext(patch.dict(vars(SYNC)))
        self.enterContext(patch.dict(vars(BRIGHTNESS)))
        self.enterContext(patch("lumisync.gui.controllers.sync_controller.devices.get_data", return_value={}))
        self.shared_write = self.enterContext(patch("lumisync.gui.controllers.sync_controller.devices.update_settings"))
        self.settings = app_settings()
        SyncSettings().to_qsettings(self.settings)
        self.controller = SyncController()
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            widget.close()
            widget.deleteLater()
        self.app.processEvents()
        self.settings.sync()

    def pages(self, mode):
        host = QWidget()
        host.sync_controller = self.controller
        settings = SettingsPage(self.settings, host)
        view = ModesView(self.controller, mode=mode)
        self.widgets.extend((view, host))
        view.resize(712, 520)
        view.show()
        self.app.processEvents()
        return view, settings

    def test_names_update_rename_delete_and_restart(self):
        c = self.controller
        for name in ("", "  ", "two\nlines", "x" * 49):
            with self.subTest(name=name), self.assertRaises(ValueError):
                c.save_preset("monitor", name)
        with self.assertRaises(ValueError):
            c.save_preset("other", "Desk")
        self.assertEqual(c.save_preset("monitor", "  Film/TV  "), "Film/TV")
        c.save_preset("music", "film/tv")
        c.save_preset("monitor", "Desk")
        with self.assertRaises(ValueError):
            c.save_preset("monitor", " FiLm/tv ")
        with self.assertRaises(ValueError):
            c.rename_preset("monitor", "Desk", "FILM/TV")
        c.set_monitor_brightness(0.32)
        c.save_preset("monitor", "Desk", replace=True)
        self.assertEqual(c.rename_preset("monitor", "Desk", " desk "), "desk")
        c.set_monitor_brightness(0.9)
        c.delete_preset("monitor", "Film/TV")
        self.assertEqual(c.get_monitor_brightness(), 0.9)
        self.assertFalse(c.is_syncing())
        self.shared_write.assert_not_called()
        self.settings.sync()
        restarted = SyncController()
        self.assertEqual(restarted.preset_names("music"), ["film/tv"])
        self.assertEqual(restarted.preset_names("monitor"), ["desk"])
        self.assertFalse(any("Film" in key for key in self.settings.allKeys()))
        with self.assertRaises(ValueError):
            restarted.apply_preset("monitor", "Film/TV")
        restarted.apply_preset("monitor", "desk")
        self.assertEqual(SyncController().get_monitor_brightness(), 0.32)
        self.shared_write.assert_called_once_with({"sync": restarted.sync_settings.to_dict()})

    def test_corrupt_entries_are_isolated_and_unknown_fields_ignored(self):
        self.settings.setValue("sync/presets/music", "{bad json")
        self.assertEqual(self.controller.preset_names("music"), [])
        injected = {
            "monitor_display": 9, "monitor_fps": 14, "music_gain": 1.17,
            "monitor_brightness": 100, "monitor_boost": -1, "smoothing": 0.3,
            "saturation": [], "gamma_correct": "false", "device_brightness": {"id": 0.1},
        }
        self.settings.setValue("sync/presets/monitor", json.dumps({
            " ": injected, "Missing": {}, "Wrong": [], "Valid": injected, "valid": injected,
        }))
        self.assertEqual(self.controller.preset_names("monitor"), ["Valid"])
        self.controller.apply_preset("monitor", "Valid")
        self.assertEqual(
            self.controller.sync_settings,
            SyncSettings(monitor_brightness=1, monitor_boost=1, smoothing=0.3, gamma_correct=False),
        )

    def test_switch_during_playback_only_changes_one_modes_fields(self):
        c = self.controller
        music = dict(
            music_gain=1.33, music_auto_gain=False, music_smoothing=0.33, music_brightness=0.61,
            music_reaction="pulse", music_palette="custom", music_solid_color=(1, 2, 3),
            music_custom_colors=((12, 34, 56), (56, 78, 90), (21, 43, 65)),
        )
        monitor = dict(
            monitor_brightness=0.29, monitor_boost=1.16, smoothing=0.67,
            saturation=1.19, gamma_correct=False,
        )
        c.sync_settings.apply_tuning({**monitor, **music})
        for mode, fields in (("monitor", monitor), ("music", music)):
            c.save_preset(mode, "Evening")
            entries = json.loads(self.settings.value(f"sync/presets/{mode}"))
            self.assertEqual(set(entries["Evening"]), set(fields))
        c = SyncController()
        live = c.sync_settings
        common = dict(
            monitor_display=3, monitor_display_name="Desk", monitor_fps=11, music_fps=31,
            device_brightness={"lamp": 0.7}, delta_threshold=7,
        )
        c.sync_settings.update_from(SyncSettings(**common))
        live.monitor_display_name = "Desk"
        c.current_sync_mode = "music"
        c.sync_thread = thread = Mock()
        c.sync_worker = worker = Mock()
        c.active_devices = targets = [Mock()]
        c.selected_devices = selected = [Mock()]
        c.apply_preset("music", "Evening")
        self.assertEqual(live, SyncSettings(**common, **music))
        c.apply_preset("monitor", "Evening")
        self.assertEqual(live, SyncSettings(**common, **music, **monitor))
        self.assertIs(c.sync_settings, live)
        self.assertIs(c.sync_thread, thread)
        self.assertIs(c.sync_worker, worker)
        self.assertIs(c.active_devices, targets)
        self.assertIs(c.selected_devices, selected)
        self.assertEqual(c.current_sync_mode, "music")
        self.assertFalse(c.stop_event.is_set())
        self.assertEqual(SyncSettings.from_qsettings(self.settings).to_dict(), live.to_dict())

    def test_monitor_picker_save_edit_restore_update_rename_and_delete(self):
        view, settings = self.pages("monitor")
        card = view.monitor_presets
        self.assertFalse(card.combo.isEnabled())
        self.assertFalse(card.manage_button.isEnabled())
        view.monitor_brightness_slider.setValue(29)
        view.monitor_boost_slider.setValue(116)
        settings.smoothing_slider.setValue(66)
        settings.saturation_slider.setValue(142)
        settings.gamma_check.setChecked(False)
        with patch.object(QInputDialog, "getText", return_value=("Evening", True)):
            card.save_button.click()
        self.assertEqual(card.combo.currentText(), "Evening")
        self.assertFalse(card.update_action.isEnabled())
        settings.smoothing_slider.setValue(84)
        self.assertTrue(card.update_action.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            card.update_action.trigger()
        self.assertTrue(card.update_action.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            card.update_action.trigger()
        self.assertFalse(card.update_action.isEnabled())
        with patch.object(QInputDialog, "getText", return_value=("TV", True)):
            card.rename_action.trigger()
        view.monitor_brightness_slider.setValue(80)
        view.monitor_boost_slider.setValue(104)
        settings.smoothing_slider.setValue(13)
        settings.saturation_slider.setValue(100)
        settings.gamma_check.setChecked(True)
        self.assertIn("Edited", card.description_label.text())
        edits = QSignalSpy(self.controller.tuning_changed)
        card.combo.activated.emit(card.combo.currentIndex())
        self.assertEqual(edits.count(), 0)
        self.assertEqual(card.combo.currentText(), "TV")
        self.assertFalse(card.update_action.isEnabled())
        self.assertEqual(view.monitor_brightness_slider.value(), 29)
        self.assertEqual(view.monitor_brightness_label.text(), "29%")
        self.assertEqual(view.monitor_boost_slider.value(), 116)
        self.assertEqual(view.monitor_boost_label.text(), "116%")
        self.assertEqual(settings.smoothing_slider.value(), 84)
        self.assertEqual(settings.smoothing_label.text(), "0.84")
        self.assertEqual(settings.saturation_slider.value(), 142)
        self.assertEqual(settings.saturation_label.text(), "1.42×")
        self.assertFalse(settings.gamma_check.isChecked())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            card.delete_action.trigger()
        self.assertTrue(card.combo.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            card.delete_action.trigger()
        self.assertFalse(card.combo.isEnabled())
        self.assertEqual(self.controller.get_monitor_brightness(), 0.29)

    def test_long_names_expand_only_the_popup_and_escape_tooltips(self):
        view, _ = self.pages("music")
        combo = view.music_presets.combo
        original_width = combo.width()
        prefix = "Summer evening by the fireplace "
        for suffix in ("<Warm>", "<Cool>"):
            self.controller.save_preset("music", prefix + suffix)
        self.app.processEvents()
        self.assertEqual(combo.width(), original_width)
        self.assertGreater(combo.view().minimumWidth(), combo.fontMetrics().horizontalAdvance(prefix))
        self.assertIn("&lt;Cool&gt;", combo.toolTip())
        self.assertIn("&lt;Warm&gt;", combo.itemData(1, Qt.ItemDataRole.ToolTipRole))

    def test_keyboard_switch_updates_music_controls_and_settings_without_feedback(self):
        view, settings = self.pages("music")
        c = self.controller
        c.save_preset("music", "A")
        view.music_reaction_buttons[audio.REACTION_AUTO].click()
        view.music_palette_combo.setCurrentIndex(view.music_palette_combo.findData(audio.PALETTE_CUSTOM))
        c.set_music_palette_color(1, (123, 45, 67))
        view.music_auto_gain_check.setChecked(False)
        view.music_brightness_slider.setValue(57)
        settings.gain_slider.setValue(177)
        settings.music_smoothing_slider.setValue(73)
        c.save_preset("music", "B")
        c.apply_preset("music", "A")
        edits = QSignalSpy(c.tuning_changed)
        applied = QSignalSpy(c.preset_applied)
        QTest.keyClick(view.music_presets.combo, Qt.Key.Key_End)
        self.assertEqual(applied.count(), 1)
        self.assertEqual(edits.count(), 0)
        self.assertTrue(view.music_reaction_buttons[audio.REACTION_AUTO].isChecked())
        self.assertEqual(view.music_reaction_combo.currentData(), audio.REACTION_AUTO)
        self.assertEqual(view.music_reaction_description.text(), audio.REACTION_DESCRIPTIONS["auto"])
        self.assertFalse(view.music_auto_status.isHidden())
        self.assertEqual(view.music_palette_combo.currentData(), audio.PALETTE_CUSTOM)
        self.assertEqual(view.music_palette_description.text(), audio.PALETTE_DESCRIPTIONS["custom"])
        self.assertFalse(view.music_swatches.isHidden())
        self.assertEqual(view.music_color_buttons[1].color().getRgb()[:3], (123, 45, 67))
        self.assertFalse(view.music_auto_gain_check.isChecked())
        self.assertEqual(view.music_brightness_slider.value(), 57)
        self.assertEqual(view.music_brightness_label.text(), "57%")
        self.assertEqual(settings.gain_slider.value(), 177)
        self.assertEqual(settings.gain_label.text(), "1.77×")
        self.assertEqual(settings.music_smoothing_slider.value(), 73)
        self.assertEqual(settings.music_smoothing_label.text(), "0.73")
