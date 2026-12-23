"""Sync help is local, specific to the selected transport and safe to share."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

from lumisync import __version__
from lumisync.drivers.registry import capabilities_for_device
from lumisync.gui.utils.device_diagnostics import sync_help
from lumisync.gui.widgets.device_inspector import DeviceInspector


H6054 = {"transport": "govee_account", "model": "H6054", "account_id": "account"}
WASHER = {
    "transport": "tuya",
    "tuya_category": "djdd",
    "model": "Bedroom washer",
    "tuya_functions": {"colour_data": {"dp_id": 24}},
    "dp_schema": "v1",  # a stale value saved by 0.8.2
}


def help_for(device):
    return sync_help(device, capabilities_for_device(device))


class SyncHelpTests(unittest.TestCase):
    def test_account_guidance_does_not_offer_local_stream_controls(self):
        for device in (H6054, dict(WASHER, transport="tuya_cloud")):
            with self.subTest(transport=device["transport"]):
                info = help_for(device)
                self.assertIn("Manual controls only", info.summary)
                self.assertNotIn("Sync stream", info.summary)
                self.assertNotIn("Local Wi-Fi", " ".join(info.steps))
                self.assertNotIn("LED layout", " ".join(info.steps))
        govee = " ".join(help_for(H6054).steps)
        self.assertIn("LAN Control", govee)
        self.assertIn("H6054", govee)
        self.assertNotIn("Govee", " ".join(help_for(dict(WASHER, transport="tuya_cloud")).steps))

    def test_h6672_reports_the_live_override_and_leaves_it_alone(self):
        device = {"model": "H6672", "segment_count_override": 6}
        info = help_for(device)
        self.assertIn("Sync zones: 6", info.summary)
        self.assertIn("14 zones", " ".join(info.steps))
        self.assertIn("stays white", " ".join(info.steps))
        self.assertEqual(device, {"model": "H6672", "segment_count_override": 6})

    def test_h7020_distinguishes_uniform_output_from_individual_bulbs(self):
        single = help_for({"model": "H7020"})
        self.assertIn("uniformly", " ".join(single.steps))
        self.assertIn("per bulb", " ".join(single.steps))
        self.assertIn("Sync zones: 1", single.summary)
        bulbs = help_for({"model": "H7020", "segment_mode": "ptreal"})
        self.assertIn("Sync stream: per bulb", bulbs.summary)
        self.assertIn("Sync zones: 15", bulbs.summary)
        self.assertNotIn("uniformly", " ".join(bulbs.steps))
        standard = help_for({"model": "H7020", "segment_mode": "standard"})
        self.assertIn("ignores per-zone", " ".join(standard.steps))

    def test_wall_washer_uses_driver_encoding_and_zone_detection(self):
        info = help_for(WASHER)
        self.assertIn("Colour format: HSV", info.summary)
        self.assertNotIn("Bedroom", info.summary)
        self.assertIn("one colour", " ".join(info.steps))
        paint = help_for(dict(WASHER, tuya_paint_dp=61, tuya_paint_zones=12))
        self.assertIn("Sync zones: 12", paint.summary)
        self.assertIn("wall washer", " ".join(paint.steps))
        self.assertNotIn("per bulb", " ".join(paint.steps))

    def test_only_known_model_and_stream_labels_are_shareable(self):
        device = {
            "model": "Owner's address", "name": "Kitchen", "mac": "AA:BB:CC",
            "ip": "192.0.2.7", "account_id": "owner@example.com", "device_id": "abc",
            "local_key": "secret", "segment_mode": "custom\nsecret",
        }
        with patch("lumisync.gui.utils.device_diagnostics.sys.platform", "win32"):
            self.assertEqual(help_for(device).summary, (
                f"LumiSync {__version__} · Windows\nGovee unknown model · Local Wi-Fi\n"
                "Sync stream: other\nSync zones: 10"
            ))

    def test_unrelated_device_types_get_no_help_action(self):
        for device in ({"transport": "usb"}, {"transport": "ble"}, {"model": "H7010"},
                       {"transport": "tuya", "device_kind": "smart_plug"}):
            with self.subTest(device=device):
                self.assertIsNone(help_for(device))


class SyncHelpInspectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.inspector = DeviceInspector()
        self.addCleanup(self.inspector.deleteLater)

    def tearDown(self):
        self.doCleanups()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_dialog_copies_only_the_displayed_summary_on_request(self):
        inspector = self.inspector
        changes = []
        inspector.stream_mode_changed.connect(lambda *args: changes.append(args))
        inspector.connection_changed.connect(lambda *args: changes.append(args))
        device = {"model": "H619B", "name": "Private name", "ip": "192.0.2.6"}
        with patch("lumisync.connection.create_lan_socket") as socket, \
                patch("lumisync.gui.widgets.device_inspector.QGuiApplication") as gui:
            inspector.set_device(0, device, {}, primary=False)
            self.assertFalse(inspector.sync_help_button.isHidden())
            inspector.sync_help_button.click()
            dialog = inspector.findChild(QDialog)
            self.assertTrue(dialog.isVisible())
            summary = help_for(device).summary
            self.assertIn(summary, [label.text() for label in dialog.findChildren(QLabel)])
            gui.clipboard.assert_not_called()
            copy = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Copy details")
            copy.click()
            gui.clipboard().setText.assert_called_once_with(summary)
            self.assertTrue(dialog.isVisible())
            dialog.reject()
            socket.assert_not_called()
        self.assertEqual(changes, [])

    def test_reused_inspector_tracks_available_connections_and_selected_light(self):
        inspector = self.inspector
        dual = dict(H6054, cloud_transport="govee_account", local_transport="lan", ip="192.0.2.5")
        inspector.set_device(0, dual, {}, primary=False)
        self.assertIn("Choose Local Wi-Fi", " ".join(inspector._sync_help.steps))
        inspector.set_device(1, H6054, {}, primary=False)
        self.assertNotIn("Choose Local Wi-Fi", " ".join(inspector._sync_help.steps))
        inspector.set_device(2, {"model": "H7010"}, {}, primary=False)
        self.assertTrue(inspector.sync_help_button.isHidden())
        self.assertIsNone(inspector._sync_help)
