"""Govee LAN sync streams: razer per zone, one colour, and per bulb over ptReal.

Issue #49: the H7020 bulb string ignores the razer stream but takes the
plain colour command, so it syncs as one colour by default, and any Govee
LAN light can be switched between the streams from its details panel.
"""

import base64
import json
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from PySide6.QtWidgets import QApplication

from lumisync import connection, sku_catalog
from lumisync.device import as_device
from lumisync.drivers import govee_lan
from lumisync.drivers.govee_lan import GoveeLanAdapter, govee_stream_mode
from lumisync.drivers.registry import capabilities_for_device, is_govee_lan

H7020 = {"ip": "192.0.2.20", "mac": "h7020", "model": "H7020"}
H619C = {"ip": "192.0.2.10", "mac": "h619c", "model": "H619C"}

RAZER_ON = bytes([0xBB, 0x00, 0x01, 0xB1, 0x01])


class FakeSocket:
    def __init__(self):
        self.sent = []

    def sendto(self, data, address):
        self.sent.append((data, address))

    def close(self):
        pass


def checksum(data: bytes) -> int:
    value = 0
    for byte in data:
        value ^= byte
    return value


def messages(server, ip=None):
    """The JSON messages sent on a fake socket, optionally to one address."""
    return [json.loads(data)["msg"] for data, address in server.sent if ip in (None, address[0])]


def razer_blobs(server, ip=None):
    return [
        base64.b64decode(message["data"]["pt"])
        for message in messages(server, ip)
        if message["cmd"] == "razer"
    ]


class PtRealPacketTests(unittest.TestCase):
    def test_record_layout_mask_and_checksum(self):
        packets = connection.build_ptreal_segment_packets([(10, 20, 30)])

        self.assertEqual(len(packets), 1)
        packet = packets[0]
        self.assertEqual(len(packet), 20)
        body = bytes([0x33, 0x05, 0x15, 0x01, 10, 20, 30, 0, 0, 0, 0, 0,
                      0x01, 0x00, 0x00, 0x00, 0, 0, 0])
        self.assertEqual(packet[:19], body)
        self.assertEqual(packet[19], checksum(body))

    def test_mask_is_little_endian_with_one_bit_per_zone(self):
        red, green = (255, 0, 0), (0, 255, 0)
        colors = [green] * 32
        for zone in (0, 9, 17, 31):
            colors[zone] = red

        packets = connection.build_ptreal_segment_packets(colors)

        masks = {bytes(packet[4:7]): int.from_bytes(packet[12:16], "little") for packet in packets}
        expected_red = (1 << 0) | (1 << 9) | (1 << 17) | (1 << 31)
        self.assertEqual(masks[bytes(red)], expected_red)
        self.assertEqual(masks[bytes(green)], 0xFFFFFFFF ^ expected_red)
        # Byte order: zone 31 is the top bit of the last mask byte.
        red_packet = next(packet for packet in packets if bytes(packet[4:7]) == bytes(red))
        self.assertEqual(red_packet[12:16], bytes([0x01, 0x02, 0x02, 0x80]))

    def test_identical_colours_share_one_record_in_first_zone_order(self):
        blue, white, red = (0, 0, 255), (255, 255, 255), (255, 0, 0)

        packets = connection.build_ptreal_segment_packets([blue, white, blue, red, white])

        self.assertEqual([bytes(packet[4:7]) for packet in packets],
                         [bytes(blue), bytes(white), bytes(red)])
        self.assertEqual([int.from_bytes(packet[12:16], "little") for packet in packets],
                         [0b00101, 0b10010, 0b01000])
        for packet in packets:
            self.assertEqual(packet[19], checksum(packet[:19]))

    def test_zones_past_thirty_two_are_left_out(self):
        colors = [(1, 1, 1)] * 32 + [(9, 9, 9)] * 8

        packets = connection.build_ptreal_segment_packets(colors)

        self.assertEqual(len(packets), 1)
        self.assertEqual(bytes(packets[0][4:7]), bytes([1, 1, 1]))
        self.assertEqual(int.from_bytes(packets[0][12:16], "little"), 0xFFFFFFFF)

    def test_channels_are_clamped_to_bytes(self):
        packet = connection.build_ptreal_segment_packets([(300, -5, 128)])[0]
        self.assertEqual(bytes(packet[4:7]), bytes([255, 0, 128]))

    def test_send_wraps_every_record_in_one_ptreal_message(self):
        server = FakeSocket()

        connection.send_ptreal_segments(server, {"ip": "192.0.2.10"}, [(1, 2, 3), (4, 5, 6)])

        self.assertEqual(len(server.sent), 1)
        data, address = server.sent[0]
        self.assertEqual(address, ("192.0.2.10", connection.get_device_port({"ip": "192.0.2.10"})))
        message = json.loads(data)["msg"]
        self.assertEqual(message["cmd"], "ptReal")
        decoded = [base64.b64decode(item) for item in message["data"]["command"]]
        self.assertEqual(decoded, connection.build_ptreal_segment_packets([(1, 2, 3), (4, 5, 6)]))

    def test_send_skips_an_empty_frame(self):
        server = FakeSocket()
        connection.send_ptreal(server, {"ip": "192.0.2.10"}, [])
        self.assertEqual(server.sent, [])


