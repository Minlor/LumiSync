"""Run the real pywizlight client against a loopback-only WiZ bulb."""

import asyncio
import json
import unittest
from functools import partial
from unittest.mock import patch

from pywizlight import wizlight

from lumisync.device import as_device
from lumisync.drivers import registry, wiz_lan
from lumisync.utils.colors import kelvin_to_rgb

IP = "127.0.0.1"
KEY = "0123456789abcdef" * 2
MAC = "wiz:aabbccddeeff"


class _Bulb(asyncio.DatagramProtocol):
    def __init__(self):
        self.system = {"moduleName": "ESP01_SHRGB1C_31", "mac": "AA:BB:CC:DD:EE:FF"}
        self.model = {"cctRange": [2200, 2700, 6500, 6500], "minDimLevel": 7}
        self.state = {"mac": "aabbccddeeff", "state": False, "dimming": 42}
        self.writes = []
        self.registrations = []
        self.signed = []
        self.ack = {"success": True}
        self.silent = False
        self.drop_ack = False

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, sender):
        if self.silent:
            return
        request = json.loads(data)
        method = request["method"]
        self.signed.append("hmac" in request)
        if method == "registration":
            self.registrations.append(request["params"])
            result = {"mac": self.state["mac"]}
        elif method == "setPilot":
            params = request["params"]
            self.writes.append(params)
            if self.ack.get("success"):
                if "r" in params:
                    self.state.pop("temp", None)
                self.state.update(params)
            result = self.ack
            if self.drop_ack:
                return
        else:
            result = {
                "getSystemConfig": self.system, "getModelConfig": self.model, "getPilot": self.state,
            }[method]
        self.transport.sendto(json.dumps({"method": method, "result": result}).encode(), sender)


class WizControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        loop = asyncio.get_running_loop()
        transport, self.bulb = await loop.create_datagram_endpoint(_Bulb, local_addr=(IP, 0))
        self.addCleanup(transport.close)
        port = transport.get_extra_info("sockname")[1]
        self.enterContext(patch.object(wiz_lan, "wizlight", partial(wizlight, port=port)))
        self.vault = self.enterContext(patch.object(wiz_lan, "vault"))

    async def test_rgb_light_read_only_enrollment_and_controls(self):
        light = await asyncio.to_thread(wiz_lan.probe_light, IP)
        self.assertEqual(self.bulb.writes, [])
        self.assertFalse(any(self.bulb.signed))
        self.assertEqual((light["mac"], light["device_id"]), (MAC, MAC))
        self.assertEqual(light["model"], self.bulb.system["moduleName"])
        self.assertNotIn("name", light)
        self.assertNotIn("manual", light)
        self.assertTrue(registry.is_supported_device(light))
        adapter = registry.create_adapter(as_device(light))
        assert isinstance(adapter, wiz_lan.WizLightAdapter)
        cap = adapter.capabilities
        self.assertTrue(cap.supports_white and cap.supports_color)
        self.assertEqual((cap.color_temp_min, cap.color_temp_max), (2200, 6500))
        self.assertFalse(cap.supports_segments or cap.supports_streaming)
        self.assertEqual(cap.segment_count, 1)
        with self.assertRaises(wiz_lan.WizError):
            adapter.set_segments([(1, 2, 3)])
        status = await asyncio.to_thread(adapter.query_status)
        self.assertEqual(status, {"online": True, "power_on": False, "brightness": 42})
        await asyncio.to_thread(adapter.set_power, True)
        self.assertEqual(self.bulb.writes[-1], {"state": True})
        for level, expected in ((50, 50), (1, 7), (130, 100)):
            await asyncio.to_thread(adapter.set_brightness, level)
            self.assertEqual(self.bulb.state["dimming"], expected)
        await asyncio.to_thread(adapter.set_color_temperature, 1700)
        self.assertEqual(self.bulb.state["temp"], 2200)
        await asyncio.to_thread(adapter.set_color_temperature, 3700)
        status = await asyncio.to_thread(adapter.query_status)
        self.assertEqual(status["color_temp"], 3700)
        self.assertEqual(status["color"], kelvin_to_rgb(3700))
        for rgb in ((255, 0, 0), (230, 120, 74), (255, 255, 255), (0, 0, 0)):
            await asyncio.to_thread(adapter.set_color, *rgb)
            status = await asyncio.to_thread(adapter.query_status)
            self.assertEqual(status["color"], rgb)
            self.assertEqual(status["color_temp"], 0)
            self.assertEqual(self.bulb.state["w"], 0)
            self.assertEqual(self.bulb.state["c"], 0)
        await asyncio.to_thread(adapter.set_power, False)
        self.assertFalse(self.bulb.state["state"])
        self.vault.get.assert_not_called()

    async def test_only_controls_the_model_supports(self):
        for module, white in (("ESP01_SHTW1C_31", True), ("ESP01_SHDW1C_31", False)):
            self.bulb.system["moduleName"] = module
            light = await asyncio.to_thread(wiz_lan.probe_light, IP)
            adapter = registry.create_adapter(as_device(light).to_dict())
            self.assertEqual(adapter.capabilities.supports_white, white)
            self.assertFalse(adapter.capabilities.supports_color)
            with self.assertRaises(wiz_lan.WizError):
                adapter.set_color(255, 0, 0)
            if not white:
                with self.assertRaises(wiz_lan.WizError):
                    adapter.set_color_temperature(3000)
        self.bulb.system["moduleName"] = "ESP01_SOCKET_01"
        with self.assertRaisesRegex(wiz_lan.WizError, "dimmable"):
            await asyncio.to_thread(wiz_lan.probe_light, IP)
        self.assertFalse(self.bulb.writes)

    async def test_refuse_no_identity_mismatch_and_reassigned_address(self):
        light = await asyncio.to_thread(wiz_lan.probe_light, IP)
        self.bulb.state["mac"] = "112233445566"
        with self.assertRaisesRegex(wiz_lan.WizError, "identity"):
            await asyncio.to_thread(wiz_lan.probe_light, IP)
        with self.assertRaisesRegex(wiz_lan.WizError, "Another WiZ"):
            await asyncio.to_thread(registry.create_adapter(light).set_power, True)
        del self.bulb.state["mac"]
        del self.bulb.system["mac"]
        with self.assertRaisesRegex(wiz_lan.WizError, "MAC"):
            await asyncio.to_thread(wiz_lan.probe_light, IP)
        self.assertFalse(self.bulb.writes)

    async def test_refusals_and_silent_bulbs_never_report_success(self):
        light = await asyncio.to_thread(wiz_lan.probe_light, IP)
        adapter = registry.create_adapter(light)
        for reply in ({"success": False}, {}):
            self.bulb.ack = reply
            with self.assertRaisesRegex(wiz_lan.WizError, "not confirmed"):
                await asyncio.to_thread(adapter.set_power, True)
        self.bulb.silent = True
        with patch.object(wiz_lan, "_CONTROL_TIMEOUT", 0.1):
            with self.assertRaisesRegex(wiz_lan.WizError, "did not respond"):
                await asyncio.wait_for(asyncio.to_thread(adapter.set_power, True), 2)
        self.bulb.silent = False
        self.bulb.ack = {"success": True}
        await asyncio.to_thread(adapter.set_power, False)
        self.assertFalse(self.bulb.state["state"])

    async def test_verified_controls_use_only_the_bulbs_own_vault_reference(self):
        light = await asyncio.to_thread(wiz_lan.probe_light, IP, signing_key=KEY)
        self.assertNotIn("wiz_key_ref", light)
        self.vault.put_or_keep.assert_not_called()
        self.vault.put_or_keep.return_value = False
        self.assertFalse(wiz_lan.store_key(light, KEY))
        reference = "wiz-local/aabbccddeeff"
        self.vault.put_or_keep.assert_called_once_with(reference, {"signing_key": KEY})
        self.assertEqual(light["wiz_key_ref"], reference)
        self.assertNotIn(KEY, json.dumps(as_device(light).to_dict()))
        self.vault.get.return_value = {"signing_key": KEY}
        adapter = registry.create_adapter(light)
        await asyncio.to_thread(adapter.set_power, True)
        self.assertTrue(all(self.bulb.signed))
        self.vault.get.assert_called_once_with(reference)
        self.vault.get.return_value = {}
        with self.assertRaisesRegex(wiz_lan.WizError, "unavailable"):
            await asyncio.to_thread(adapter.set_power, False)
        wiz_lan.forget_key(light)
        self.vault.delete.assert_called_once_with(reference)


