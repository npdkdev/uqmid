# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the DMS commands of uqmi, through uqmid.

Every test compares upstream uqmi with uqmid on two fake devices loaded
with the same fixtures (tests/golden.py). The PIN requests are answered by
tests/fake/dms.py, which keeps the PIN state, so both devices go through
the same states. All values are made up.
"""

import unittest

from golden import GoldenTestCase, OBJ

DMS = 0x02

GET_CAPABILITIES = 0x0020
GET_MSISDN = 0x0024
GET_IDS = 0x0025
SET_PIN_PROTECTION = 0x0027
VERIFY_PIN = 0x0028
GET_OPERATING_MODE = 0x002d
SET_OPERATING_MODE = 0x002e
GET_ICCID = 0x003c
GET_IMSI = 0x0043
RESET = 0x0000
SET_FCC_AUTHENTICATION = 0x555f

# QMI errors
INTERNAL = 3  # uqmi prints "Invalid arguments given" for it
NOT_PROVISIONED = 16
UIM_UNINITIALIZED = 37
DEVICE_NOT_READY = 52

INVALID_ARGUMENT = 2  # ubus status

MODES = ("online", "low_power", "factory_test", "offline", "reset",
         "shutting_down", "persistent_low_power", "mode_only_low_power")


def text(s):
    return s.encode().hex()


def caps(tx=50000000, rx=150000000, data=3, sim=2, radios=(4, 5, 8, 10)):
    return (tx.to_bytes(4, "little") + rx.to_bytes(4, "little")
            + bytes([data, sim, len(radios)]) + bytes(radios)).hex()


class Dms(GoldenTestCase):
    fixtures = ["dms.json"]

    def both(self, **req):
        """A control command to both fake devices."""
        for dev in (self.ref_dev, self.dev):
            dev.cmd(**req)

    def reply(self, message, tlvs=(), result=0, error=0):
        """Replace the fixture answer to a DMS message on both devices."""
        self.both(cmd="respond", service=DMS, message=message, tlvs=list(tlvs),
                  result=result, error=error, replace=True)

    def pins(self, **req):
        self.both(cmd="fake", service=DMS, **req)

    def pin_state(self):
        ref = self.ref_dev.cmd(cmd="fake", service=DMS)
        got = self.dev.cmd(cmd="fake", service=DMS)
        self.assertEqual(got, ref, "PIN state differs")
        return got

    def refused(self, method, params, error):
        """A uqmid-only refusal (no golden compare): nothing is sent."""
        self.clear()
        rc, reply = self.env.ubus(OBJ, method, params)
        self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": error}))
        self.assertEqual([e for e in self.dev.log() if e["service"] == DMS], [])

    # --- capabilities ------------------------------------------------------
    def test_get_capabilities(self):
        reply = self.golden("--get-capabilities")
        self.assertEqual(reply["output"][0]["value"]["networks"], ["gsm", "umts", "lte", "5gnr"])
        _, reply = self.golden_method("dms_get_capabilities")
        self.assertEqual(reply["sim"], "supported")
        self.assertEqual(reply["data_service"], "simultaneous_cs_ps")

    def test_get_capabilities_variants(self):
        for data in range(5):
            self.reply(GET_CAPABILITIES, [[1, caps(data=data, sim=1, radios=(1, 2))]])
            self.golden("--get-capabilities")
            self.golden_method("dms_get_capabilities")
        # unknown data service and SIM capability are left out
        self.reply(GET_CAPABILITIES, [[1, caps(tx=0xffffffff, data=7, sim=0, radios=())]])
        self.golden("--get-capabilities")
        _, reply = self.golden_method("dms_get_capabilities")
        self.assertNotIn("data_service", reply)
        self.assertNotIn("sim", reply)
        self.assertEqual(reply["networks"], [])
        # radio interfaces past the end of uqmi's table are "unknown"
        self.reply(GET_CAPABILITIES, [[1, caps(radios=(8, 11, 200))]])
        self.golden_method("dms_get_capabilities")
        # no info TLV at all
        self.reply(GET_CAPABILITIES)
        self.golden("--get-capabilities")
        self.golden_method("dms_get_capabilities")

    def test_get_capabilities_radio_gaps(self):
        # radio interface numbers uqmi's table has no name for (0, 3, 6,
        # 7, 9 = TDS): upstream uqmi passes NULL to blobmsg_add_string and
        # crashes; uqmid prints "unknown", as for numbers past the table
        self.reply(GET_CAPABILITIES, [[1, caps(radios=(0, 3, 6, 7, 9, 8))]])
        rc, _, _ = self.run_ref("--get-capabilities")
        self.assertLess(rc, 0, "upstream uqmi no longer crashes here")
        rc, reply = self.env.ubus(OBJ, "dms_get_capabilities")
        self.assertEqual(rc, 0)
        self.assertEqual(reply["networks"], ["unknown"] * 5 + ["lte"])
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--get-capabilities"]})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["output"][0]["value"]["networks"], ["unknown"] * 5 + ["lte"])

    def test_get_capabilities_error(self):
        self.reply(GET_CAPABILITIES, result=1, error=INTERNAL)
        self.golden("--get-capabilities")
        rc, reply = self.golden_method("dms_get_capabilities")
        self.assertEqual((rc, reply), (9, {"error": "Invalid arguments given"}))

    # --- ids -----------------------------------------------------------------
    def test_get_ids(self):
        for option, method in (("--get-imei", "dms_get_imei"),
                               ("--get-imsi", "dms_get_imsi"),
                               ("--get-iccid", "dms_get_iccid"),
                               ("--get-msisdn", "dms_get_msisdn")):
            reply = self.golden(option)
            self.assertEqual(len(reply["output"]), 1, option)
            _, reply = self.golden_method(method)
            self.assertIsInstance(reply["value"], str)

    def test_get_ids_missing(self):
        # a success without the TLV prints nothing
        self.reply(GET_IDS, [[0x10, text("80000000")]])
        self.reply(GET_IMSI)
        self.reply(GET_ICCID)
        self.reply(GET_MSISDN)
        for option, method in (("--get-imei", "dms_get_imei"),
                               ("--get-imsi", "dms_get_imsi"),
                               ("--get-iccid", "dms_get_iccid"),
                               ("--get-msisdn", "dms_get_msisdn")):
            reply = self.golden(option)
            self.assertEqual(reply["output"], [], option)
            rc, reply = self.golden_method(method)
            self.assertEqual((rc, reply), (0, None), method)

    def test_get_ids_errors(self):
        self.reply(GET_IDS, result=1, error=DEVICE_NOT_READY)
        self.reply(GET_IMSI, result=1, error=UIM_UNINITIALIZED)
        self.reply(GET_ICCID, result=1, error=UIM_UNINITIALIZED)
        self.reply(GET_MSISDN, result=1, error=NOT_PROVISIONED)
        for option, method in (("--get-imei", "dms_get_imei"),
                               ("--get-imsi", "dms_get_imsi"),
                               ("--get-iccid", "dms_get_iccid"),
                               ("--get-msisdn", "dms_get_msisdn")):
            self.golden(option)
            rc, reply = self.golden_method(method)
            self.assertEqual(rc, 9, method)
        self.assertEqual(reply, {"error": "Not provisioned"})

    # --- PIN status and verify -----------------------------------------------
    def test_get_pin_status(self):
        reply = self.golden("--get-pin-status")
        _, reply = self.golden_method("dms_get_pin_status")
        self.assertEqual(reply, {
            "pin1_status": "not_verified", "pin1_verify_tries": 3, "pin1_unblock_tries": 10,
            "pin2_status": "not_verified", "pin2_verify_tries": 3, "pin2_unblock_tries": 10,
        })
        # every status, and numbers uqmi has no name for
        for status in range(10):
            self.pins(pin1={"status": status}, pin2={"status": 9 - status})
            self.golden("--get-pin-status")
            self.golden_method("dms_get_pin_status")

    def test_get_pin_status_partial(self):
        self.pins(enabled=False)
        self.reply(0x002b, [[0x11, "020305"]])
        _, reply = self.golden_method("dms_get_pin_status")
        self.assertEqual(reply, {"pin1_status": "verified", "pin1_verify_tries": 3,
                                 "pin1_unblock_tries": 5})
        self.reply(0x002b, [[0x12, "040009"]])
        self.golden("--get-pin-status")
        self.reply(0x002b)
        _, reply = self.golden_method("dms_get_pin_status")
        self.assertEqual(reply, {})
        self.reply(0x002b, result=1, error=UIM_UNINITIALIZED)
        self.golden("--get-pin-status")
        rc, reply = self.golden_method("dms_get_pin_status")
        self.assertEqual((rc, reply), (9, {"error": "UIM uninitialized"}))

    def test_verify_pin1(self):
        self.golden("--verify-pin1", "0000")
        rc, reply = self.golden_method("dms_verify_pin1", {"value": "0000"})
        self.assertEqual((rc, reply), (9, {"error": "Incorrect PIN"}))
        self.assertEqual(self.pin_state()["pin1"]["verify"], 1)
        rc, reply = self.golden_method("dms_verify_pin1", {"value": "1234"})
        self.assertEqual((rc, reply), (0, None))
        self.golden("--verify-pin1", "1234", "--get-pin-status")
        self.assertEqual(self.pin_state()["pin1"]["status"], 2)

    def test_verify_pin2(self):
        self.golden("--verify-pin2", "5678")
        self.golden_method("dms_verify_pin2", {"value": "1234"})
        self.golden_method("dms_verify_pin2", {"value": "5678"})
        self.assertEqual(self.pin_state()["pin2"]["status"], 2)

    def test_verify_blocked(self):
        for _ in range(3):
            self.golden("--verify-pin1", "9999")
        self.assertEqual(self.pin_state()["pin1"]["status"], 4)
        rc, reply = self.golden_method("dms_verify_pin1", {"value": "1234"})
        self.assertEqual((rc, reply), (9, {"error": "PIN blocked"}))
        self.pins(pin1={"status": 5})
        self.golden("--verify-pin1", "1234")
        rc, reply = self.golden_method("dms_verify_pin1", {"value": "1234"})
        self.assertEqual(rc, 9)
        self.golden("--get-pin-status")

    def test_verify_pin_values(self):
        # what uqmi sends as it is: empty, letters, the longest a TLV holds
        for pin in ("", "abcd", "12345678", "9" * 255):
            self.golden("--verify-pin1", pin)
            self.golden_method("dms_verify_pin2", {"value": pin})
        rc, reply = self.env.ubus(OBJ, "dms_verify_pin1", {})
        self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Missing argument 'value'"}))

    # --- PIN protection --------------------------------------------------------
    def test_set_pin1_protection(self):
        self.golden("--pin", "1234", "--set-pin1-protection", "disabled")
        self.assertEqual(self.pin_state()["pin1"]["status"], 3)
        # already disabled: "No effect"
        rc, reply = self.golden_method("dms_set_pin1_protection", {"pin": "1234", "value": "disabled"})
        self.assertEqual((rc, reply), (9, {"error": "No effect"}))
        self.golden_method("dms_set_pin1_protection", {"pin": "1234", "value": "ENABLED"})
        self.assertEqual(self.pin_state()["pin1"]["status"], 2)
        self.golden_method("dms_set_pin1_protection", {"pin": "4321", "value": "Disabled"})
        self.golden("--get-pin-status")

    def test_set_pin2_protection(self):
        self.golden("--pin", "5678", "--set-pin2-protection", "disabled")
        self.golden_method("dms_set_pin2_protection", {"pin": "5678", "value": "enabled"})
        self.golden_method("dms_set_pin2_protection", {"pin": "0000", "value": "disabled"})
        self.assertEqual(self.pin_state()["pin2"]["verify"], 2)

    def test_set_pin_protection_arguments(self):
        for option in ("--set-pin1-protection", "--set-pin2-protection"):
            # no --pin, --pin after the command, a value uqmi does not know
            self.golden(option, "disabled")
            self.golden(option, "disabled", "--pin", "1234")
            self.golden("--pin", "1234", option, "off")
            self.golden("--pin", "1234", option, "")
        rc, reply = self.golden_method("dms_set_pin1_protection", {"value": "disabled"})
        self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Missing argument"}))
        rc, reply = self.golden_method("dms_set_pin2_protection", {"pin": "5678", "value": "on"})
        self.assertEqual((rc, reply),
                         (INVALID_ARGUMENT, {"error": "Invalid value (valid: disabled, enabled)"}))
        self.assertEqual([e for e in self.dev.log() if e["message"] == SET_PIN_PROTECTION], [])

    # --- change and unblock -----------------------------------------------------
    def test_change_pin1(self):
        self.golden("--pin", "1234", "--new-pin", "2468", "--change-pin1")
        self.assertEqual(self.pin_state()["pin1"]["pin"], "2468")
        rc, reply = self.golden_method("dms_change_pin1", {"pin": "1234", "new_pin": "1111"})
        self.assertEqual((rc, reply), (9, {"error": "Incorrect PIN"}))
        self.golden_method("dms_change_pin1", {"pin": "2468", "new_pin": "1234"})
        self.assertEqual(self.pin_state()["pin1"]["pin"], "1234")

    def test_change_pin2(self):
        self.golden("--pin", "5678", "--new-pin", "1357", "--change-pin2")
        self.golden_method("dms_change_pin2", {"pin": "1357", "new_pin": "5678"})
        self.assertEqual(self.pin_state()["pin2"]["pin"], "5678")
        # PIN2 protection off: the modem has nothing to change
        self.golden("--pin", "5678", "--set-pin2-protection", "disabled")
        self.golden_method("dms_change_pin2", {"pin": "5678", "new_pin": "1111"})

    def test_change_pin_arguments(self):
        for option in ("--change-pin1", "--change-pin2"):
            self.golden(option)
            self.golden("--pin", "1234", option)
            self.golden("--new-pin", "1234", option)
            self.golden(option, "--pin", "1234", "--new-pin", "4321")
        for method in ("dms_change_pin1", "dms_change_pin2"):
            for params in ({}, {"pin": "1234"}, {"new_pin": "1234"}):
                rc, reply = self.golden_method(method, params)
                self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Missing argument"}))

    def test_unblock_pin1(self):
        for _ in range(3):
            self.golden("--verify-pin1", "0000")
        self.golden("--puk", "11111111", "--new-pin", "4444", "--unblock-pin1")
        self.assertEqual(self.pin_state()["pin1"]["unblock"], 9)
        rc, reply = self.golden_method("dms_unblock_pin1", {"puk": "12345678", "new_pin": "4444"})
        self.assertEqual((rc, reply), (0, None))
        state = self.pin_state()["pin1"]
        self.assertEqual((state["pin"], state["status"]), ("4444", 2))
        self.golden("--get-pin-status")

    def test_unblock_pin2(self):
        self.pins(pin2={"status": 4, "verify": 0, "unblock": 1})
        rc, reply = self.golden_method("dms_unblock_pin2", {"puk": "00000000", "new_pin": "1111"})
        self.assertEqual((rc, reply), (9, {"error": "Incorrect PIN"}))
        self.assertEqual(self.pin_state()["pin2"]["status"], 5)
        rc, reply = self.golden_method("dms_unblock_pin2", {"puk": "87654321", "new_pin": "1111"})
        self.assertEqual((rc, reply), (9, {"error": "PIN always blocked"}))
        self.golden("--puk", "87654321", "--new-pin", "1111", "--unblock-pin2")

    def test_unblock_pin_arguments(self):
        for option in ("--unblock-pin1", "--unblock-pin2"):
            self.golden(option)
            self.golden("--puk", "12345678", option)
            self.golden("--new-pin", "1234", option)
            # --pin is not the PUK
            self.golden("--pin", "12345678", "--new-pin", "1234", option)
        for method in ("dms_unblock_pin1", "dms_unblock_pin2"):
            for params in ({}, {"puk": "12345678"}, {"new_pin": "1234"},
                           {"pin": "12345678", "new_pin": "1234"}):
                rc, reply = self.golden_method(method, params)
                self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Missing argument"}))

    def test_options_do_not_leak(self):
        # option values are reset between calls, as in a new uqmi process
        self.golden("--pin", "1234", "--new-pin", "1234", "--puk", "12345678", "--get-pin-status")
        self.golden("--change-pin1")
        self.golden("--unblock-pin1")
        self.golden("--set-pin1-protection", "disabled")
        self.golden_method("dms_set_pin1_protection", {"pin": "1234", "value": "disabled"})
        rc, reply = self.golden_method("dms_set_pin1_protection", {"value": "enabled"})
        self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Missing argument"}))

    def test_too_long(self):
        # a TLV string takes at most 255 bytes: longer, upstream uqmi sends
        # a broken length byte, and past the message buffer it aborts. uqmid
        # refuses the value and sends nothing.
        long = "1" * 256
        self.refused("dms_verify_pin1", {"value": long}, "Invalid argument")
        self.refused("dms_verify_pin2", {"value": "2" * 3000}, "Invalid argument")
        self.refused("dms_set_pin1_protection", {"pin": long, "value": "disabled"}, "Invalid argument")
        self.refused("dms_change_pin2", {"pin": "5678", "new_pin": long}, "Invalid argument")
        self.refused("dms_unblock_pin1", {"puk": long, "new_pin": "1234"}, "Invalid argument")
        self.refused("dms_unblock_pin2", {"puk": "87654321", "new_pin": long}, "Invalid argument")
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--verify-pin1", long]})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["output"], [{"value": "Invalid argument"}])
        # uqmid is still there
        self.golden_method("dms_get_pin_status")

    # --- operating mode, reset, FCC ----------------------------------------------
    def test_get_operating_mode(self):
        _, reply = self.golden_method("dms_get_operating_mode")
        self.assertEqual(reply, {"value": "low_power"})
        for mode in list(range(8)) + [8, 0xff]:
            self.reply(GET_OPERATING_MODE, [[1, "%02x" % mode]])
            self.golden("--get-device-operating-mode")
            self.golden_method("dms_get_operating_mode")
        self.reply(GET_OPERATING_MODE, result=1, error=INTERNAL)
        self.golden("--get-device-operating-mode")
        rc, _ = self.golden_method("dms_get_operating_mode")
        self.assertEqual(rc, 9)

    def test_set_operating_mode(self):
        for mode in MODES:
            self.golden("--set-device-operating-mode", mode, "--get-device-operating-mode")
            self.golden_method("dms_set_operating_mode", {"value": mode})
            _, reply = self.golden_method("dms_get_operating_mode")
        self.assertEqual(reply, {"value": "mode_only_low_power"})
        # same mode again: the modem says "No effect"
        rc, reply = self.golden_method("dms_set_operating_mode", {"value": "mode_only_low_power"})
        self.assertEqual((rc, reply), (9, {"error": "No effect"}))
        self.golden_method("dms_set_operating_mode", {"value": "low_power"})

    def test_set_operating_mode_invalid(self):
        for value in ("ONLINE", "unknown", "", "1"):
            self.golden("--set-device-operating-mode", value)
            rc, reply = self.golden_method("dms_set_operating_mode", {"value": value})
            self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Invalid argument"}))
        self.assertEqual(self.dev.requests(DMS, SET_OPERATING_MODE), [])

    def test_set_operating_mode_error(self):
        self.reply(SET_OPERATING_MODE, result=1, error=DEVICE_NOT_READY)
        self.golden("--set-device-operating-mode", "online")
        rc, reply = self.golden_method("dms_set_operating_mode", {"value": "offline"})
        self.assertEqual((rc, reply), (9, {"error": "Device not ready"}))

    def test_reset_and_fcc_auth(self):
        self.golden("--reset-dms")
        rc, reply = self.golden_method("dms_reset")
        self.assertEqual((rc, reply), (0, None))
        self.golden("--fcc-auth")
        rc, reply = self.golden_method("dms_set_fcc_authentication")
        self.assertEqual((rc, reply), (0, None))
        self.reply(RESET, result=1, error=INTERNAL)
        self.reply(SET_FCC_AUTHENTICATION, result=1, error=INTERNAL)
        self.golden("--reset-dms")
        self.golden("--fcc-auth")
        rc, reply = self.golden_method("dms_reset")
        self.assertEqual((rc, reply), (9, {"error": "Invalid arguments given"}))
        rc, reply = self.golden_method("dms_set_fcc_authentication")
        self.assertEqual((rc, reply), (9, {"error": "Invalid arguments given"}))

    def test_several_commands(self):
        # one uqmi call with several DMS commands, as scripts do
        self.golden("--get-imei", "--get-imsi", "--get-iccid", "--get-msisdn",
                    "--get-device-operating-mode", "--get-capabilities")
        self.golden("--verify-pin1", "1234", "--get-pin-status")
        # the first failing command stops the run
        self.golden("--verify-pin2", "0000", "--get-imei")


if __name__ == "__main__":
    unittest.main()