class StreamModeResolutionTests(unittest.TestCase):
    def test_h7020_defaults_to_one_colour(self):
        self.assertEqual(sku_catalog.capabilities_for("H7020").default_stream_mode, "single")
        self.assertEqual(govee_stream_mode(H7020), "single")
        self.assertEqual(govee_stream_mode({"sku": "h7020"}), "single")

    def test_other_and_unknown_models_use_the_razer_stream(self):
        self.assertEqual(govee_stream_mode(H619C), "standard")
        self.assertEqual(govee_stream_mode({"model": "H0000"}), "standard")
        self.assertEqual(govee_stream_mode({}), "standard")

    def test_the_device_field_wins_and_is_case_insensitive(self):
        self.assertEqual(govee_stream_mode(dict(H7020, segment_mode="standard")), "standard")
        self.assertEqual(govee_stream_mode(dict(H619C, segment_mode="PTREAL")), "ptreal")
        self.assertEqual(govee_stream_mode(dict(H619C, segment_mode="multi_pack")), "multi_pack")
        # An empty field means "not chosen".
        self.assertEqual(govee_stream_mode(dict(H7020, segment_mode="")), "single")

    def test_the_field_survives_the_typed_descriptor(self):
        device = as_device(dict(H619C, segment_mode="ptreal"))
        self.assertEqual(govee_stream_mode(device), "ptreal")
        self.assertEqual(device.to_dict()["segment_mode"], "ptreal")

    def test_importing_a_govee_desktop_cache_keeps_the_bundled_stream(self):
        cache = ('[LocalSku]\nSku=[{"sku":"H7020","segmentNums":15,"supportRazer":true},'
                 '{"sku":"H61A0","segmentNums":15}]\n')
        parsed = sku_catalog.parse_govee_cache(cache)
        self.assertEqual(parsed["H7020"].default_stream_mode, "single")
        self.assertEqual(parsed["H61A0"].default_stream_mode, "standard")

    def test_only_govee_lan_descriptors_qualify(self):
        self.assertTrue(is_govee_lan(H619C))
        self.assertTrue(is_govee_lan(dict(H619C, transport="lan")))
        self.assertTrue(is_govee_lan(as_device(H619C)))
        for device in (
            dict(H619C, transport="govee_cloud"),
            {"transport": "ble", "ble_address": "AA"},
            {"transport": "tuya", "device_id": "t"},
            {"type": "tuya", "device_id": "t"},
            {"transport": "usb", "type": "rgb_fusion2"},
        ):
            with self.subTest(device=device):
                self.assertFalse(is_govee_lan(device))