class WizSafetyTests(unittest.TestCase):
    def test_bad_addresses_or_keys_never_open_a_socket(self):
        with patch.object(wiz_lan, "wizlight") as client:
            for ip in ("", "0.0.0.0", "::1", "224.1.1.1", "255.255.255.255", "example.org"):
                with self.assertRaises(wiz_lan.WizError):
                    wiz_lan.probe_light(ip)
            for key in (KEY[:-1], KEY + "zz", "z" * 32):
                with self.assertRaises(wiz_lan.WizError) as error:
                    wiz_lan.probe_light(IP, signing_key=key)
                self.assertNotIn(key, str(error.exception))
            client.assert_not_called()

    def test_no_key_lookup_during_capability_checks_or_with_forged_reference(self):
        with patch.object(wiz_lan, "vault") as vault, patch.object(wiz_lan, "wizlight") as client:
            for selector in ({"transport": "wiz"}, {"type": "wiz"}):
                device = {**selector, "mac": MAC, "device_id": MAC, "ip": IP, "wiz_key_ref": "account/unrelated"}
                self.assertFalse(registry.is_govee_lan(device))
                self.assertFalse(registry.capabilities_for_device(device).supports_streaming)
                with self.assertRaises(wiz_lan.WizError):
                    registry.create_adapter(device).query_status()
                wiz_lan.forget_key(device)
            vault.get.assert_not_called()
            vault.delete.assert_not_called()
            client.assert_not_called()

    def test_external_error_text_never_reaches_the_ui(self):
        with patch.object(wiz_lan, "wizlight", side_effect=RuntimeError(KEY)):
            with self.assertRaisesRegex(wiz_lan.WizError, "integration key") as error:
                wiz_lan.probe_light(IP, signing_key=KEY)
            self.assertNotIn(KEY, str(error.exception))
