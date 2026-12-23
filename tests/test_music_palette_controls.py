"""Editable music palettes and the physical pixel size of monitor choices."""

import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QRect, QSettings
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QComboBox

from lumisync.config.options import BRIGHTNESS, SYNC
from lumisync.config.sync_settings import SyncSettings
from lumisync.gui.controllers import sync_controller
from lumisync.gui.views import modes_view
from lumisync.sync import audio, session
from tests.test_device_sync_brightness import DEVICES, InlineSender, MusicCapture, RecordingAdapter


SOLID = (64, 12, 254)
COLORS = ((0, 200, 70), (136, 42, 248), (255, 63, 9))


class MusicPaletteTests(unittest.TestCase):
    def test_single_colour_keeps_hue_and_responds_to_level(self):
        for bands in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            self.assertEqual(
                audio.bands_to_color(*bands, palette=audio.PALETTE_SOLID, palette_colors=[SOLID]),
                SOLID,
            )
        self.assertEqual(
            audio.bands_to_color(0, 0.25, 0, gain=1, palette=audio.PALETTE_SOLID, palette_colors=[SOLID]),
            (32, 6, 127),
        )

    def test_custom_stops_interpolate_and_split_across_zones(self):
        self.assertEqual(
            audio.bands_to_color(1, 1, 0, palette=audio.PALETTE_CUSTOM, palette_colors=COLORS),
            (68, 121, 159),
        )
        renderer = audio.MusicPatternRenderer(6)
        for palette, colors, expected in (
            (audio.PALETTE_CUSTOM, COLORS, [c for c in COLORS for _ in range(2)]),
            (audio.PALETTE_SOLID, (SOLID,), [SOLID] * 6),
        ):
            params = dict(reaction="band_split", palette=palette, palette_colors=colors)
            self.assertEqual(renderer.render((1, 1, 1), **params), expected)
            self.assertEqual(renderer.render((0, 0, 0), **params), [(0, 0, 0)] * 6)

    def test_live_palette_switch_applies_to_whole_group_next_frame(self):
        settings = SyncSettings(
            music_smoothing=1.0, music_brightness=1.0, music_auto_gain=False,
            music_reaction="band_split", music_palette=audio.PALETTE_SOLID,
            music_solid_color=SOLID, music_custom_colors=COLORS,
        )
        stop = threading.Event()

        def edit(count):
            if count == 1:
                settings.music_palette = audio.PALETTE_CUSTOM
            elif count == 2:
                settings.music_custom_colors = (COLORS[0], SOLID, COLORS[2])

        first, second = RecordingAdapter(edit), RecordingAdapter()
        with (
            patch.object(session.pool, "acquire", side_effect=[first, second]),
            patch.object(session, "_audio_capture", return_value=MusicCapture(stop, reads=3)),
            patch.object(session, "_audio_output_id", return_value=None),
            patch.object(session.system_volume, "MasterVolumeProbe"),
            patch.object(session.audio, "spectral_bands", return_value=(1, 1, 1)),
            patch.object(session.SyncSession, "_wait", return_value=None),
        ):
            session.SyncSession(
                "music", DEVICES, settings, stop_event=stop, sender_factory=InlineSender,
            ).run()
        self.assertEqual(first.frames, [[SOLID] * 3, list(COLORS), [COLORS[0], SOLID, COLORS[2]]])
        self.assertEqual(second.frames, first.frames)

    def test_json_and_qsettings_restore_both_palettes(self):
        settings = SyncSettings(
            music_palette=audio.PALETTE_CUSTOM, music_solid_color=SOLID, music_custom_colors=COLORS,
        )
        self.assertEqual(SyncSettings.from_mapping(json.loads(json.dumps(settings.to_dict()))), settings)
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "music.ini")
            store = QSettings(path, QSettings.Format.IniFormat)
            settings.to_qsettings(store)
            store.sync()
            loaded = SyncSettings.from_qsettings(QSettings(path, QSettings.Format.IniFormat))
            self.assertEqual(loaded.music_palette, audio.PALETTE_CUSTOM)
            self.assertEqual(loaded.music_solid_color, SOLID)
            self.assertEqual(loaded.music_custom_colors, COLORS)

    def test_invalid_colours_keep_valid_fallbacks(self):
        previous = SyncSettings(music_solid_color=SOLID, music_custom_colors=COLORS)
        for bad in (None, "oops", [0, 1], [-1, 2, 3], [1, 2, 256], [True, 0, 1], [2.5, 3, 5]):
            with self.subTest(bad=bad):
                loaded = SyncSettings.from_mapping({
                    "music_solid_color": bad,
                    "music_custom_colors": [SOLID, bad, SOLID],
                }, fallback=previous)
                self.assertEqual(loaded, previous)
        self.assertEqual(SyncSettings.from_mapping({"music_custom_colors": "[[1,2,3]]"}), SyncSettings())


class MusicPaletteWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_show_pick_cancel_and_restore_independent_swatches(self):
        with (
            TemporaryDirectory() as directory,
            patch.dict(vars(SYNC)),
            patch.dict(vars(BRIGHTNESS)),
            patch.object(sync_controller.devices, "get_data", return_value={"sync": {}}),
            patch.object(modes_view, "remember_recent_color") as remember,
            patch.object(modes_view.QColorDialog, "getColor", side_effect=[QColor(*SOLID), QColor(), QColor("#112233")]),
        ):
            store = QSettings(str(Path(directory) / "music.ini"), QSettings.Format.IniFormat)
            with patch.object(sync_controller, "app_settings", return_value=store):
                controller = sync_controller.SyncController()
            view = modes_view.ModesView(controller, mode="music")
            self.addCleanup(view.close)
            combo = view.music_palette_combo
            buttons = view.music_color_buttons
            self.assertTrue(view.music_swatches.isHidden())
            combo.setCurrentIndex(combo.findData(audio.PALETTE_SOLID))
            self.assertFalse(view.music_swatches.isHidden())
            self.assertEqual([b.isHidden() for b in buttons], [False, True, True])
            buttons[0].click()
            self.assertEqual(controller.sync_settings.music_solid_color, SOLID)
            combo.setCurrentIndex(combo.findData(audio.PALETTE_CUSTOM))
            self.assertEqual([b.isHidden() for b in buttons], [False] * 3)
            self.assertIn("Mids", buttons[1].accessibleName())
            buttons[1].click()
            self.assertEqual(controller.sync_settings.music_custom_colors, audio.DEFAULT_CUSTOM_COLORS)
            buttons[1].click()
            self.assertEqual(remember.call_count, 2)
            self.assertEqual(SyncSettings.from_qsettings(store).music_custom_colors[1], (17, 34, 51))
            combo.setCurrentIndex(combo.findData(audio.PALETTE_SOLID))
            self.assertEqual(buttons[0].color(), QColor(*SOLID))
            combo.setCurrentIndex(combo.findData(audio.PALETTE_ALBUM_ART))
            self.assertTrue(view.music_swatches.isHidden())

    def test_mixed_dpi_labels_preserve_order_primary_and_indices(self):
        primary = SimpleNamespace(geometry=lambda: QRect(0, 0, 2560, 1440), devicePixelRatio=lambda: 1.5)
        second = SimpleNamespace(geometry=lambda: QRect(-1366, 0, 1093, 614), devicePixelRatio=lambda: 1.25)
        combo = QComboBox()
        self.addCleanup(combo.close)
        with (
            patch.object(modes_view, "QGuiApplication") as app,
            patch.object(sync_controller, "sys", SimpleNamespace(platform="win32")),
            patch.object(sync_controller, "_windows_monitor_info", return_value=None),
        ):
            app.screens.return_value = [primary, second]
            app.primaryScreen.return_value = primary
            modes_view.ModesView._populate_displays(SimpleNamespace(display_combo=combo))
        self.assertEqual(combo.itemText(0), "Display 1 · 3840×2160 (primary)")
        self.assertEqual(combo.itemText(1), "Display 2 · 1366×768")
        self.assertEqual([combo.itemData(i) for i in range(2)], [0, 1])

    def test_native_rect_prevents_rounding_twice_and_other_platforms_stay_logical(self):
        screen = SimpleNamespace(geometry=lambda: QRect(0, 0, 1707, 960), devicePixelRatio=lambda: 1.5)
        with (
            patch.object(sync_controller, "sys", SimpleNamespace(platform="win32")),
            patch.object(sync_controller, "_windows_monitor_info", return_value=("DISPLAY2", (2560, 1440))),
        ):
            self.assertEqual(sync_controller.display_pixel_size(screen), (2560, 1440))
            self.assertEqual(sync_controller.windows_display_device(screen), "DISPLAY2")
        with patch.object(sync_controller, "sys", SimpleNamespace(platform="linux")):
            self.assertEqual(sync_controller.display_pixel_size(screen), (1707, 960))