class StreamModeCapabilityTests(unittest.TestCase):
    def test_standard_capabilities_are_unchanged(self):
        cap = capabilities_for_device(H619C)
        self.assertEqual(cap.segment_count, 10)
        self.assertTrue(cap.supports_segments)
        self.assertTrue(cap.supports_streaming)
        self.assertEqual(cap.max_update_hz, 40.0)

    def test_one_colour_is_one_zone_without_segments(self):
        cap = capabilities_for_device(H7020)
        self.assertEqual(cap.segment_count, 1)
        self.assertFalse(cap.supports_segments)
        self.assertTrue(cap.supports_streaming)
        self.assertTrue(cap.supports_color)
        self.assertEqual(cap.max_update_hz, 10.0)

    def test_one_colour_streams_on_colour_lights_without_razer(self):
        sku = sku_catalog.SkuCapabilities("H0RZR", supports_razer=False, supports_color=True)
        white = sku_catalog.SkuCapabilities("H0WHT", supports_razer=False, supports_color=False)
        with patch.dict(sku_catalog._RUNTIME, {"H0RZR": sku, "H0WHT": white}):
            self.assertFalse(capabilities_for_device({"model": "H0RZR"}).supports_streaming)
            self.assertTrue(
                capabilities_for_device({"model": "H0RZR", "segment_mode": "single"}).supports_streaming
            )
            self.assertFalse(
                capabilities_for_device({"model": "H0WHT", "segment_mode": "single"}).supports_streaming
            )

    def test_per_bulb_keeps_the_zones_up_to_the_mask_width(self):
        cap = capabilities_for_device(dict(H7020, segment_mode="ptreal"))
        self.assertEqual(cap.segment_count, 15)
        self.assertTrue(cap.supports_segments)
        self.assertTrue(cap.supports_streaming)
        self.assertEqual(cap.max_update_hz, 10.0)

        wide = capabilities_for_device(dict(H619C, segment_mode="ptreal", segment_count_override=60))
        self.assertEqual(wide.segment_count, 32)

    def test_monitor_and_music_sync_treat_one_colour_as_one_zone(self):
        from lumisync.sync.session import _streams_one_colour

        self.assertTrue(_streams_one_colour(capabilities_for_device(H7020)))
        self.assertFalse(_streams_one_colour(capabilities_for_device(dict(H7020, segment_mode="ptreal"))))
        self.assertFalse(_streams_one_colour(capabilities_for_device(H619C)))


