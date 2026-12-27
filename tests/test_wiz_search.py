"""The combined Find devices flow with simulated WiZ replies and no network I/O."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from lumisync.drivers import wiz_lan
from lumisync.gui.controllers import device_controller as gui


def light(number, address=None):
    identity = f"wiz:{number:012x}"
    return {"transport": "wiz", "type": "wiz", "mac": identity, "device_id": identity,
            "model": "WiZ A60", "ip": f"192.0.2.{address or number}", "wiz_rgb": True}


class WizSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with patch.object(gui.devices, "get_data", return_value={"devices": []}), \
                patch.object(gui.tuya_presence, "subscribe"):
            self.controller = controller = gui.DeviceController()
        self.addCleanup(controller.shutdown)
        self.discover = self.enterContext(patch.object(wiz_lan, "discover_lights", return_value=[]))
        self.enterContext(patch.object(controller, "_local_network_available", return_value=True))
        self.enterContext(patch.object(controller, "_start_lan_discovery", return_value=True))
        self.enterContext(patch.object(controller, "_start_ble_scan", return_value=True))
        self.enterContext(patch.object(controller, "_scan_tuya_lan", return_value=[]))
        self.accounts = self.enterContext(patch.object(controller, "get_accounts", return_value=[]))
        self.refresh = self.enterContext(patch.object(controller, "refresh_device_states"))
        self.enterContext(patch.object(controller._store, "save"))
        self.write = self.enterContext(patch.object(controller._store, "write"))
        self.finished = []
        controller.device_search_finished.connect(self.finished.append)

    def start(self, *, fail=False):
        def enqueue(action, done):
            if action is self.controller._scan_wiz_lan:
                if fail:
                    raise RuntimeError("pool unavailable")
                self.wiz_done = done
            elif action is self.controller._scan_tuya_lan:
                done([], None)
            else:
                self.account_done = done

        with patch.object(gui, "start_task", side_effect=enqueue):
            self.controller.find_devices()
            self.controller.find_devices()
        self.controller._on_discovery_finished([], 0, 0)

    def test_merge_updates_address_and_counts_once_without_losing_other_results(self):
        controller = self.controller
        saved = dict(light(1), name="Desk", manual=True, wiz_key_ref="wiz-local/000000000001",
                     lighting_sync_enabled=True, lighting_sync_interval="4hz")
        controller.devices = [light(2), saved]
        controller.selected_device_index = 1
        self.accounts.return_value = [{"id": "account", "provider": "govee_account"}]
        self.start()
        self.wiz_done([light(1, 4), light(3), light(3)], None)
        self.assertEqual(controller.devices[1].to_dict(), dict(saved, ip="192.0.2.4"))
        self.assertEqual(controller.devices[2].name, "WiZ light 0003")
        self.assertEqual(controller.selected_device_index, 1)
        self.assertEqual(controller.devices[0].mac, light(2)["mac"])
        self.write.assert_called_once()
        self.assertFalse(self.finished)
        controller._on_ble_scan_finished([{"likely": True, "ble_address": "AA:BB:CC:DD:EE:FF"}])
        self.assertFalse(self.finished)
        with patch.object(controller, "import_account_devices", return_value=True):
            self.account_done([], None)
        self.assertEqual(len(self.finished), 1)
        self.assertEqual(self.finished[0]["wiz"], {"found": 2, "available": True, "error": None})
        self.assertEqual(self.finished[0]["new_devices"], 2)  # One panel, one new light.
        self.assertEqual(self.finished[0]["accounts"]["refreshed"], 1)
        self.refresh.assert_called_once()
        self.assertFalse(controller._combined_search_active)

    def test_late_results_respect_manual_changes_busy_outputs_and_absent_lights(self):
        controller = self.controller
        controller.devices = [light(1), light(2), light(3), light(4)]
        self.start()
        controller.devices = [light(1), light(2, 12), light(3), light(5, 15)]
        controller.device_states[controller._device_key(controller.devices[2])] = {"active_output": "Busy"}
        controller._on_ble_scan_finished([])
        self.wiz_done([light(1), light(2), light(3, 13), light(4), light(5)], None)
        self.write.assert_not_called()
        self.assertEqual([d.ip for d in controller.devices], ["192.0.2.1", "192.0.2.12", "192.0.2.3", "192.0.2.15"])
        self.assertEqual(self.finished[0]["wiz"]["found"], 5)

    def test_fresh_capabilities_replace_even_default_white_limits(self):
        self.controller.devices = [dict(light(1), wiz_white=True, color_temp_min=2200, color_temp_max=6200)]
        self.start()
        self.wiz_done([dict(light(1), wiz_white=True, color_temp_min=2700, color_temp_max=6500)], None)
        device = self.controller.devices[0]
        self.assertEqual((device.color_temp_min, device.color_temp_max), (2700, 6500))

    def test_wiz_sync_options_require_idle_device_and_never_send_commands(self):
        controller = self.controller
        controller.devices = [light(1)]
        with patch.object(gui.pool, "refresh") as refresh, patch.object(wiz_lan, "wizlight") as client:
            self.assertTrue(controller.set_lighting_sync_enabled_at(0, True))
            controller.mark_sync_active("music", controller.devices)
            self.assertFalse(controller.set_lighting_sync_enabled_at(0, False))
            self.assertFalse(controller.set_lighting_sync_interval_at(0, "4hz"))
            controller.clear_sync_activity()
            self.assertTrue(controller.set_lighting_sync_interval_at(0, "4hz"))
            self.assertEqual(controller.get_capabilities_at(0).max_update_hz, 4)
            self.assertTrue(controller.set_lighting_sync_enabled_at(0, False))
            self.assertFalse(controller.get_capabilities_at(0).supports_streaming)
            refresh.assert_not_called()
            client.assert_not_called()

    def test_partial_and_failed_search_never_erase_devices_or_block_completion(self):
        self.controller.devices = [light(1)]
        self.start()
        self.controller._on_ble_scan_finished([])
        self.wiz_done([None, {}, light(2)], "untrusted task error")
        self.assertEqual(self.finished[0]["wiz"]["found"], 1)
        self.assertNotIn("untrusted", self.finished[0]["wiz"]["error"])
        self.assertEqual(self.finished[0]["new_devices"], 1)
        self.start(fail=True)
        self.controller._on_ble_scan_finished([])
        self.assertFalse(self.finished[1]["wiz"]["available"])
        self.assertEqual(self.finished[1]["new_devices"], 0)
        self.assertEqual(len(self.controller.devices), 2)
        self.write.assert_called_once()

    def test_probe_error_and_failed_save_finish_without_publishing_unstored_lights(self):
        self.discover.side_effect = wiz_lan.WizError("Check WiZ network access.")
        self.start()
        self.wiz_done(self.controller._scan_wiz_lan(), None)
        self.controller._on_ble_scan_finished([])
        self.assertEqual(self.finished[0]["wiz"]["error"], "Check WiZ network access.")
        self.start()
        self.write.side_effect = OSError()
        self.controller._on_ble_scan_finished([])
        self.wiz_done([light(1)], None)
        self.assertIn("save", self.finished[1]["wiz"]["error"])
        self.assertEqual(self.finished[1]["new_devices"], 0)
        self.assertFalse(self.controller.devices)

    def test_background_search_delivers_verified_devices_on_gui_thread(self):
        threads = []
        self.discover.side_effect = lambda: (threads.append(QThread.currentThread()), [light(1)])[1]
        self.write.side_effect = lambda updates: threads.append(QThread.currentThread())
        self.controller.find_devices()
        self.controller._on_discovery_finished([], 0, 0)
        self.controller._on_ble_scan_finished([])
        for _ in range(200):
            if self.finished:
                break
            QTest.qWait(10)
        self.assertEqual(len(self.finished), 1)
        self.assertNotEqual(threads[0], self.app.thread())
        self.assertEqual(threads[1], self.app.thread())
        self.assertEqual(self.finished[0]["new_devices"], 1)

    def test_shutdown_ignores_pending_results(self):
        self.start()
        self.controller._on_ble_scan_finished([])
        self.controller.shutdown()
        self.wiz_done([light(1)], None)
        self.assertFalse(self.controller.devices)
        self.write.assert_not_called()
        self.refresh.assert_not_called()
