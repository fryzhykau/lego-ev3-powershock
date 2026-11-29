"""Driving straight from the controller: finding its address, and the controls file for the brick."""
import unittest

import ev3_brick as b
import mapping

PAD = "AA:BB:CC:DD:EE:FF"


class AddressTest(unittest.TestCase):
    def test_tidies_the_ways_people_write_it(self):
        for s in ("AA:BB:CC:DD:EE:FF", "aa-bb-cc-dd-ee-ff", "AABBCCDDEEFF", " aa:bb:cc:dd:ee:ff "):
            self.assertEqual(b.controller_address(s), PAD)

    def test_refuses_anything_else(self):
        for s in (None, "", "AA:BB:CC:DD:EE", "AA:BB:CC:DD:EE:FG", "xAABBCCDDEEFF", "AA:BB:CC:DD:EE:FF; reboot", 42):
            self.assertIsNone(b.controller_address(s))

    def test_finds_only_dualshocks_among_windows_devices(self):
        ids = [
            r"BTHENUM\DEV_AABBCCDDEEFF\7&1234ABCD&1&BLUETOOTHDEVICE_AABBCCDDEEFF",
            r"BTHENUM\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&09CC\7&1234ABCD&1&AABBCCDDEEFF_C00000000",
            # the same controller again, and Sony headphones, which share the vendor id
            r"BTHENUM\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&09CC\7&1234ABCD&1&AABBCCDDEEFF_C00000000",
            r"BTHENUM\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&0E63\7&1234ABCD&1&000000000000_C00000000",
            r"HID\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&09CC\8&14DC6C7A&0&0000",
        ]
        self.assertEqual(b.paired_controllers(ids), [PAD])


class StatusTest(unittest.TestCase):
    def test_reads_the_brick_status_line(self):
        r = b.parse_direct_status("connected\tController connected. Press Options to switch motors on.\nrunning\n")
        self.assertEqual((r["running"], r["state"]), (True, "connected"))
        self.assertIn("Options", r["detail"])

    def test_no_process_means_stopped_whatever_the_old_file_says(self):
        self.assertEqual(b.parse_direct_status("driving\tMotors on.\n")["state"], "stopped")
        self.assertEqual(b.parse_direct_status("")["state"], "stopped")

    def test_running_but_no_line_yet(self):
        self.assertEqual(b.parse_direct_status("running\n")["state"], "starting")
        self.assertEqual(b.parse_direct_status("<b>odd</b>\tx\nrunning\n")["state"], "starting")


class TelemetryTest(unittest.TestCase):
    T = "T 7.9 0.2 0.0 A=125:7h B=125:7h C=126:126 D=125:8h 1=126:126 2=126:126 3=126:126 4=122:33 mB=10:0:0:-"

    def test_the_controller_state_comes_with_the_status(self):
        t = b.parse_telemetry(self.T + " w=-61 ds=driving")
        self.assertEqual((t["direct"], t["wifi"], t["motors"]["B"]["tacho"]), ("driving", -61, 10))
        self.assertNotIn("directErr", t)
        t = b.parse_telemetry(self.T + " ds=waiting:112")
        self.assertEqual((t["direct"], t["directErr"]), ("waiting", 112))

    def test_unknown_states_and_the_receiver_are_not_direct(self):
        self.assertNotIn("direct", b.parse_telemetry(self.T + " ds=flying"))
        self.assertNotIn("direct", b.parse_telemetry(self.T))
        self.assertNotIn("directErr", b.parse_telemetry(self.T + " ds=waiting:x1"))


class ConfigTest(unittest.TestCase):
    def test_car_controls(self):
        m = mapping.validate(dict(mapping.CAR, sticks=mapping.STICKS))
        lines = b.direct_config(m, PAD, {"D": 12.4, "B": None}).splitlines()
        self.assertEqual(lines[0], f"controller {PAD}")
        self.assertIn("drive RY LX 100", lines)
        self.assertIn("speed 60 R2", lines)
        self.assertIn("port A off", lines)
        self.assertIn("port B speed RY 0 100 0.8", lines)
        self.assertIn("port D position LX 0 45 60 0.3", lines)
        self.assertIn("centre D 12", lines)
        self.assertFalse(any(l.startswith("centre B") for l in lines))

    def test_followers_and_sticks(self):
        m = mapping.validate({"sticks": {"deadzone": 12, "curve": 40, "offset": {"lx": 0.05}, "span": {"lx": [-0.9, 0.95]}},
                              "ports": {"B": {"mode": "drive", "side": "left", "smooth": 0.25},
                                        "C": {"mode": "follow", "leader": "B", "invert": True}}})
        lines = b.direct_config(m, PAD).splitlines()
        self.assertIn("sticks 12 40", lines)
        self.assertIn("stick lx 0.05 -0.9 0.95", lines)
        self.assertIn("port B drive left 0 100 0.25", lines)
        self.assertIn("port C follow B 1", lines)

    def test_refuses_a_bad_address(self):
        with self.assertRaises(b.BrickError):
            b.direct_config(mapping.default(), "AA:BB:CC:DD:EE:FF\nport A speed RY 0 100 0")


if __name__ == "__main__":
    unittest.main()
