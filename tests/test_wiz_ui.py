"""Manual WiZ enrollment, local control and capability-aware UI, without a real light."""

import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from lumisync.drivers import wiz_lan
from lumisync.gui.controllers import device_admin, device_controller, discovery
from lumisync.gui.dialogs.add_device_dialog import AddDeviceDialog
from lumisync.gui.views import devices_view
from lumisync.gui.widgets.device_card import DeviceCard, device_subline
from lumisync.gui.widgets.device_inspector import DeviceInspector


KEY = "ab" * 16
LIGHT = {
    "ip": "192.0.2.42", "model": "WiZ A60", "mac": "wiz:001122334455",
    "device_id": "wiz:001122334455", "transport": "wiz", "type": "wiz",
    "device_kind": "light_bulb", "wiz_rgb": True, "wiz_white": True,
    "color_temp_min": 2200, "color_temp_max": 6500,
}


def _inline(action, finished):
    finished(action(), None)


class WizUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with (
            patch.object(device_controller.devices, "get_data", return_value={"devices": []}),
            patch.object(device_controller.tuya_presence, "subscribe"),
        ):
            self.controller = device_controller.DeviceController()
        self.addCleanup(self.controller.shutdown)
        self.save = self.enterContext(patch.object(self.controller._store, "write"))
        self.refresh = self.enterContext(patch.object(self.controller, "refresh_device_state_at"))
        self.probe = self.enterContext(patch.object(wiz_lan, "probe_light", return_value=dict(LIGHT)))
        self.vault = self.enterContext(patch.object(wiz_lan, "vault"))
        self.messages = []
        self.controller.status_updated.connect(self.messages.append)

    def test_manual_dialog_validation_and_dispatch(self):
        dialog = AddDeviceDialog()
        self.addCleanup(dialog.close)
        dialog.resize(440, 475)
        dialog.show()
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("wiz"))
        self.app.processEvents()
        self.assertTrue(dialog.ip_entry.isVisible() and dialog.wiz_key_entry.isVisible())
        self.assertFalse(dialog.port_entry.isVisible() or dialog.tuya_key_entry.isVisible())
        self.assertEqual(dialog.wiz_key_entry.echoMode(), QLineEdit.EchoMode.Password)
        dialog.add_button.click()
        self.assertTrue(dialog.status_label.isVisible())
        self.assertTrue(dialog.rect().contains(dialog.add_button.geometry()))
        dialog.ip_entry.setText(LIGHT["ip"])
        dialog.model_entry.setText(" Desk ")
        dialog.wiz_key_entry.setText("bad")
        dialog.add_button.click()
        self.assertIn("32", dialog.status_label.text())
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        dialog.wiz_key_entry.setText(KEY)
        dialog.add_button.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        with (
            patch.object(devices_view, "AddDeviceDialog", return_value=dialog),
            patch.object(dialog, "exec", return_value=dialog.result()),
            patch.object(self.controller, "add_wiz_device_manually") as add,
        ):
            devices_view.DevicesView._on_add_manual(self)
        add.assert_called_once_with(LIGHT["ip"], "Desk", signing_key=KEY)
        self.assertEqual(dialog.wiz_key_entry.text(), "")

    def test_probe_and_key_storage_off_ui_thread_save_only_reference(self):
        threads = []

        def probe(ip, *, signing_key):
            threads.append(threading.get_ident())
            return dict(LIGHT)

        self.probe.side_effect = probe
        self.vault.put_or_keep.return_value = False
        self.assertTrue(self.controller.add_wiz_device_manually(LIGHT["ip"], "Desk", signing_key=KEY))
        self.assertFalse(self.controller.add_wiz_device_manually(LIGHT["ip"]))
        deadline = time.monotonic() + 3
        while self.controller._wiz_busy and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertFalse(self.controller._wiz_busy)
        self.probe.assert_called_once_with(LIGHT["ip"], signing_key=KEY)
        self.assertNotEqual(threads[0], threading.get_ident())
        self.vault.put_or_keep.assert_called_once_with("wiz-local/001122334455", {"signing_key": KEY})
        self.assertEqual(self.controller.devices[0]["wiz_key_ref"], "wiz-local/001122334455")
        self.assertEqual(self.controller.devices[0].name, "Desk")
        self.assertIn("only for this session", self.messages[-1])
        self.assertNotIn(KEY, repr((self.messages, self.save.call_args, self.controller.devices)))
        self.refresh.assert_called_once_with(0)

    @patch.object(device_admin, "start_task", _inline)
    def test_new_address_preserves_identity_name_and_key_and_removal_deletes_key(self):
        saved = dict(LIGHT, name="Old name", ip="192.0.2.10", wiz_key_ref="wiz-local/001122334455")
        self.controller.devices = [saved]
        self.controller.add_wiz_device_manually(LIGHT["ip"])
        self.assertEqual(len(self.controller.devices), 1)
        device = self.controller.devices[0]
        self.assertEqual((device.ip, device.name, device.mac), (LIGHT["ip"], "Old name", LIGHT["mac"]))
        self.assertEqual(device["wiz_key_ref"], saved["wiz_key_ref"])
        self.vault.put_or_keep.assert_not_called()
        self.save.side_effect = OSError()
        self.assertFalse(self.controller.remove_device(0))
        self.vault.delete.assert_not_called()
        self.save.side_effect = None
        self.assertTrue(self.controller.remove_device(0))
        self.vault.delete.assert_called_once_with(saved["wiz_key_ref"])

    @patch.object(device_admin, "start_task", _inline)
    def test_no_write_before_successful_unique_probe(self):
        self.probe.side_effect = wiz_lan.WizError("No WiZ reply")
        self.controller.add_wiz_device_manually(LIGHT["ip"], signing_key=KEY)
        self.assertEqual(self.messages[-1], "No WiZ reply")
        self.probe.side_effect = None
        self.controller.devices = [{"ip": LIGHT["ip"], "transport": "lan", "model": LIGHT["model"]}]
        self.controller.add_wiz_device_manually(LIGHT["ip"], signing_key=KEY)
        self.assertIn("Another saved device", self.messages[-1])
        self.save.assert_not_called()
        self.vault.put_or_keep.assert_not_called()

    @patch.object(device_admin, "start_task", _inline)
    def test_failed_save_cleans_up_new_key(self):
        self.save.side_effect = OSError()
        self.controller.add_wiz_device_manually(LIGHT["ip"], signing_key=KEY)
        self.assertEqual(self.controller.devices, [])
        self.vault.delete.assert_called_once_with("wiz-local/001122334455")

    def test_manual_commands_and_status_use_local_adapter(self):
        self.controller.devices = [LIGHT]
        with patch.object(self.controller, "_start_status_refresh") as start:
            self.controller.refresh_local_device_states()
            start.assert_called_once_with([0])
        with (
            patch.object(device_controller, "start_task", _inline),
            patch.object(self.controller, "_schedule_status_refresh"),
            patch.object(wiz_lan.WizLightAdapter, "set_color_temperature") as white,
        ):
            self.controller.set_color_temperature_at(0, 1700)
            white.assert_called_once_with(2200)
        self.assertEqual(self.controller.get_device_state_at(0)["command_route"], "local")
        worker = discovery.DeviceStatusWorker([(0, LIGHT)])
        updates = []
        worker.state_updated.connect(lambda _, update: updates.append(update))
        with patch.object(wiz_lan.WizLightAdapter, "query_status", side_effect=[
            {"online": True, "power_on": True}, wiz_lan.WizError("Check the key.")
        ]):
            worker.run()
            worker.run()
        self.assertEqual([s["status_origin"] for s in updates], ["local", "local"])
        self.assertTrue(updates[0]["power_on"])
        self.assertEqual(updates[1]["last_error"], "Check the key.")

    def test_manual_controls_match_white_or_rgb_capabilities(self):
        inspector = DeviceInspector()
        self.addCleanup(inspector.close)
        for rgb, white in ((True, True), (False, True), (False, False)):
            light = dict(LIGHT, wiz_rgb=rgb, wiz_white=white)
            card = DeviceCard(0, light)
            self.addCleanup(card.close)
            inspector.set_device(0, light, {}, primary=False)
            self.assertIn("WiZ", device_subline(light))
            self.assertIn("manual controls", inspector.zones_value.text())
            self.assertEqual(not card.color_swatch.isHidden(), rgb)
            self.assertEqual(not inspector.color_controls.isHidden(), rgb)
            self.assertEqual(not inspector.temperature_controls.isHidden(), white)
            self.assertFalse(inspector.brightness_controls.isHidden())
            self.assertEqual(not inspector.sync_row.isHidden(), rgb)
            self.assertEqual(not inspector.usb_options_panel.isHidden(), rgb)
            self.assertEqual(inspector.sync_options() is not None, rgb)
            self.assertTrue(inspector.sync_interval_row.isHidden())
            for button in (inspector.default_button, inspector.sync_help_button, inspector.zones_button):
                self.assertTrue(button.isHidden())

    def test_rgb_sync_requires_confirmation_and_only_exposes_rate_when_enabled(self):
        self.controller.devices = [dict(LIGHT)]
        # Building a DevicesView refreshes every card. A UI-only test must
        # never start a real status thread for the fixture address.
        self.enterContext(patch.object(self.controller, "refresh_device_states"))
        self.enterContext(patch.object(wiz_lan, "wizlight", side_effect=AssertionError("Unexpected WiZ I/O")))
        self.enterContext(patch.object(self.controller, "_forget_sync_selection"))
        # The view posts a deferred device-list update. Dispose of the view
        # and its callbacks on the GUI thread before QApplication shuts down.
        with patch.object(devices_view, "start_task"):
            view = devices_view.DevicesView(self.controller)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view._open_inspector(0)
        inspector = view.inspector
        self.assertIn("WiZ", inspector.usb_options_label.text())
        self.assertIn("experimental", inspector.sync_hint.text().lower())
        self.assertFalse(inspector.sync_switch.isChecked())
        self.assertTrue(inspector.sync_interval_row.isHidden())
        with patch.object(devices_view, "confirm_lighting_sync", return_value=False) as confirm:
            inspector.sync_switch.click()
        confirm.assert_called_once()
        self.save.assert_not_called()
        self.assertFalse(inspector.sync_switch.isChecked())
        self.assertEqual(inspector.sync_switch.accessibleDescription(), "Off")
        with patch.object(devices_view, "confirm_lighting_sync", return_value=True) as confirm:
            inspector.sync_switch.click()
        confirm.assert_called_once()
        self.assertIs(self.controller.devices[0]["lighting_sync_enabled"], True)
        self.assertTrue(inspector.sync_switch.isChecked())
        self.assertFalse(inspector.sync_interval_row.isHidden())
        self.assertFalse(inspector.default_button.isHidden())
        self.assertIn("one colour", inspector.zones_value.text())
        for row in (
            inspector.color_correction_row, inspector.layout_row, inspector.effect_row,
            inspector.secondary_color_row, inspector.stream_mode_combo, inspector.sync_help_button,
            inspector.boost_color_button, inspector.zones_button, inspector.reset_zones_button,
        ):
            self.assertTrue(row.isHidden())
        combo = inspector.sync_interval_combo
        self.assertEqual(combo.currentData(), "2hz")
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["2hz", "4hz"])
        combo.setCurrentIndex(combo.findData("4hz"))
        self.assertEqual(self.controller.devices[0]["lighting_sync_interval"], "4hz")
        with patch.object(devices_view, "confirm_lighting_sync") as confirm:
            inspector.sync_switch.click()
        confirm.assert_not_called()
        self.assertFalse(self.controller.devices[0].get("lighting_sync_enabled"))
        self.assertTrue(inspector.sync_interval_row.isHidden())
        self.assertTrue(inspector.default_button.isHidden())
        inspector.set_device(0, dict(LIGHT, wiz_rgb=False, lighting_sync_enabled=True), {}, primary=False)
        self.assertIsNone(inspector.sync_options())
        self.assertTrue(inspector.sync_row.isHidden())
        self.assertTrue(inspector.sync_interval_row.isHidden())
        self.assertTrue(inspector.default_button.isHidden())