class StreamModeAdapterTests(unittest.TestCase):
    def adapter(self, device):
        adapter = GoveeLanAdapter(dict(device), FakeSocket())
        adapter.RAZER_SWITCH_GAP_S = 0
        return adapter

    def test_one_colour_sends_the_frame_average_as_a_colour_command(self):
        adapter = self.adapter(H7020)
        with patch.object(adapter, "set_color", wraps=adapter.set_color) as set_color, \
                patch.object(connection, "send_razer_data") as razer, \
                patch.object(connection, "send_ptreal_segments") as ptreal:
            adapter.set_segments([(255, 0, 0), (0, 0, 255), (0, 255, 0), (1, 1, 1)])

        set_color.assert_called_once_with(64, 64, 64)
        razer.assert_not_called()
        ptreal.assert_not_called()
        (message,) = messages(adapter.server)
        self.assertEqual(message["cmd"], "colorwc")
        self.assertEqual(message["data"]["color"], {"r": 64, "g": 64, "b": 64})

    def test_one_colour_keeps_the_h6080_colour_command(self):
        adapter = self.adapter({"ip": "192.0.2.30", "model": "H6080", "segment_mode": "single"})
        adapter.set_segments([(10, 20, 30)])
        (message,) = messages(adapter.server)
        self.assertEqual(message["cmd"], "colorwc")
        self.assertEqual(message["data"]["lightType"], 1)

    def test_one_colour_skips_an_unchanged_colour_for_two_seconds(self):
        adapter = self.adapter(H7020)
        with patch.object(govee_lan.time, "monotonic", return_value=100.0), \
                patch.object(adapter, "set_color") as set_color:
            adapter.set_segments([(5, 6, 7)])
            adapter.set_segments([(5, 6, 7)])
            self.assertEqual(set_color.call_count, 1)
            adapter.set_segments([(8, 6, 7)])  # a new colour goes out at once
            self.assertEqual(set_color.call_count, 2)
        with patch.object(govee_lan.time, "monotonic", return_value=101.9), \
                patch.object(adapter, "set_color") as set_color:
            adapter.set_segments([(8, 6, 7)])
            set_color.assert_not_called()
        with patch.object(govee_lan.time, "monotonic", return_value=102.0), \
                patch.object(adapter, "set_color") as set_color:
            adapter.set_segments([(8, 6, 7)])  # refreshed after 2 s
            set_color.assert_called_once_with(8, 6, 7)

    def test_a_new_stream_always_sends_its_first_colour(self):
        adapter = self.adapter(H7020)
        with patch.object(govee_lan.time, "monotonic", return_value=50.0), \
                patch.object(adapter, "set_color") as set_color:
            adapter.set_segments([(5, 6, 7)])
            adapter.begin_stream()
            adapter.set_segments([(5, 6, 7)])
        self.assertEqual(set_color.call_count, 2)

    def test_a_failed_colour_send_is_retried_on_the_next_frame(self):
        adapter = self.adapter(H7020)
        with patch.object(govee_lan.time, "monotonic", return_value=10.0), \
                patch.object(adapter, "set_color", side_effect=[OSError("unreachable"), None]) as set_color:
            with self.assertRaises(OSError):
                adapter.set_segments([(5, 6, 7)])
            adapter.set_segments([(5, 6, 7)])
        self.assertEqual(set_color.call_count, 2)

    def test_per_bulb_fits_the_frame_and_sends_ptreal_records(self):
        adapter = self.adapter(dict(H7020, segment_mode="ptreal"))
        with patch.object(connection, "send_ptreal_segments") as ptreal, \
                patch.object(connection, "send_razer_data") as razer:
            adapter.set_segments([(1, 2, 3), (4, 5, 6)])

        razer.assert_not_called()
        ptreal.assert_called_once()
        server, device, colors = ptreal.call_args.args
        self.assertIs(server, adapter.server)
        self.assertIs(device, adapter.device)
        # Cycled to the H7020's 15 bulbs, like the razer stream.
        self.assertEqual(colors, [(1, 2, 3), (4, 5, 6)] * 7 + [(1, 2, 3)])

    def test_per_bulb_message_reaches_the_light(self):
        adapter = self.adapter(dict(H619C, segment_mode="ptreal", segment_count_override=3))
        adapter.set_segments([(1, 2, 3), (1, 2, 3), (9, 9, 9)])
        (message,) = messages(adapter.server)
        self.assertEqual(message["cmd"], "ptReal")
        self.assertEqual(len(message["data"]["command"]), 2)

    def test_standard_and_older_experimental_modes_are_unchanged(self):
        frame = [(1, 2, 3), (4, 5, 6)]
        cases = (
            ({}, "send_razer_data"),
            ({"segment_mode": "standard"}, "send_razer_data"),
            ({"segment_mode": "multi_pack"}, "send_segment_frame_multi_pack"),
            ({"segment_mode": "gradient"}, "send_segment_frame_gradient"),
        )
        for extra, expected in cases:
            with self.subTest(mode=extra.get("segment_mode")):
                adapter = self.adapter(dict(H619C, segment_count_override=2, **extra))
                senders = ("send_razer_data", "send_segment_frame_multi_pack",
                           "send_segment_frame_gradient", "send_ptreal_segments")
                mocks = {name: Mock() for name in senders}
                with patch.multiple(connection, **mocks), patch.object(adapter, "set_color") as set_color:
                    adapter.set_segments(frame)
                set_color.assert_not_called()
                for name, mock in mocks.items():
                    self.assertEqual(mock.call_count, 1 if name == expected else 0, name)

    def test_h7020_on_the_razer_stream_by_choice_sends_razer_frames(self):
        adapter = self.adapter(dict(H7020, segment_mode="standard"))
        adapter.set_segments([(1, 2, 3)])
        (blob,) = razer_blobs(adapter.server)
        self.assertEqual(blob[3], 0xB0)
        self.assertEqual(blob[5], 15)

    def test_command_streams_never_switch_razer_mode(self):
        for device in (H7020, dict(H619C, segment_mode="ptreal"), dict(H619C, segment_mode="single")):
            with self.subTest(mode=govee_stream_mode(device)):
                adapter = self.adapter(device)
                adapter.begin_stream()
                adapter.keep_stream_alive()
                adapter.end_stream()
                self.assertEqual(adapter.server.sent, [])

    def test_razer_streams_still_switch_razer_mode(self):
        for device in (H619C, dict(H7020, segment_mode="standard"), dict(H619C, segment_mode="multi_pack")):
            with self.subTest(mode=govee_stream_mode(device)):
                adapter = self.adapter(device)
                adapter.begin_stream()
                adapter.keep_stream_alive()
                adapter.end_stream()
                blobs = razer_blobs(adapter.server)
                repeats = adapter.RAZER_SWITCH_REPEATS
                self.assertEqual(len(blobs), repeats * 2 + 1)
                self.assertTrue(all(blob[:5] == RAZER_ON for blob in blobs[:repeats + 1]))
                self.assertTrue(all(blob[4] == 0 for blob in blobs[repeats + 1:]))


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()


