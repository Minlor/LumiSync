"""Disposable examples for documentation; never connect to physical devices."""

from lumisync.accounts.tuya import normalize_devices


def example_devices():
    relay = {"switch_1": {"type": "bool", "dp_id": 1}}
    meters = {code: {"dp_id": dp, "values": {"unit": unit, "scale": scale}}
              for code, dp, unit, scale in (("cur_power", 19, "W", 1),
                                           ("cur_voltage", 20, "V", 1),
                                           ("cur_current", 18, "mA", 0),
                                           ("add_ele", 17, "kWh", 3))}
    plugs = []
    for index, name in enumerate(("Example boiler plug", "Example PC plug", "Example smart plug")):
        plug = normalize_devices({"id": f"example-plug-{index}", "category": "cz", "name": name},
                                 relay, status_functions=meters)[0]
        plug.update(account_id="example-lsc", vendor_account="lsc")
        plugs.append(plug)
    switch = normalize_devices({"id": "example-switch", "category": "kg", "name": "Example wall switch"}, relay)[0]
    switch.update(transport="tuya", ip="192.0.2.2", local_transport="tuya")
    return [
        {"mac": "example-strip", "name": "Example LED strip", "model": "H619C", "sku": "H619C",
         "transport": "lan", "ip": "192.0.2.1"},
        {"mac": "example-matrix", "name": "Example matrix", "transport": "ble",
         "ble_address": "AA:BB:CC:DD:EE:FF", "matrix_size": "32x32"},
        switch, *plugs,
    ]


def example_pc_devices():
    """PC lighting as each driver's discover() would describe it (built offline)."""
    from lumisync.drivers import asus_laptop, gigabyte_fusion, logitech_hidpp, lorgar_keyboard

    identity = gigabyte_fusion.ControllerIdentity(
        product=gigabyte_fusion.PRODUCT_RGB_FUSION2, device_number=0, strip_detect=0, firmware="1.0.10.0",
        led_count_codes=(0, 0, 0), support_flags=0, product_string="IT5702-GIGABYTE V1.0.10.0",
        spare_calibration=bytes(4), strip0_calibration=bytes(4), strip1_calibration=bytes(4),
        mainboard_calibration=bytes(4), chip_id=0x57020100, spare_calibration_2=bytes(4),
    )
    return [
        gigabyte_fusion.descriptor_for(0x048D, 0x5702, identity, "X570 AORUS ELITE"),
        logitech_hidpp.descriptor_for(0x046D, 0xC08B),
        lorgar_keyboard.descriptor_for(0x320F, 0x5075),
        asus_laptop.descriptor_for("TUF Gaming A15 FA506NCR"),
    ]


def example_accounts():
    return [{"id": "example-" + brand, "provider": brand + "_account",
             "label": "Example · demo@example.test", "country_iso": "PL"}
            for brand in ("govee", "tuya", "lsc")]


def example_history(month):
    daily = (2.85, 3.10, 2.95, 3.40, 3.05, 3.65, 3.20, 3.30)
    return {"month": month, "total_kwh": sum(daily), "reported_days": len(daily), "expected_days": len(daily),
            "days": [{"date": f"{month}-{index:02d}", "energy_kwh": value}
                     for index, value in enumerate(daily, 1)]}
