import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from lumisync import connection, led_mapping
from lumisync.drivers import pool
from lumisync.gui.controllers.device_controller import DeviceController
from lumisync.gui.controllers.sync_controller import (
    MonitorSyncWorker,
    SyncController,
    fit_led_mapping_to_count,
    get_led_mapping_from_settings,
    load_sync_settings,
    sample_region_color,
)
from lumisync.config.options import SYNC
from lumisync.gui.views.modes_view import ModesView
from lumisync.sync import monitor
from lumisync.gui.widgets.led_mapping_widget import (
    LedMappingWidget,
    fit_led_colors_to_device,
    zone_test_color,
)


class SegmentCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_model_without_metadata_uses_default_segment_count(self):
        self.assertEqual(connection.get_segment_count({"model": "H6167"}), 10)

    def test_user_override_handles_four_zone_devices(self):
        self.assertEqual(
            connection.get_segment_count(
                {"model": "H6167", "segment_count_override": 4},
            ),
            4,
        )

    def test_led_mapping_test_payload_is_sized_per_device(self):
        colors = [(index, index, index) for index in range(10)]

        fitted = fit_led_colors_to_device({"segment_count_override": 4}, colors)

        self.assertEqual(len(fitted), 4)
        self.assertEqual(fitted, [(0, 0, 0), (2, 2, 2), (5, 5, 5), (7, 7, 7)])

    def test_led_mapping_spreads_normalized_regions_across_segment_count(self):
        mapping = [
            {"x": index / 10, "y": 0.0, "w": 0.1, "h": 0.2}
            for index in range(10)
        ]

        self.assertEqual(
            fit_led_mapping_to_count(mapping, 4),
            [mapping[0], mapping[2], mapping[5], mapping[7]],
        )

    def test_screen_mapping_generates_exact_zone_counts(self):
        for count in (4, 10, 12, 20):
            with self.subTest(count=count):
                mapping = led_mapping.generate_screen_mapping(count, 16 / 9)
                self.assertEqual(len(mapping), count)
                for rect in mapping:
                    touches_edge = (
                        rect["x"] <= 0.001
                        or rect["y"] <= 0.001
                        or rect["x"] + rect["w"] >= 0.999
                        or rect["y"] + rect["h"] >= 0.999
                    )
                    self.assertTrue(touches_edge)

    def test_four_zone_mapping_prioritizes_edges_without_middle_zone(self):
        mapping = led_mapping.generate_screen_mapping(4, 16 / 9, 0.25)

        self.assertEqual(
            mapping,
            [
                {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.25},
                {"x": 0.0, "y": 0.25, "w": 0.25, "h": 0.5},
                {"x": 0.0, "y": 0.75, "w": 1.0, "h": 0.25},
                {"x": 0.75, "y": 0.25, "w": 0.25, "h": 0.5},
            ],
        )

    def test_ten_zone_mapping_goes_around_screen_clockwise(self):
        mapping = led_mapping.generate_screen_mapping(10, 16 / 9, 0.25)

        positions = [
            (round(rect["x"], 3), round(rect["y"], 3))
            for rect in mapping
        ]
        self.assertEqual(
            positions,
            [
                (0.667, 0.0),
                (0.333, 0.0),
                (0.0, 0.0),
                (0.0, 0.25),
                (0.0, 0.5),
                (0.0, 0.75),
                (0.333, 0.75),
                (0.667, 0.75),
                (0.75, 0.5),
                (0.75, 0.25),
            ],
        )

    def test_capture_depth_expands_edge_zones_inward(self):
        shallow = led_mapping.generate_screen_mapping(4, 16 / 9, 0.10)
        deep = led_mapping.generate_screen_mapping(4, 16 / 9, 0.45)

        self.assertLess(shallow[0]["h"], deep[0]["h"])
        self.assertLess(shallow[1]["w"], deep[1]["w"])

    def test_led_mapping_widget_preview_uses_configured_zone_count(self):
        class FakeSettings:
            def value(self, _key, default=None):
                return default

            def setValue(self, _key, _value):
                pass

        widget = LedMappingWidget(FakeSettings())

        widget.set_segment_count(4)
        self.assertEqual(len(widget.get_mapping()), 4)

        widget.set_segment_count(12)
        self.assertEqual(len(widget.get_mapping()), 12)

    def test_reverse_order_persists_and_changes_mapping_order(self):
        saved = {}

        class FakeSettings:
            def value(self, _key, default=None):
                return default

            def setValue(self, key, value):
                saved[key] = value

        widget = LedMappingWidget(FakeSettings())
        original = widget.get_mapping()

        widget._reverse_order()

        self.assertEqual(widget.get_mapping(), list(reversed(original)))
        self.assertIn(led_mapping.NORMALIZED_MAPPING_KEY, saved)

    def test_shift_start_rotates_the_mapping_by_one_zone(self):
        mapping = [{"x": index / 10, "y": 0.0, "w": 0.1, "h": 0.1} for index in range(4)]

        forward = led_mapping.shift_mapping_start(mapping, 1)
        back = led_mapping.shift_mapping_start(mapping, -1)

        self.assertEqual(forward, mapping[1:] + mapping[:1])
        self.assertEqual(back, mapping[-1:] + mapping[:-1])
        self.assertEqual(led_mapping.shift_mapping_start(forward, -1), mapping)
        self.assertEqual(led_mapping.shift_mapping_start(mapping, len(mapping)), mapping)
        self.assertEqual(led_mapping.shift_mapping_start([], 1), [])

    def test_shift_start_buttons_persist_the_rotated_mapping(self):
        saved = {}

        class FakeSettings:
            def value(self, key, default=None):
                return saved.get(key, default)

            def setValue(self, key, value):
                saved[key] = value

        widget = LedMappingWidget(FakeSettings())
        widget.set_segment_count(6)
        original = widget.get_mapping()

        widget.shift_start_back_button.click()
        self.assertEqual(widget.get_mapping(), original[1:] + original[:1])
        self.assertEqual(
            led_mapping.parse_normalized_mapping(saved[led_mapping.NORMALIZED_MAPPING_KEY]),
            original[1:] + original[:1],
        )

        widget.shift_start_forward_button.click()
        widget.shift_start_forward_button.click()
        self.assertEqual(widget.get_mapping(), original[-1:] + original[:-1])

        # Reverse + shift reaches every start corner and direction.
        widget._reverse_order()
        self.assertEqual(widget.get_mapping(), list(reversed(original[-1:] + original[:-1])))

    def test_saved_mapping_survives_the_first_real_context_after_startup(self):
        custom = list(reversed(led_mapping.generate_screen_mapping(12, 3440 / 1440)))
        saved = {led_mapping.NORMALIZED_MAPPING_KEY: json.dumps(custom)}

        class FakeSettings:
            def value(self, key, default=None):
                return saved.get(key, default)

            def setValue(self, key, value):
                saved[key] = value

        widget = LedMappingWidget(FakeSettings())
        # The widget starts at 10 zones and 16:9; the real device and
        # monitor arrive afterwards and used to replace the saved mapping.
        widget.set_mapping_context(12, 3440 / 1440)

        self.assertEqual(widget.get_mapping(), custom)
        self.assertEqual(
            led_mapping.parse_normalized_mapping(saved[led_mapping.NORMALIZED_MAPPING_KEY]),
            custom,
        )

    def test_context_with_another_zone_count_does_not_overwrite_saved_mapping(self):
        custom = list(reversed(led_mapping.generate_screen_mapping(12)))
        saved = {led_mapping.NORMALIZED_MAPPING_KEY: json.dumps(custom)}

        class FakeSettings:
            def value(self, key, default=None):
                return saved.get(key, default)

            def setValue(self, key, value):
                saved[key] = value

        widget = LedMappingWidget(FakeSettings())
        widget.set_mapping_context(8, 16 / 9)

        # Shown the way live sync resolves it, but the saved 12-zone
        # mapping is left alone until the user edits it.
        self.assertEqual(
            widget.get_mapping(),
            led_mapping.fit_normalized_mapping_to_count(custom, 8),
        )
        self.assertEqual(
            led_mapping.parse_normalized_mapping(saved[led_mapping.NORMALIZED_MAPPING_KEY]),
            custom,
        )

    def test_test_colors_follow_the_led_when_zones_move(self):
        class FakeSettings:
            def value(self, _key, default=None):
                return default

            def setValue(self, _key, _value):
                pass

        widget = LedMappingWidget(FakeSettings())
        widget.set_segment_count(4)
        sent_colors = []

        def capture_send(colors, skip_razer_enable=False):
            sent_colors.append(list(colors))

        widget._send_colors_to_strip = capture_send
        widget._test_mode_active = True

        widget._update_test_display()
        before_mapping = widget.get_mapping()
        before_strip = sent_colors[-1]
        before_preview = dict(widget.screen_preview._zone_colors)
        widget._on_zone_swap(0, 2)
        after_strip = sent_colors[-1]
        after_preview = dict(widget.screen_preview._zone_colors)

        # The swap changes which region each LED reads...
        self.assertEqual(widget.get_mapping()[0], before_mapping[2])
        self.assertEqual(widget.get_mapping()[2], before_mapping[0])
        # ...but each LED keeps its colour on the strip and in the preview,
        # so the coloured tile visibly moves to its new region.
        self.assertEqual(after_strip, before_strip)
        self.assertEqual(after_preview, before_preview)
        self.assertNotEqual(before_strip[0], before_strip[2])

    def test_mapping_test_preview_uses_live_brightness_and_boost(self):
        class FakeSettings:
            def value(self, _key, default=None):
                return default

            def setValue(self, _key, _value):
                pass

        class FakeController(QObject):
            brightness_changed = Signal(str, float)
            monitor_boost_changed = Signal(float)

            def __init__(self, brightness, boost):
                super().__init__()
                self.brightness = brightness
                self.boost = boost

            def get_monitor_brightness(self):
                return self.brightness

            def get_monitor_boost(self):
                return self.boost

        controller = FakeController(0.5, 1.0)
        widget = LedMappingWidget(FakeSettings(), sync_controller=controller)

        self.assertEqual(
            widget._apply_preview_settings([(200, 100, 50)]),
            [(100, 50, 25)],
        )

        controller.brightness = 1.0
        controller.boost = 1.5
        self.assertEqual(
            widget._apply_preview_settings([(100, 50, 25)]),
            [(125, 63, 31)],
        )

        # Boost runs before brightness, so the brightness cap still holds.
        controller.brightness = 0.75
        self.assertEqual(
            widget._apply_preview_settings([(255, 255, 255)]),
            [(191, 191, 191)],
        )

    def test_sync_warning_covers_cloud_preferred_local_devices(self):
        messages = []

        class FakeDevices:
            def is_cloud_preferred(self, _device):
                return True

            def is_device_busy(self, *_args, **_kwargs):
                return False

        view = SimpleNamespace(
            device_controller=FakeDevices(),
            controller=SimpleNamespace(
                status_updated=SimpleNamespace(emit=messages.append)
            ),
        )

        self.assertFalse(
            ModesView._can_start_sync(
                view, [{"name": "Battletron", "transport": "tuya"}]
            )
        )
        self.assertIn("Battletron", messages[0])
        self.assertIn("cloud", messages[0].lower())
        self.assertIn("local Wi-Fi", messages[0])

    def test_start_monitor_sync_stops_mapping_test_before_live_stream(self):
        events = []

        class FakeController:
            def is_syncing(self):
                return False

            def get_current_sync_mode(self):
                return None

        view = SimpleNamespace(
            controller=FakeController(),
            _stop_mapping_test_for_sync=lambda: events.append("stop mapping test"),
            _start_monitor_sync=lambda: events.append("start monitor sync"),
        )

        ModesView._handle_monitor_action(view)

        self.assertEqual(events, ["stop mapping test", "start monitor sync"])

    def test_mapping_test_release_discards_automatic_resume(self):
        events = []
        view = SimpleNamespace(
            _mapping_expanded=True,
            _sync_was_running=True,
            _sync_mode_before="monitor",
            _paused_devices=[{"model": "H6672"}],
        )

        def collapse_mapping():
            events.append("collapse")
            view._mapping_expanded = False

        view._toggle_led_mapping = collapse_mapping

        ModesView._stop_mapping_test_for_sync(view)

        self.assertEqual(events, ["collapse"])
        self.assertFalse(view._sync_was_running)
        self.assertIsNone(view._sync_mode_before)
        self.assertEqual(view._paused_devices, [])

    def test_stopping_mapping_test_sends_black_without_reenabling_then_turns_mode_off(self):
        class FakeSettings:
            def value(self, _key, default=None):
                return default

            def setValue(self, _key, _value):
                pass

        events = []

        class FakeTimer:
            def stop(self):
                events.append("stop timer")

        widget = LedMappingWidget(FakeSettings())
        widget._test_mode_active = True
        widget._razer_mode_enabled = True
        widget._test_timer = FakeTimer()
        widget._send_colors_to_strip = lambda colors, skip_razer_enable=False: events.append(
            ("black", list(colors), skip_razer_enable)
        )
        widget._disable_razer_mode = lambda: events.append("razer off")

        widget._stop_test_mode()

        self.assertEqual(events[0], "stop timer")
        self.assertEqual(events[1][0], "black")
        self.assertTrue(events[1][2])
        self.assertEqual(events[2], "razer off")

    def test_capture_depth_control_persists_and_regenerates_mapping(self):
        saved = {}

        class FakeSettings:
            def value(self, _key, default=None):
                return default

            def setValue(self, key, value):
                saved[key] = value

        widget = LedMappingWidget(FakeSettings())

        widget._on_capture_depth_changed(45)

        self.assertEqual(saved[led_mapping.CAPTURE_DEPTH_KEY], 0.45)
        self.assertEqual(widget.get_mapping()[0]["h"], 0.45)

    def test_capture_depth_change_keeps_the_custom_zone_order(self):
        saved = {}

        class FakeSettings:
            def value(self, key, default=None):
                return saved.get(key, default)

            def setValue(self, key, value):
                saved[key] = value

        widget = LedMappingWidget(FakeSettings())
        widget.set_mapping_context(12, 16 / 9)
        widget._reverse_order()
        widget._shift_start(1)
        widget._on_zone_swap(0, 5)
        custom = widget.get_mapping()
        old_default = led_mapping.generate_screen_mapping(12, 16 / 9, widget._capture_depth)
        order = [old_default.index(rect) for rect in custom]

        widget._on_capture_depth_changed(45)

        new_default = led_mapping.generate_screen_mapping(12, 16 / 9, 0.45)
        self.assertEqual(widget.get_mapping(), [new_default[index] for index in order])
        self.assertEqual(
            led_mapping.parse_normalized_mapping(saved[led_mapping.NORMALIZED_MAPPING_KEY]),
            widget.get_mapping(),
        )

    def test_capture_depth_change_rebuilds_a_layout_that_is_not_a_reordering(self):
        fitted = led_mapping.fit_normalized_mapping_to_count(
            led_mapping.generate_screen_mapping(4), 12
        )

        result = led_mapping.change_capture_depth(fitted, 12, 16 / 9, 0.2, 0.45)

        self.assertEqual(result, led_mapping.generate_screen_mapping(12, 16 / 9, 0.45))

    def test_test_colors_stay_far_apart_up_to_thirteen_leds(self):
        colors = [zone_test_color(index) for index in range(13)]

        def distance(first, second):
            return sum((a - b) ** 2 for a, b in zip(first, second)) ** 0.5

        # LEDs 11-13 used to repeat near-copies of LEDs 1-3 (LED 11 was
        # red-orange next to LED 1's red), which made long strips hard to read.
        for index in range(10, 13):
            for other in range(13):
                if other != index:
                    self.assertGreaterEqual(distance(colors[index], colors[other]), 120)

    def test_saved_monitor_mapping_can_use_custom_zone_count(self):
        mapping = [
            {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
            {"x": 0.5, "y": 0.0, "w": 0.5, "h": 0.5},
            {"x": 0.0, "y": 0.5, "w": 0.5, "h": 0.5},
            {"x": 0.5, "y": 0.5, "w": 0.5, "h": 0.5},
        ]

        class FakeSettings:
            def __init__(self, *_args, **_kwargs):
                pass

            def value(self, key, default=None):
                if key == led_mapping.NORMALIZED_MAPPING_KEY:
                    return json.dumps(mapping)
                return default

        with patch("lumisync.gui.controllers.sync_controller.app_settings", FakeSettings):
            self.assertEqual(get_led_mapping_from_settings(4), mapping)

    def test_legacy_mapping_loads_as_full_screen_rectangles(self):
        class FakeSettings:
            def value(self, key, default=None):
                if key == led_mapping.LEGACY_MAPPING_KEY:
                    return json.dumps([[0, 0], [0, 1], [1, 0], [2, 3]])
                return default

        loaded = led_mapping.load_mapping_from_settings(FakeSettings(), 4)

        self.assertEqual(len(loaded), 4)
        self.assertEqual(set(loaded[0]), {"x", "y", "w", "h"})

    def test_monitor_sampling_uses_normalized_rectangles(self):
        class FakeScreen:
            def getpixel(self, point):
                return point[0], point[1], 0

        color = sample_region_color(
            FakeScreen(),
            100,
            50,
            {"x": 0.2, "y": 0.4, "w": 0.2, "h": 0.2},
        )

        self.assertEqual(color, (30, 25, 0))

    def test_gui_monitor_worker_resends_static_frame_as_keepalive(self):
        class FakeStopEvent:
            stopped = False

            def is_set(self):
                return self.stopped

            def wait(self, _timeout):
                pass

        class FakeAdapter:
            capabilities = SimpleNamespace(segment_count=1)

            def __init__(self, stop_event):
                self.stop_event = stop_event
                self.frames = []

            def begin_stream(self):
                pass

            def set_segments(self, colors):
                self.frames.append(colors)
                if len(self.frames) == 2:
                    self.stop_event.stopped = True

        class FakeController:
            def get_monitor_display(self):
                return 0

            def get_monitor_brightness(self):
                return 1.0

        class FakeScreenGrab:
            def capture_array(self):
                return np.full((2, 2, 3), (120, 30, 10), dtype=np.uint8)

        stop_event = FakeStopEvent()
        adapter = FakeAdapter(stop_event)
        worker = MonitorSyncWorker(
            object(), [{"mac": "device"}], stop_event, FakeController()
        )
        tick = {"value": 0.0}

        def monotonic():
            tick["value"] += 0.6
            return tick["value"]

        mapping = [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}]
        with (
            patch(
                "lumisync.sync.session.pool.acquire",
                return_value=adapter,
            ),
            patch(
                "lumisync.sync.session.monitor.ScreenGrab",
                return_value=FakeScreenGrab(),
            ),
            patch(
                "lumisync.gui.controllers.sync_controller.get_led_mapping_from_settings",
                return_value=mapping,
            ),
            patch(
                "lumisync.sync.session.time.monotonic",
                side_effect=monotonic,
            ),
        ):
            worker.run()

        self.assertEqual(len(adapter.frames), 2)

    def test_terminal_capture_error_ends_stream_and_finishes_worker(self):
        events = []

        class FakeStopEvent:
            def is_set(self):
                return False

            def wait(self, _timeout):
                pass

        class FakeAdapter:
            capabilities = SimpleNamespace(segment_count=1)

            def begin_stream(self):
                events.append("begin stream")

            def end_stream(self):
                events.append("end stream")

        class FakeController:
            def get_monitor_display(self):
                return 0

            def get_monitor_brightness(self):
                return 1.0

        class BrokenScreenGrab:
            def capture_array(self):
                raise monitor.ScreenCaptureDependencyError("capture backend missing")

        worker = MonitorSyncWorker(
            object(), [{"mac": "device"}], FakeStopEvent(), FakeController()
        )
        worker.finished.connect(lambda: events.append("worker finished"))

        with (
            patch(
                "lumisync.sync.session.pool.acquire",
                return_value=FakeAdapter(),
            ),
            patch(
                "lumisync.sync.session.monitor.ScreenGrab",
                return_value=BrokenScreenGrab(),
            ),
        ):
            worker.run()

        self.assertEqual(
            events,
            ["begin stream", "end stream", "worker finished"],
        )

    def test_sync_controller_closes_idle_server(self):
        class FakeServer:
            closed = False

            def close(self):
                self.closed = True

        controller = SyncController()
        server = FakeServer()
        controller.server = server

        controller.stop_sync()

        self.assertTrue(server.closed)
        self.assertIsNone(controller.server)

    def test_zone_hint_only_targets_lan_devices_without_catalog_entry(self):
        controller = SyncController()

        # The catalog knows H7020's zone count, so it stays quiet.
        self.assertIsNone(
            controller._zone_hint_for([{"model": "H7020", "transport": "lan"}])
        )

        hint = controller._zone_hint_for(
            [
                {"model": "H0000", "transport": "lan"},
                {"model": "IDM", "transport": "ble"},
                {"model": "Account", "transport": "govee_account"},
            ]
        )
        self.assertIn("H0000", hint)
        self.assertNotIn("IDM", hint)
        self.assertNotIn("Account", hint)
        self.assertIn("Adjust Zones", hint)

        # An explicit user override also silences the hint.
        self.assertIsNone(
            controller._zone_hint_for(
                [{"model": "H0000", "segment_count_override": 4}]
            )
        )

    def test_finished_worker_clears_active_sync_state(self):
        class FakeServer:
            closed = False

            def close(self):
                self.closed = True

        controller = SyncController()
        thread = Mock()
        thread.wait.return_value = True
        server = FakeServer()
        controller.sync_thread = thread
        controller.sync_worker = object()
        controller.current_sync_mode = "monitor"
        controller.active_devices = [{"model": "H6672"}]
        controller.server = server
        stopped = []
        controller.sync_stopped.connect(lambda: stopped.append(True))

        with patch.object(controller, "sender", return_value=thread):
            controller._on_sync_thread_finished()

        self.assertIsNone(controller.sync_thread)
        self.assertIsNone(controller.sync_worker)
        self.assertIsNone(controller.current_sync_mode)
        self.assertEqual(controller.active_devices, [])
        self.assertIsNone(controller.server)
        self.assertTrue(server.closed)
        self.assertEqual(stopped, [True])

    def test_stop_sync_cleans_state_when_thread_already_finished(self):
        class FinishedThread:
            def isRunning(self):
                return False

            def wait(self, timeout):
                return True

            def deleteLater(self):
                pass

        controller = SyncController()
        controller.sync_thread = FinishedThread()
        controller.sync_worker = object()
        controller.current_sync_mode = "monitor"
        controller.active_devices = [{"model": "H6672"}]
        stopped = []
        controller.sync_stopped.connect(lambda: stopped.append(True))

        controller.stop_sync()

        self.assertIsNone(controller.sync_thread)
        self.assertIsNone(controller.sync_worker)
        self.assertIsNone(controller.current_sync_mode)
        self.assertEqual(controller.active_devices, [])
        self.assertEqual(stopped, [True])

    def test_load_sync_settings_coerces_and_clamps(self):
        saved = {
            "sync/smoothing": "0.4",          # string round-trip from QSettings
            "sync/saturation": "5.0",         # above range -> clamped to 2.0
            "sync/gamma_correct": "false",
            "sync/monitor_fps": "9999",       # clamped to 144
            "sync/music_gain": "0.1",         # below range -> clamped to 0.5
            "sync/music_smoothing": "0.7",
            "sync/music_palette": "spectrum",
            "sync/music_reaction": "center_burst",
        }

        class FakeSettings:
            def value(self, key, default=None):
                return saved.get(key, default)

        original = dict(SYNC.__dict__)
        try:
            load_sync_settings(FakeSettings())
            self.assertAlmostEqual(SYNC.smoothing, 0.4)
            self.assertEqual(SYNC.saturation, 2.0)
            self.assertFalse(SYNC.gamma_correct)
            self.assertEqual(SYNC.monitor_fps, 144)
            self.assertEqual(SYNC.music_gain, 0.5)
            self.assertAlmostEqual(SYNC.music_smoothing, 0.7)
            self.assertEqual(SYNC.music_palette, "spectrum")
            self.assertEqual(SYNC.music_reaction, "center_burst")
        finally:
            SYNC.__dict__.update(original)

    def test_load_sync_settings_rejects_unknown_palette(self):
        class FakeSettings:
            def value(self, key, default=None):
                if key == "sync/music_palette":
                    return "not-a-palette"
                return default

        original = dict(SYNC.__dict__)
        try:
            SYNC.music_palette = "rgb"
            load_sync_settings(FakeSettings())
            self.assertEqual(SYNC.music_palette, "rgb")
        finally:
            SYNC.__dict__.update(original)

    def test_load_sync_settings_rejects_unknown_music_reaction(self):
        class FakeSettings:
            def value(self, key, default=None):
                if key == "sync/music_reaction":
                    return "not-a-reaction"
                return default

        original = dict(SYNC.__dict__)
        try:
            SYNC.music_reaction = "flow"
            load_sync_settings(FakeSettings())
            self.assertEqual(SYNC.music_reaction, "flow")
        finally:
            SYNC.__dict__.update(original)

    def test_device_controller_saves_zone_count_override(self):
        saved = {
            "devices": [
                {
                    "mac": "aa:bb",
                    "model": "H619C",
                    "ip": "192.168.0.10",
                    "port": 4003,
                }
            ],
            "selectedDevice": 0,
            "time": 1,
        }

        with (
            patch("lumisync.gui.controllers.device_controller.devices.get_data", return_value=saved),
            patch("lumisync.gui.controllers.device_controller.devices.writeJSON") as write_json,
        ):
            controller = DeviceController()
            self.assertTrue(controller.set_zone_count_at(0, 20))

        self.assertEqual(controller.devices[0]["segment_count_override"], 20)
        written = write_json.call_args.args[0]
        self.assertEqual(written["devices"][0]["segment_count_override"], 20)

    def test_ble_device_control_routes_through_adapter(self):
        saved = {"devices": [], "selectedDevice": 0, "time": 1}

        calls = []

        class FakeAdapter:
            def __init__(self, device, *a, **k):
                self.device = device

            def set_color(self, r, g, b):
                calls.append(("color", r, g, b))

            def close(self):
                calls.append(("close",))

        def fake_create(device, server=None):
            return FakeAdapter(device)

        with (
            patch("lumisync.gui.controllers.device_controller.devices.get_data", return_value=saved),
            patch("lumisync.gui.controllers.device_controller.devices.writeJSON"),
            patch("lumisync.drivers.pool.create_adapter", side_effect=fake_create),
        ):
            controller = DeviceController()
            controller.add_ble_device_manually("AA:BB:CC:DD:EE:FF", "iDotMatrix", "16x16")
            self.assertEqual(controller.devices[0]["transport"], "ble")
            controller.set_color_at(0, 10, 20, 30)
            from PySide6.QtCore import QThreadPool
            QThreadPool.globalInstance().waitForDone(2000)
            self.app.processEvents()
            # BLE adapters are pooled and persistent; app shutdown closes them.
            pool.close_all()

        self.assertIn(("color", 10, 20, 30), calls)
        self.assertIn(("close",), calls)

    def test_device_controller_saves_and_resolves_group(self):
        saved = {
            "devices": [
                {"mac": "aa:bb", "model": "H619C", "ip": "192.168.0.10", "port": 4003},
                {"mac": "cc:dd", "model": "H6199", "ip": "192.168.0.20", "port": 4003},
            ],
            "selectedDevice": 0,
            "time": 1,
        }

        store = {}

        def fake_write(settings):
            store.update(settings)

        def fake_load(*_a, **_k):
            return dict(saved, **({"groups": store["groups"]} if "groups" in store else {}))

        with (
            patch("lumisync.gui.controllers.device_controller.devices.get_data", return_value=saved),
            patch("lumisync.gui.controllers.device_controller.devices.load_settings", side_effect=fake_load),
            patch("lumisync.gui.controllers.device_controller.devices.writeJSON", side_effect=fake_write),
        ):
            controller = DeviceController()
            ok = controller.save_group("Desk", [0, 1])
            self.assertTrue(ok)
            names = [g["name"] for g in controller.get_groups()]
            self.assertIn("Desk", names)
            resolved = controller.get_group_devices("Desk")
            self.assertEqual({d["mac"] for d in resolved}, {"aa:bb", "cc:dd"})

    def test_device_controller_clears_zone_count_override(self):
        saved = {
            "devices": [
                {
                    "mac": "aa:bb",
                    "model": "H619C",
                    "ip": "192.168.0.10",
                    "port": 4003,
                    "segment_count_override": 20,
                }
            ],
            "selectedDevice": 0,
            "time": 1,
        }

        with (
            patch("lumisync.gui.controllers.device_controller.devices.get_data", return_value=saved),
            patch("lumisync.gui.controllers.device_controller.devices.writeJSON") as write_json,
        ):
            controller = DeviceController()
            self.assertTrue(controller.set_zone_count_at(0, None))

        self.assertNotIn("segment_count_override", controller.devices[0])
        written = write_json.call_args.args[0]
        self.assertNotIn("segment_count_override", written["devices"][0])


if __name__ == "__main__":
    unittest.main()