class FakeSettings:
    def value(self, _key, default=None):
        return default

    def setValue(self, _key, _value):
        pass


class FakeSyncController(QObject):
    brightness_changed = Signal(str, float)

    def __init__(self, devices):
        super().__init__()
        self.devices = devices
        self.server = None
        self.socket = FakeSocket()

    def get_selected_devices(self):
        return [as_device(device).copy() for device in self.devices]

    def _ensure_server(self):
        if self.server is None:
            self.server = self.socket

    def is_syncing(self):
        return False

    def close_server(self):
        self.server = None


class LedTestRoutingTests(_QtCase):
    SINGLE = dict(H7020, ip="192.0.2.21", mac="single")
    PER_BULB = dict(H7020, ip="192.0.2.22", mac="per-bulb", segment_mode="ptreal")
    RAZER = dict(H619C, ip="192.0.2.23", mac="razer")

    def widget(self):
        from lumisync.gui.widgets.led_mapping_widget import LedMappingWidget

        controller = FakeSyncController([self.SINGLE, self.PER_BULB, self.RAZER])
        widget = LedMappingWidget(FakeSettings(), sync_controller=controller)
        self.addCleanup(widget.deleteLater)
        widget._test_mode_active = True
        return widget, controller.socket

    def test_one_colour_and_per_bulb_lights_get_driver_frames_without_razer(self):
        from lumisync.gui.widgets.led_mapping_widget import zone_test_color

        widget, socket = self.widget()
        colors = [zone_test_color(index) for index in range(15)]

        with patch("lumisync.gui.widgets.led_mapping_widget.start_task") as start_task:
            widget._send_colors_to_strip(colors, skip_razer_enable=False)
        start_task.assert_not_called()  # Govee UDP goes out at once.

        (single,) = messages(socket, self.SINGLE["ip"])
        self.assertEqual(single["cmd"], "colorwc")
        # Resampled to the light's one zone: the first LED's colour.
        r, g, b = colors[0]
        self.assertEqual(single["data"]["color"], {"r": r, "g": g, "b": b})

        (per_bulb,) = messages(socket, self.PER_BULB["ip"])
        self.assertEqual(per_bulb["cmd"], "ptReal")
        sent = [base64.b64decode(item) for item in per_bulb["data"]["command"]]
        self.assertEqual(sent, connection.build_ptreal_segment_packets(colors))

        blobs = razer_blobs(socket, self.RAZER["ip"])
        self.assertEqual(blobs[0][:5], RAZER_ON)
        self.assertEqual(blobs[1][3], 0xB0)
        self.assertEqual(blobs[1][5], 10)

    def test_razer_on_and_off_skip_one_colour_and_per_bulb_lights(self):
        widget, socket = self.widget()

        widget._enable_razer_mode()
        widget._disable_razer_mode()

        self.assertEqual(messages(socket, self.SINGLE["ip"]), [])
        self.assertEqual(messages(socket, self.PER_BULB["ip"]), [])
        blobs = razer_blobs(socket, self.RAZER["ip"])
        self.assertEqual([blob[4] for blob in blobs], [1, 0])

    def test_layout_retries_entry_then_only_refreshes_razer_colour_frames(self):
        widget, socket = self.widget()
        widget._start_test_mode()
        self.assertTrue(widget._startup_retry.isActive())
        widget._startup_retry.stop()
        widget._retry_test_start()
        widget._refresh_test_colors()
        widget._refresh_test_colors()
        self.assertEqual(
            [b[3] for b in razer_blobs(socket, self.RAZER["ip"])],
            [0xB1, 0xB0, 0xB1, 0xB0, 0xB0, 0xB0],
        )
        for device in (self.SINGLE, self.PER_BULB):
            self.assertEqual(len(messages(socket, device["ip"])), 1)
        widget._stop_test_mode()

    def test_cancelled_layout_never_rearms_over_live_sync(self):
        widget, socket = self.widget()
        widget._start_test_mode()
        widget._stop_test_mode()
        self.assertFalse(widget._test_timer.isActive())
        self.assertFalse(widget._startup_retry.isActive())
        socket.sent.clear()
        widget._retry_test_start()
        widget._refresh_test_colors()
        self.assertEqual(socket.sent, [])

    def test_stopping_the_test_sends_black_before_the_socket_closes(self):
        widget, socket = self.widget()
        widget._send_colors_to_strip([(255, 0, 0)] * 15, skip_razer_enable=False)
        socket.sent.clear()

        widget._stop_test_mode()

        (single,) = messages(socket, self.SINGLE["ip"])
        self.assertEqual(single["data"]["color"], {"r": 0, "g": 0, "b": 0})
        (per_bulb,) = messages(socket, self.PER_BULB["ip"])
        self.assertEqual(per_bulb["cmd"], "ptReal")
        self.assertIsNone(widget.sync_controller.server)


