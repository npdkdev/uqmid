# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the UIM commands of uqmi, through uqmid.

Every uqmi command of the UIM service is run twice: by upstream uqmi on
the reference fake device and by uqmid (the uqmi method and the
per-command method), and the output, exit code, stderr and the QMI requests
sent must be the same.

The normal answers are in tests/fixtures/golden/uim.json. A test that needs
another answer (a modem error, another card) replaces it on both devices
with answer(). The card status TLV is built by card_status() below, so
that the card states read as what they are. All values are made up.
"""

import struct
import unittest

from golden import GoldenTestCase, OBJ, requests

UIM = 0x0b

VERIFY_PIN = 0x26
GET_CARD_STATUS = 0x2f
POWER_OFF_SIM = 0x30
POWER_ON_SIM = 0x31
SEND_APDU = 0x3b
LOGICAL_CHANNEL = 0x3f
OPEN_LOGICAL_CHANNEL = 0x42

# QMI errors (common/qmi-errors.h)
ERR_INTERNAL = 3
ERR_INCORRECT_PIN = 12
ERR_NO_EFFECT = 26
ERR_PIN_BLOCKED = 35
ERR_INVALID_ARGUMENT = 48
ERR_DEVICE_NOT_READY = 52
ERR_SIM_FILE_NOT_FOUND = 80

# QmiUimCardState
CARD_ABSENT, CARD_PRESENT, CARD_ERROR = 0, 1, 2
# QmiUimPinState
PIN_NOT_INITIALIZED, PIN_NOT_VERIFIED, PIN_VERIFIED, PIN_DISABLED, PIN_BLOCKED, \
    PIN_PERM_BLOCKED = range(6)
# QmiUimCardApplicationType
APP_UNKNOWN, APP_SIM, APP_USIM = 0, 1, 2
# QmiUimCardApplicationState
APP_STATE_UNKNOWN, APP_STATE_DETECTED, APP_STATE_PIN_REQUIRED, APP_STATE_PUK_REQUIRED, \
    APP_STATE_PERSO, APP_STATE_PIN1_BLOCKED, APP_STATE_ILLEGAL, APP_STATE_READY = range(8)

# a made-up application identifier (proprietary RID F0...)
AID = "f0010203040506070809"


def app(type=APP_USIM, state=APP_STATE_READY, upin_replaces_pin1=False,
        pin1=(PIN_VERIFIED, 3, 10), pin2=(PIN_NOT_VERIFIED, 3, 10), aid=AID):
    """One application of a card (Element V2 of "UIM Card Status")."""
    aid = bytes.fromhex(aid)
    return (struct.pack("<BBBBBB", type, state, 0, 0, 0, 0) + bytes([len(aid)]) + aid +
            struct.pack("<B", int(upin_replaces_pin1)) +
            struct.pack("<BBB", *pin1) + struct.pack("<BBB", *pin2))


def card(state=CARD_PRESENT, upin=(PIN_NOT_INITIALIZED, 0, 0), error=0, apps=(None,)):
    """One card; apps defaults to one ready USIM."""
    apps = [app() if a is None else a for a in apps]
    return struct.pack("<BBBBBB", state, upin[0], upin[1], upin[2], error, len(apps)) + \
        b"".join(apps)


def card_status(*cards):
    """The "Card Status" TLV (0x10) of "get card status"."""
    cards = cards or (card(),)
    return (struct.pack("<HHHHB", 0, 0xffff, 0xffff, 0xffff, len(cards)) +
            b"".join(cards)).hex()


class Uim(GoldenTestCase):
    fixtures = ["uim.json"]

    def answer(self, message, result=0, error=0, tlvs=()):
        """Replace the answer to a UIM message on both devices."""
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="respond", service=UIM, message=message, result=result,
                    error=error, tlvs=[list(t) for t in tlvs], replace=True)

    def cards(self, *cards):
        self.answer(GET_CARD_STATUS, tlvs=[[0x10, card_status(*cards)]])

    def sim_state(self):
        """Compare --uim-get-sim-state both ways; return the method reply."""
        self.golden("--uim-get-sim-state")
        rc, reply = self.golden_method("uim_get_sim_state")
        self.assertEqual(rc, 0)
        return reply

    # --- get card status ----------------------------------------------

    def test_get_sim_state_default(self):
        reply = self.sim_state()
        self.assertEqual(reply, {
            "card_slot": 1,
            "card_application_state": "ready",
            "pin1_status": "verified",
            "pin1_verify_tries": 3,
            "pin1_unlock_tries": 10,
            "pin2_status": "verified",
            "pin2_verify_tries": 3,
            "pin2_unlock_tries": 10,
        })
        self.assertEqual(len(self.dev.requests(UIM, GET_CARD_STATUS)), 1)

    def test_get_sim_state_pin_and_puk(self):
        self.cards(card(apps=[app(state=APP_STATE_PIN_REQUIRED, pin1=(PIN_NOT_VERIFIED, 2, 10))]))
        reply = self.sim_state()
        self.assertEqual(reply["card_application_state"], "pin-required")
        self.assertEqual(reply["pin1_status"], "not_verified")
        self.assertEqual(reply["pin1_verify_tries"], 2)

        self.cards(card(apps=[app(state=APP_STATE_PUK_REQUIRED, pin1=(PIN_BLOCKED, 0, 7))]))
        reply = self.sim_state()
        self.assertEqual(reply["card_application_state"], "puk-required")
        self.assertEqual(reply["pin1_status"], "blocked")
        self.assertEqual(reply["pin1_unlock_tries"], 7)

        self.cards(card(apps=[app(state=APP_STATE_PIN1_BLOCKED, pin1=(PIN_PERM_BLOCKED, 0, 0))]))
        reply = self.sim_state()
        self.assertEqual(reply["card_application_state"], "pin1-blocked")
        self.assertEqual(reply["pin1_status"], "permanently_blocked")

    def test_get_sim_state_application_states(self):
        names = {
            APP_STATE_UNKNOWN: "unknown",
            APP_STATE_DETECTED: "detected",
            APP_STATE_PERSO: "check-personalization-state",
            APP_STATE_ILLEGAL: "illegal",
            # out of range: uqmi maps it to "unknown"
            8: "unknown",
            0xff: "unknown",
        }
        for state, name in names.items():
            self.cards(card(apps=[app(state=state)]))
            self.assertEqual(self.sim_state()["card_application_state"], name)

    def test_get_sim_state_pin_states(self):
        for pin1, name in ((PIN_NOT_INITIALIZED, "not_initialized"),
                           (PIN_DISABLED, "disabled"),
                           (9, "Unknown")):
            self.cards(card(apps=[app(pin1=(pin1, 1, 2), pin2=(pin1, 4, 5))]))
            reply = self.sim_state()
            self.assertEqual(reply["pin1_status"], name)
            self.assertEqual(reply["pin2_status"], name)
            self.assertEqual(reply["pin2_unlock_tries"], 5)

    def test_get_sim_state_upin(self):
        # UPIN replaces PIN1: PIN1 comes from the card's UPIN
        self.cards(card(upin=(PIN_NOT_VERIFIED, 1, 9),
                        apps=[app(upin_replaces_pin1=True, state=APP_STATE_PIN_REQUIRED)]))
        reply = self.sim_state()
        self.assertEqual(reply["pin1_verify_tries"], 1)
        self.assertEqual(reply["pin1_unlock_tries"], 9)

    def test_get_sim_state_no_application(self):
        # no application, or only one of unknown type: no PIN2 fields
        self.cards(card(upin=(PIN_DISABLED, 3, 10), apps=[]))
        reply = self.sim_state()
        self.assertEqual(reply["card_application_state"], "unknown")
        self.assertNotIn("pin2_status", reply)

        self.cards(card(upin=(PIN_DISABLED, 3, 10), apps=[app(type=APP_UNKNOWN)]))
        reply = self.sim_state()
        self.assertNotIn("pin2_status", reply)

        # the first known application counts
        self.cards(card(apps=[app(type=APP_UNKNOWN, state=APP_STATE_ILLEGAL),
                              app(type=APP_SIM, state=APP_STATE_DETECTED),
                              app(state=APP_STATE_READY)]))
        self.assertEqual(self.sim_state()["card_application_state"], "detected")

    def test_get_sim_state_slots(self):
        # first card absent: the second one is reported, as slot 2
        self.cards(card(state=CARD_ABSENT, apps=[]), card())
        self.assertEqual(self.sim_state()["card_slot"], 2)

        # no card present: an empty object
        self.cards(card(state=CARD_ABSENT, apps=[]), card(state=CARD_ERROR, error=1, apps=[]))
        self.assertEqual(self.sim_state(), {})

        # no card at all, and no card status TLV
        self.answer(GET_CARD_STATUS, tlvs=[[0x10, struct.pack("<HHHHB", 0, 0, 0, 0, 0).hex()]])
        self.assertEqual(self.sim_state(), {})
        self.answer(GET_CARD_STATUS)
        self.assertEqual(self.sim_state(), {})

    def test_get_sim_state_with_fake_sim(self):
        # the fake device's own SIM (phase 1): card status from its state
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="sim_lock", pin="2468", puk="13572468", state="pin_required")
        reply = self.sim_state()
        self.assertEqual(reply["card_application_state"], "pin-required")
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="sim_card", state="absent")
        self.assertEqual(self.sim_state(), {})

    def test_get_sim_state_error(self):
        self.answer(GET_CARD_STATUS, result=1, error=ERR_DEVICE_NOT_READY)
        self.golden("--uim-get-sim-state")
        rc, reply = self.golden_method("uim_get_sim_state")
        self.assertNotEqual(rc, 0)
        self.assertEqual(reply, {"error": "Device not ready"})

    # --- verify PIN ------------------------------------------------------

    def test_verify_pin(self):
        for opt, method in (("--uim-verify-pin1", "uim_verify_pin1"),
                            ("--uim-verify-pin2", "uim_verify_pin2")):
            self.golden(opt, "1234")
            rc, reply = self.golden_method(method, {"value": "1234"})
            self.assertEqual((rc, reply), (0, None))
        # the PIN id and the PIN go in TLV 0x02, the session (card slot 1) in 0x01
        req = self.dev.requests(UIM, VERIFY_PIN)[-1]
        self.assertIn([2, "020431323334"], req["tlvs"])

    def test_verify_pin_values(self):
        # uqmi does not check the PIN: an empty, a long and a non-digit PIN
        # go to the modem as they are
        for pin in ("", "12345678", "abcd", "0" * 64):
            self.golden("--uim-verify-pin1", pin)
            self.golden_method("uim_verify_pin1", {"value": pin})

    def test_verify_pin_slot(self):
        # uqmi always verifies on the card in slot 1: --uim-slot is not used
        self.golden("--uim-slot", "2", "--uim-verify-pin1", "1234")
        self.golden_method("uim_verify_pin2", {"value": "1234", "uim_slot": "2"})
        sessions = {bytes.fromhex(t[1])[0] for r in self.dev.requests(UIM, VERIFY_PIN)
                    for t in r["tlvs"] if t[0] == 1}
        self.assertEqual(len(sessions), 1)

    def test_verify_pin_too_long(self):
        # the PIN length is one byte; what uqmi sends for a longer PIN is
        # what uqmid sends
        self.golden("--uim-verify-pin1", "9" * 255)
        self.golden_method("uim_verify_pin1", {"value": "8" * 256})

    def test_verify_pin_errors(self):
        for error in (ERR_INCORRECT_PIN, ERR_PIN_BLOCKED, ERR_INTERNAL):
            self.answer(VERIFY_PIN, result=1, error=error, tlvs=[[0x10, "0205"]])
            self.golden("--uim-verify-pin1", "0000")
            rc, _ = self.golden_method("uim_verify_pin2", {"value": "0000"})
            self.assertNotEqual(rc, 0)

    def test_verify_pin_fake_sim(self):
        # the fake SIM counts the tries: wrong, then right
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="sim_lock", pin="2468", puk="13572468", state="pin_required")
        self.golden("--uim-verify-pin1", "1111")
        _, reply = self.golden_method("uim_verify_pin1", {"value": "1111"})
        self.assertEqual(reply, {"error": "Incorrect PIN"})
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 1)
        self.golden("--uim-verify-pin1", "2468")
        self.golden_method("uim_get_sim_state")
        self.golden_method("uim_verify_pin1", {"value": "2468"})
        self.assertEqual(self.dev.cmd(cmd="sim")["state"], "ready")

    def test_verify_pin_missing_value(self):
        rc, reply = self.env.ubus(OBJ, "uim_verify_pin1", {})
        self.assertEqual((rc, reply), (2, {"error": "Missing argument 'value'"}))
        self.assertEqual(self.dev.requests(UIM, VERIFY_PIN), [])

    # --- power off / on --------------------------------------------------

    def test_power(self):
        for opt, method, message in (("--uim-power-off", "uim_power_off", POWER_OFF_SIM),
                                     ("--uim-power-on", "uim_power_on", POWER_ON_SIM)):
            for slot in ("1", "2"):
                self.golden("--uim-slot", slot, opt)
                rc, reply = self.golden_method(method, {"uim_slot": slot})
                self.assertEqual((rc, reply), (0, None))
                req = self.dev.requests(UIM, message)[-1]
                self.assertEqual(req["tlvs"], [[1, "%02x" % int(slot)]])

    def test_power_cycle(self):
        # what netifd's qmi.sh does: off and on in one uqmi call
        self.golden("--uim-slot", "1", "--uim-power-off", "--uim-power-on")
        # the last --uim-slot counts for both commands
        self.golden("--uim-slot", "2", "--uim-power-off", "--uim-slot", "1", "--uim-power-on")
        self.assertEqual([r[2] for r in requests(self.dev)], [[[1, "01"]], [[1, "01"]]])

    def test_power_with_fake_sim(self):
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="sim_card", state="ready")
        self.golden("--uim-slot", "1", "--uim-power-off")
        self.golden("--uim-get-sim-state")
        self.golden_method("uim_power_on", {"uim_slot": "1"})
        self.golden("--uim-get-sim-state")
        self.assertEqual(self.dev.cmd(cmd="sim")["power_cycles"], 1)

    def test_power_without_slot(self):
        for opt, method in (("--uim-power-off", "uim_power_off"),
                            ("--uim-power-on", "uim_power_on")):
            reply = self.golden(opt)
            self.assertFalse(reply["ok"])
            rc, reply = self.golden_method(method)
            self.assertEqual(reply, {"error": "UIM-Slot not set. Use --uim-slot <slot> to set it."})
            self.assertEqual(requests(self.dev), [])
            # uqmi applies the options before any command, wherever they
            # stand on the command line
            self.golden(opt, "--uim-slot", "1")
            self.assertEqual(len(requests(self.dev)), 1)

    def test_invalid_slot(self):
        for slot in ("0", "3", "x", "1x", "", "-1", "4294967296"):
            self.golden("--uim-slot", slot, "--uim-power-off")
            rc, reply = self.golden_method("uim_power_off", {"uim_slot": slot})
            self.assertEqual((rc, reply), (2, {"error": "Invalid UIM-Slot value. Allowed: [1,2]"}))
        self.golden("--uim-slot", "9")
        self.assertEqual(self.dev.requests(UIM, POWER_OFF_SIM), [])
        # uqmi reads the slot with strtoul into an int: 2^32 + 1 is slot 1
        self.golden("--uim-slot", "4294967297", "--uim-power-off")
        rc, _ = self.golden_method("uim_power_off", {"uim_slot": "4294967297"})
        self.assertEqual(rc, 0)
        self.assertEqual(self.dev.requests(UIM, POWER_OFF_SIM)[-1]["tlvs"], [[1, "01"]])

    def test_power_errors(self):
        for message, opt, method in ((POWER_OFF_SIM, "--uim-power-off", "uim_power_off"),
                                     (POWER_ON_SIM, "--uim-power-on", "uim_power_on")):
            for error in (ERR_NO_EFFECT, ERR_INTERNAL):
                self.answer(message, result=1, error=error)
                self.golden("--uim-slot", "1", opt)
                rc, _ = self.golden_method(method, {"uim_slot": "1"})
                self.assertNotEqual(rc, 0)
        # power off fails: uqmi stops there, power on is not sent
        self.golden("--uim-slot", "1", "--uim-power-off", "--uim-power-on")
        self.assertEqual(self.dev.requests(UIM, POWER_ON_SIM), [])

    # --- logical channels ------------------------------------------------

    def test_open_logical_channel(self):
        for aid in (AID, AID.upper(), "f0", "f0" * 16):
            self.golden("--uim-slot", "1", "--uim-channel-open", aid)
            rc, reply = self.golden_method("uim_open_logical_channel",
                                           {"value": aid, "uim_slot": "2"})
            self.assertEqual((rc, reply), (0, {"channel_id": 2, "sw1": 0x90, "sw2": 0}))
        req = self.dev.requests(UIM, OPEN_LOGICAL_CHANNEL)[-1]
        self.assertEqual(req["tlvs"], [[1, "02"], [0x10, "10" + "f0" * 16]])

    def test_open_logical_channel_answers(self):
        # no channel and card result: zeros, as in uqmi
        self.answer(OPEN_LOGICAL_CHANNEL)
        _, reply = self.golden_method("uim_open_logical_channel", {"value": AID, "uim_slot": "1"})
        self.assertEqual(reply, {"channel_id": 0, "sw1": 0, "sw2": 0})
        # the card refuses the AID
        self.answer(OPEN_LOGICAL_CHANNEL, result=1, error=ERR_SIM_FILE_NOT_FOUND,
                    tlvs=[[0x11, "6a82"]])
        self.golden("--uim-slot", "1", "--uim-channel-open", AID)
        rc, _ = self.golden_method("uim_open_logical_channel", {"value": AID, "uim_slot": "1"})
        self.assertNotEqual(rc, 0)

    def test_open_logical_channel_invalid(self):
        # odd length, too long (17 bytes), not hex, empty
        for aid in ("f01", "f0" * 17, "zz", "f0g0"):
            self.golden("--uim-slot", "1", "--uim-channel-open", aid)
            rc, reply = self.golden_method("uim_open_logical_channel",
                                           {"value": aid, "uim_slot": "1"})
            self.assertEqual((rc, reply), (2, {"error": "Invalid AID argument"}))
        self.golden("--uim-channel-open", AID)
        rc, reply = self.golden_method("uim_open_logical_channel", {"value": AID})
        self.assertEqual((rc, reply), (2, {"error": "UIM-Slot not set"}))
        self.assertEqual(self.dev.requests(UIM, OPEN_LOGICAL_CHANNEL), [])

    def test_open_logical_channel_empty_aid(self):
        self.golden("--uim-slot", "1", "--uim-channel-open", "")
        self.golden_method("uim_open_logical_channel", {"value": "", "uim_slot": "1"})
        # uqmi sends it as an empty AID
        self.assertIn([0x10, "00"], self.dev.requests(UIM, OPEN_LOGICAL_CHANNEL)[-1]["tlvs"])

    def test_close_logical_channel(self):
        for ch in ("1", "2", "3", "4"):
            self.golden("--uim-slot", "1", "--uim-channel-id", ch, "--uim-channel-close")
            rc, reply = self.golden_method("uim_close_logical_channel",
                                           {"uim_slot": "2", "uim_channel_id": ch})
            self.assertEqual((rc, reply), (0, None))
            req = self.dev.requests(UIM, LOGICAL_CHANNEL)[-1]
            self.assertEqual(req["tlvs"], [[1, "02"], [0x11, "%02x" % int(ch)]])

    def test_close_logical_channel_invalid(self):
        self.golden("--uim-channel-id", "1", "--uim-channel-close")
        rc, reply = self.golden_method("uim_close_logical_channel", {"uim_channel_id": "1"})
        self.assertEqual(reply, {"error": "UIM-Slot not set. Use --uim-slot <slot> to set it."})

        self.golden("--uim-slot", "1", "--uim-channel-close")
        rc, reply = self.golden_method("uim_close_logical_channel", {"uim_slot": "1"})
        self.assertEqual(reply, {"error": "Invalid channel-id set."})

        for ch in ("0", "5", "x", "", "2a"):
            self.golden("--uim-slot", "1", "--uim-channel-id", ch, "--uim-channel-close")
            rc, reply = self.golden_method("uim_close_logical_channel",
                                           {"uim_slot": "1", "uim_channel_id": ch})
            self.assertEqual((rc, reply), (2, {"error": "Invalid Channel-ID value. Allowed: [1,2,3,4]"}))
        self.assertEqual(self.dev.requests(UIM, LOGICAL_CHANNEL), [])

    def test_close_logical_channel_error(self):
        self.answer(LOGICAL_CHANNEL, result=1, error=ERR_INVALID_ARGUMENT)
        self.golden("--uim-slot", "1", "--uim-channel-id", "3", "--uim-channel-close")
        rc, _ = self.golden_method("uim_close_logical_channel",
                                   {"uim_slot": "1", "uim_channel_id": "3"})
        self.assertNotEqual(rc, 0)

    def test_channel_session(self):
        # open, send on the channel, close: one uqmi call
        self.golden("--uim-slot", "1", "--uim-channel-open", AID,
                    "--uim-channel-id", "2", "--uim-apdu-send", "00a40004023f00",
                    "--uim-channel-close")

    # --- APDU ------------------------------------------------------------

    def test_send_apdu(self):
        apdu = "00b0000010"
        self.golden("--uim-slot", "1", "--uim-apdu-send", apdu)
        rc, reply = self.golden_method("uim_send_apdu", {"value": apdu, "uim_slot": "1"})
        self.assertEqual((rc, reply), (0, {"response": "0102030405069000"}))
        # without a channel id uqmi sends channel 255 (its default of -1)
        req = self.dev.requests(UIM, SEND_APDU)[-1]
        self.assertEqual(req["tlvs"], [[1, "01"], [2, "050000b0000010"], [0x10, "ff"]])

        self.golden("--uim-slot", "2", "--uim-channel-id", "4", "--uim-apdu-send", apdu.upper())
        self.golden_method("uim_send_apdu", {"value": apdu.upper(), "uim_slot": "2",
                                             "uim_channel_id": "4"})
        req = self.dev.requests(UIM, SEND_APDU)[-1]
        self.assertEqual(req["tlvs"], [[1, "02"], [2, "050000b0000010"], [0x10, "04"]])

    def test_send_apdu_sizes(self):
        # the largest APDU uqmi takes (1024 bytes, length prefix 16 bits)
        for apdu in ("00", "a5" * 255, "5a" * 256, "a5" * 1024):
            self.golden("--uim-slot", "1", "--uim-apdu-send", apdu)
            self.golden_method("uim_send_apdu", {"value": apdu, "uim_slot": "1"})

    def test_send_apdu_answers(self):
        for tlvs, expect in (([[0x10, "0300009000"]], "009000"),
                             ([[0x10, "0000"]], ""),
                             ([], ""),
                             ([[0x10, "0001" + "ab" * 256]], "ab" * 256)):
            self.answer(SEND_APDU, tlvs=tlvs)
            self.golden("--uim-slot", "1", "--uim-apdu-send", "00b0000010")
            _, reply = self.golden_method("uim_send_apdu", {"value": "00b0000010", "uim_slot": "1"})
            self.assertEqual(reply, {"response": expect})
        self.answer(SEND_APDU, result=1, error=ERR_INTERNAL)
        self.golden("--uim-slot", "1", "--uim-apdu-send", "00b0000010")
        rc, _ = self.golden_method("uim_send_apdu", {"value": "00b0000010", "uim_slot": "1"})
        self.assertNotEqual(rc, 0)

    def test_send_apdu_invalid(self):
        for apdu in ("0", "a5" * 1025, "xx", "00b00 00010"):
            self.golden("--uim-slot", "1", "--uim-apdu-send", apdu)
            rc, reply = self.golden_method("uim_send_apdu", {"value": apdu, "uim_slot": "1"})
            self.assertEqual((rc, reply), (2, {"error": "Invalid APDU argument"}))
        self.golden("--uim-apdu-send", "00")
        rc, reply = self.golden_method("uim_send_apdu", {"value": "00"})
        self.assertEqual(reply, {"error": "UIM-Slot not set. Use --uim-slot <slot> to set it."})
        self.golden("--uim-slot", "1", "--uim-channel-id", "7", "--uim-apdu-send", "00")
        self.assertEqual(self.dev.requests(UIM, SEND_APDU), [])

    def test_send_apdu_empty(self):
        self.golden("--uim-slot", "1", "--uim-apdu-send", "")
        self.golden_method("uim_send_apdu", {"value": "", "uim_slot": "1"})
        self.assertIn([2, "0000"], self.dev.requests(UIM, SEND_APDU)[-1]["tlvs"])

    # --- options -------------------------------------------------------

    def test_options_do_not_leak(self):
        # slot and channel id are reset between calls, as in a new uqmi process
        self.golden("--uim-slot", "2", "--uim-channel-id", "3", "--uim-channel-close")
        self.golden("--uim-channel-close")
        self.golden("--uim-apdu-send", "00")
        self.golden("--uim-slot", "1", "--uim-apdu-send", "00")
        self.golden_method("uim_power_on", {"uim_slot": "2"})
        self.golden_method("uim_power_on")
        self.golden_method("uim_close_logical_channel", {"uim_slot": "1", "uim_channel_id": "2"})
        self.golden_method("uim_close_logical_channel", {"uim_slot": "1"})
        # the last APDU went to channel 255 again
        self.golden_method("uim_send_apdu", {"value": "00", "uim_slot": "1"})
        req = self.dev.requests(UIM, SEND_APDU)[-1]
        self.assertIn([0x10, "ff"], req["tlvs"])

    def test_wrong_argument_type(self):
        rc, reply = self.env.ubus(OBJ, "uim_power_off", {"uim_slot": 1})
        self.assertEqual(rc, 2)
        rc, reply = self.env.ubus(OBJ, "uim_power_off", {"pin": "1234", "uim_slot": "1"})
        self.assertEqual(rc, 2)
        self.assertEqual(self.dev.requests(UIM, POWER_OFF_SIM), [])

    def test_not_supported(self):
        # a modem without these UIM messages
        for message in (VERIFY_PIN, POWER_OFF_SIM, SEND_APDU):
            self.answer(message, result=1, error=0x5e)
        self.golden("--uim-verify-pin1", "1234")
        rc, reply = self.golden_method("uim_verify_pin1", {"value": "1234"})
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))
        self.golden("--uim-slot", "1", "--uim-power-off")
        self.golden("--uim-slot", "1", "--uim-apdu-send", "00")


if __name__ == "__main__":
    unittest.main()
