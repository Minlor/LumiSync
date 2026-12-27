"""WiZ discovery with a simulated broadcast and no traffic outside loopback."""

import asyncio
import socket
import unittest
from functools import partial
from unittest.mock import patch

from pywizlight import wizlight
from pywizlight.models import DiscoveredBulb

from lumisync.drivers import wiz_lan
from tests.test_wiz_lan import IP, MAC, _Bulb


class WizProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_discovery_protocol_on_loopback(self):
        # Exercise the client parser, deduplication and follow-up probes. Keep
        # both sockets local even on a machine with real lights on its LAN.
        loop = asyncio.get_running_loop()
        listener, bulb = await loop.create_datagram_endpoint(_Bulb, local_addr=(IP, 0))
        self.addCleanup(listener.close)
        port = listener.get_extra_info("sockname")[1]
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        sock.bind((IP, 0))
        sock.setblocking(False)
        discovery = wiz_lan.discovery
        find = discovery.find_wizlights

        async def local_search(*, wait_time):
            return await find(wait_time=min(wait_time, 0.35), broadcast_address=IP)

        with (
            patch.object(discovery, "find_wizlights", local_search),
            patch.object(discovery, "PORT", port),
            patch.object(discovery, "create_udp_broadcast_socket", return_value=sock),
            patch.object(wiz_lan, "wizlight", partial(wizlight, port=port)),
        ):
            lights = await asyncio.to_thread(wiz_lan.discover_lights)
        self.assertEqual([light["mac"] for light in lights], [MAC])
        self.assertEqual([request["register"] for request in bulb.registrations], [False])
        self.assertFalse(bulb.writes)
        self.assertFalse(any(bulb.signed))


class WizDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.find = self.enterContext(patch.object(wiz_lan.discovery, "find_wizlights"))
        self.vault = self.enterContext(patch.object(wiz_lan, "vault"))

    async def asyncTearDown(self):
        self.assertFalse(self.vault.mock_calls)

    async def serve_bulb(self):
        loop = asyncio.get_running_loop()
        transport, bulb = await loop.create_datagram_endpoint(_Bulb, local_addr=(IP, 0))
        self.addCleanup(transport.close)
        client = partial(wizlight, port=transport.get_extra_info("sockname")[1])
        self.enterContext(patch.object(wiz_lan, "wizlight", client))
        return bulb

    async def test_only_verified_read_only_descriptors_without_user_fields(self):
        bulb = await self.serve_bulb()
        self.find.return_value = [
            DiscoveredBulb(IP, "aa:bb:cc:dd:ee:ff"),
            DiscoveredBulb(IP, "AA-BB-CC-DD-EE-FF"),
            DiscoveredBulb(IP, "aabbccddeeff"),
        ]
        lights = await asyncio.to_thread(wiz_lan.discover_lights)
        self.find.assert_awaited_once_with(wait_time=2.1)
        self.assertEqual(len(lights), 1)
        light = lights[0]
        self.assertEqual(light["mac"], MAC)
        self.assertEqual(light["device_id"], MAC)
        self.assertEqual(light["ip"], IP)
        self.assertTrue(light["wiz_rgb"] and light["wiz_white"])
        self.assertFalse({"name", "manual", "signing_key", "wiz_key_ref"}.intersection(light))
        self.assertFalse(bulb.writes)
        self.assertTrue(bulb.signed)
        self.assertFalse(any(bulb.signed))

    async def test_ignore_mismatches_nonlights_and_failed_verification(self):
        bulb = await self.serve_bulb()
        self.find.return_value = [DiscoveredBulb(IP, "112233445566")]
        self.assertEqual(await asyncio.to_thread(wiz_lan.discover_lights), [])
        self.find.return_value = [DiscoveredBulb(IP, "aabbccddeeff")]
        bulb.system["moduleName"] = "ESP01_SOCKET_01"
        self.assertEqual(await asyncio.to_thread(wiz_lan.discover_lights), [])
        bulb.silent = True
        with patch.object(wiz_lan, "_CONTROL_TIMEOUT", 0.1):
            self.assertEqual(await asyncio.to_thread(wiz_lan.discover_lights), [])
        self.assertFalse(bulb.writes)

    async def test_no_probes_for_missing_invalid_or_ambiguous_addresses(self):
        with patch.object(wiz_lan, "wizlight") as client:
            self.find.return_value = []
            self.assertEqual(await asyncio.to_thread(wiz_lan.discover_lights), [])
            self.find.return_value = [
                DiscoveredBulb("255.255.255.255", "112233445566"),
                DiscoveredBulb("bad ip", "112233445566"),
                DiscoveredBulb("127.0.0.2", "no MAC"),
                DiscoveredBulb("127.0.0.3", "00:00:00:00:00:00"),
                DiscoveredBulb(IP, "aabbccddeeff"),
                DiscoveredBulb(IP, "112233445566"),
            ]
            self.assertEqual(await asyncio.to_thread(wiz_lan.discover_lights), [])
            client.assert_not_called()

    async def test_concurrency_and_overall_deadline_preserve_good_results(self):
        self.find.return_value = [
            DiscoveredBulb(f"127.0.0.{n}", f"1122334455{n:02x}") for n in range(1, 25)
        ]
        active = maximum = 0

        async def verify(ip, key, timeout, operation):
            nonlocal active, maximum
            self.assertIsNone(key)
            active += 1
            maximum = max(maximum, active)
            try:
                if ip == "127.0.0.2":
                    return {"ip": ip, "mac": "wiz:112233445502"}
                if ip == "127.0.0.3":
                    raise wiz_lan.WizError("Not a bulb")
                await asyncio.sleep(10)
                raise AssertionError("Slow verification was never cancelled")
            finally:
                active -= 1

        with patch.object(wiz_lan, "_request", verify), patch.object(wiz_lan, "_DISCOVERY_TIMEOUT", 0.15):
            lights = await asyncio.wait_for(asyncio.to_thread(wiz_lan.discover_lights), 2.0)
        self.assertEqual(lights, [{"ip": "127.0.0.2", "mac": "wiz:112233445502"}])
        self.assertEqual(active, 0)
        self.assertGreater(maximum, 1)
        self.assertLessEqual(maximum, 8)

    async def test_bind_failure_reports_a_safe_manual_setup_hint(self):
        self.find.side_effect = OSError("raw private reply")
        with self.assertRaisesRegex(wiz_lan.WizError, "add the light by IP") as error:
            await asyncio.to_thread(wiz_lan.discover_lights)
        self.assertNotIn("private", str(error.exception))