class StreamModeControllerTests(_QtCase):
    def controller(self, device):
        from lumisync.gui.controllers.device_controller import DeviceController

        with patch("lumisync.gui.controllers.device_controller.devices.get_data",
                   return_value={"devices": [], "selectedDevice": 0}):
            controller = DeviceController()
        self.addCleanup(controller.shutdown)
        controller.devices = [dict(device)]
        notices = []
        controller.notice.connect(lambda message, kind: notices.append((message, kind)))
        return controller, notices

    def test_choice_is_saved_on_the_device(self):
        controller, notices = self.controller(H619C)
        updated = []
        controller.device_updated.connect(lambda index, device: updated.append((index, device)))
        with patch.object(controller._store, "write") as write:
            self.assertTrue(controller.set_stream_mode_at(0, "single"))

        self.assertEqual(controller.devices[0]["segment_mode"], "single")
        self.assertEqual(write.call_args.args[0]["devices"][0]["segment_mode"], "single")
        self.assertEqual(updated[-1][0], 0)
        self.assertEqual(updated[-1][1]["segment_mode"], "single")
        self.assertIn(("H619C: sync stream set to one colour", "success"), notices)
        self.assertEqual(capabilities_for_device(controller.devices[0]).segment_count, 1)

    def test_the_model_default_is_stored_as_no_field(self):
        cases = (
            (dict(H7020, segment_mode="ptreal"), "single"),
            (dict(H619C, segment_mode="single"), "standard"),
            (dict(H619C, segment_mode="multi_pack"), "standard"),
        )
        for device, mode in cases:
            with self.subTest(device=device["model"], mode=mode):
                controller, _notices = self.controller(device)
                with patch.object(controller._store, "write") as write:
                    self.assertTrue(controller.set_stream_mode_at(0, mode))
                self.assertNotIn("segment_mode", controller.devices[0])
                self.assertNotIn("segment_mode", write.call_args.args[0]["devices"][0])
                self.assertEqual(govee_stream_mode(controller.devices[0]), mode)

    def test_razer_stream_is_stored_for_a_light_that_defaults_to_one_colour(self):
        controller, _notices = self.controller(H7020)
        with patch.object(controller._store, "write"):
            self.assertTrue(controller.set_stream_mode_at(0, "STANDARD"))
        self.assertEqual(controller.devices[0]["segment_mode"], "standard")

    def test_busy_light_keeps_its_stream(self):
        controller, notices = self.controller(H619C)
        controller.mark_device_output(controller.devices[0], "Monitor sync", active=True)
        with patch.object(controller._store, "write") as write:
            self.assertFalse(controller.set_stream_mode_at(0, "ptreal"))
        write.assert_not_called()
        self.assertNotIn("segment_mode", controller.devices[0])
        self.assertIn(
            ("Finish the current output before changing this device's sync stream.", "error"), notices
        )

    def test_other_lights_and_unknown_streams_are_refused(self):
        for device, mode in (
            (dict(H619C, transport="govee_cloud"), "single"),
            ({"transport": "ble", "mac": "panel", "ble_address": "AA"}, "single"),
            ({"transport": "tuya", "device_id": "strip", "mac": "tuya:strip"}, "single"),
            (H619C, "gradient"),
            (H619C, "rainbow"),
        ):
            with self.subTest(device=device.get("transport", "lan"), mode=mode):
                controller, notices = self.controller(device)
                with patch.object(controller._store, "write") as write:
                    self.assertFalse(controller.set_stream_mode_at(0, mode))
                write.assert_not_called()
                self.assertNotIn("segment_mode", controller.devices[0])
                self.assertEqual(notices[-1][1], "error")

    def test_failed_save_keeps_the_in_memory_stream(self):
        controller, _notices = self.controller(H619C)
        with patch.object(controller._store, "write", side_effect=OSError("disk error")):
            self.assertFalse(controller.set_stream_mode_at(0, "single"))
        self.assertNotIn("segment_mode", controller.devices[0])


class StreamModeInspectorTests(_QtCase):
    def inspector(self, device):
        from lumisync.gui.widgets.device_inspector import DeviceInspector

        inspector = DeviceInspector()
        self.addCleanup(inspector.deleteLater)
        inspector.set_device(0, dict(device), {}, primary=False)
        return inspector

    @staticmethod
    def items(combo):
        return [(combo.itemText(index), combo.itemData(index)) for index in range(combo.count())]

    def test_h7020_offers_every_stream_with_one_colour_as_default(self):
        inspector = self.inspector(H7020)
        combo = inspector.stream_mode_combo

        self.assertFalse(combo.isHidden())
        self.assertEqual(combo.accessibleName(), "Sync stream")
        self.assertIn("does nothing", combo.toolTip())
        self.assertEqual(self.items(combo), [
            ("Sync: per zone", "standard"),
            ("Sync: one colour · default", "single"),
            ("Sync: per bulb · experimental", "ptreal"),
        ])
        self.assertEqual(combo.currentData(), "single")
        self.assertEqual(inspector.zones_value.text(), "Whole light · one colour")
        self.assertTrue(inspector.zones_button.isHidden())

    def test_other_govee_lights_default_to_per_zone(self):
        inspector = self.inspector(H619C)
        combo = inspector.stream_mode_combo
        self.assertEqual(combo.itemText(0), "Sync: per zone · default")
        self.assertEqual(combo.currentData(), "standard")
        self.assertEqual(inspector.zones_value.text(), "10 zones · default")

    def test_the_chosen_stream_is_selected(self):
        inspector = self.inspector(dict(H7020, segment_mode="ptreal"))
        self.assertEqual(inspector.stream_mode_combo.currentData(), "ptreal")
        self.assertEqual(inspector.zones_value.text(), "15 zones · default")

        inspector = self.inspector(dict(H619C, segment_mode="single"))
        self.assertEqual(inspector.stream_mode_combo.currentData(), "single")
        self.assertEqual(inspector.zones_value.text(), "Whole light · one colour")

    def test_an_older_experimental_stream_is_shown_as_it_is(self):
        combo = self.inspector(dict(H619C, segment_mode="multi_pack")).stream_mode_combo
        self.assertEqual(combo.count(), 4)
        self.assertEqual(combo.currentData(), "multi_pack")
        self.assertEqual(combo.currentText(), "Sync: multi pack")

    def test_hidden_for_lights_without_a_govee_lan_stream(self):
        for device in (
            dict(H619C, transport="govee_cloud", device_id="cloud", account_id="a"),
            {"transport": "ble", "ble_address": "AA:BB", "mac": "AA:BB", "model": "IDM"},
            {"transport": "tuya", "device_id": "strip", "ip": "192.0.2.40", "model": "LSC"},
            {"transport": "usb", "type": "rgb_fusion2", "device_id": "board", "model": "B550"},
            {"ip": "192.0.2.41", "mac": "bulb", "model": "H7010"},  # white only
        ):
            with self.subTest(device=device.get("model")):
                combo = self.inspector(device).stream_mode_combo
                self.assertTrue(combo.isHidden())
                self.assertEqual(combo.count(), 0)

    def test_only_a_user_choice_emits(self):
        inspector = self.inspector(H7020)
        emitted = []
        inspector.stream_mode_changed.connect(lambda index, mode: emitted.append((index, mode)))

        inspector.set_device(3, dict(H619C), {}, primary=False)
        inspector.set_device(3, dict(H7020), {}, primary=False)
        self.assertEqual(emitted, [])

        combo = inspector.stream_mode_combo
        combo.setCurrentIndex(combo.findData("ptreal"))
        self.assertEqual(emitted, [(3, "ptreal")])


class StreamModeDevicesViewTests(_QtCase):
    def view(self, controller):
        from lumisync.gui.views.devices_view import DevicesView

        view = DevicesView(controller)
        self.addCleanup(view.deleteLater)
        view.resize(1100, 760)
        view._apply_device_list()
        view._open_inspector(0)
        return view

    def controller(self):
        from lumisync.gui.controllers.device_controller import DeviceController

        with patch("lumisync.gui.controllers.device_controller.devices.get_data",
                   return_value={"devices": [], "selectedDevice": 0}):
            controller = DeviceController()
        self.addCleanup(controller.shutdown)
        controller.devices = [dict(H7020)]
        return controller

    def test_inspector_choice_saves_and_refreshes_the_panel(self):
        controller = self.controller()
        write = Mock()
        with patch.object(controller, "get_groups", return_value=[]), \
                patch.object(controller, "refresh_device_states"), \
                patch.object(controller._store, "write", write):
            view = self.view(controller)
            self.assertEqual(view.inspector.zones_value.text(), "Whole light · one colour")
            combo = view.inspector.stream_mode_combo
            combo.setCurrentIndex(combo.findData("ptreal"))
            self.app.processEvents()
            view._apply_device_list()

        self.assertEqual(write.call_args.args[0]["devices"][0]["segment_mode"], "ptreal")
        self.assertEqual(view.inspector.stream_mode_combo.currentData(), "ptreal")
        self.assertEqual(view.inspector.zones_value.text(), "15 zones · default")

    def test_a_refused_choice_shows_the_saved_stream_again(self):
        controller = self.controller()
        with patch.object(controller, "get_groups", return_value=[]), \
                patch.object(controller, "refresh_device_states"), \
                patch.object(controller, "is_device_busy", return_value=True):
            view = self.view(controller)
            combo = view.inspector.stream_mode_combo
            combo.setCurrentIndex(combo.findData("standard"))
        self.assertEqual(view.inspector.stream_mode_combo.currentData(), "single")
        self.assertNotIn("segment_mode", controller.devices[0])


if __name__ == "__main__":
    unittest.main()
