# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 4: the UIM methods beyond uqmi (docs/ubus-api.md, service uim).

uim_read_transparent has no reference in upstream uqmi, so each call is
checked against the reply built from the made-up files in
tests/fixtures/methods/uim.json (served by tests/fake/uim.py) and against
the request TLVs sent. The same command also runs through the uqmi method.
"""

import json
import os
import struct
import subprocess
import time
import unittest

from golden import DEFAULT_FIXTURE, FIXTURES, MODEM, OBJ
from harness import EnvTestCase, wait_for

UIM = 0x0b
READ_TRANSPARENT = 0x20

INVALID_ARGUMENT = 2    # UBUS_STATUS_INVALID_ARGUMENT
UNKNOWN_ERROR = 9       # UBUS_STATUS_UNKNOWN_ERROR

SESSION_GW = 0
SESSION_SLOT1 = 6
SESSION_SLOT2 = 7

with open(os.path.join(FIXTURES, "methods", "uim.json")) as f:
    FILES = json.load(f)["files"]


def file_data(session, path, file_id):
    for e in FILES:
        if (e["session"], e["path"], e["file_id"]) == (session, path, file_id):
            return e["data"], e.get("sw", "9000")
    raise KeyError((session, path, file_id))


def read_tlvs(session, file_id, path):
    """The TLVs of "read transparent" as uqmid has to send them."""
    raw = b"".join(struct.pack("<H", int(path[i:i + 4], 16)) for i in range(0, len(path), 4))
    return [[0x01, bytes([session, 0]).hex()],
            [0x02, (struct.pack("<H", file_id) + bytes([len(raw)]) + raw).hex()],
            [0x03, "00000000"]]


def expected(session, path, file_id):
    data, sw = file_data(session, path, file_id)
    return [["data", data], ["sw1", int(sw[:2], 16)], ["sw2", int(sw[2:], 16)]]


class UimMethods(EnvTestCase):
    def setUp(self):
        super().setUp()
        self.dev = self.env.fake_device("cdc-wdm0", fixtures=[DEFAULT_FIXTURE])
        self.env.start_uqmid()
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": MODEM, "device": self.dev.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.state() in ("poweroff", "failed", "wait_uim"),
                 timeout=15, what="modem settled")
        time.sleep(0.2)
        self.dev.cmd(cmd="fake", service=UIM, files=FILES, strict=True)
        self.dev.cmd(cmd="clear_log")

    def state(self):
        rc, data = self.env.ubus(OBJ, "status")
        return data["state"] if rc == 0 and data else None

    def call(self, method, params=None, timeout=10):
        """(exit code, reply as a list of [name, value] pairs, in order)"""
        cmd = [self.env.ubus_bin, "-s", self.env.sock, "-S", "-t", str(timeout),
               "call", OBJ, method]
        if params is not None:
            cmd.append(json.dumps(params))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        out = r.stdout.strip()
        pairs = lambda p: [list(x) for x in p]
        return r.returncode, json.loads(out, object_pairs_hook=pairs) if out else None

    def sent(self):
        return [e["tlvs"] for e in self.dev.requests(UIM, READ_TRANSPARENT)]

    def read(self, value, path, slot=None):
        params = {"value": value, "uim_file_path": path}
        if slot is not None:
            params["uim_slot"] = slot
        self.dev.cmd(cmd="clear_log")
        return self.call("uim_read_transparent", params)

    # --- reads -----------------------------------------------------------

    def test_read_usim_file(self):
        # no slot: the primary GSM/UMTS provisioning session
        rc, reply = self.read("6f07", "3f007fff")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, expected(SESSION_GW, "3f007fff", "6f07"))
        self.assertEqual(self.sent(), [read_tlvs(SESSION_GW, 0x6f07, "3f007fff")])

    def test_read_card_file_per_slot(self):
        rc, reply = self.read("2fe2", "3f00", "1")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, expected(SESSION_SLOT1, "3f00", "2fe2"))
        self.assertEqual(self.sent(), [read_tlvs(SESSION_SLOT1, 0x2fe2, "3f00")])

        # slot 2, and status words other than 9000 come through
        rc, reply = self.read("2fe2", "3f00", "2")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, expected(SESSION_SLOT2, "3f00", "2fe2"))
        self.assertEqual(reply[1:], [["sw1", 0x62], ["sw2", 0x82]])
        self.assertEqual(self.sent(), [read_tlvs(SESSION_SLOT2, 0x2fe2, "3f00")])

    def test_read_spellings(self):
        # 0x prefix, upper case, short file id: the same request
        for value, path in (("0x6F46", "3F007FFF"), ("6f46", "3f007fff"), ("0x6f46", "3F007fff")):
            rc, reply = self.read(value, path)
            self.assertEqual(rc, 0, value)
            self.assertEqual(reply, expected(SESSION_GW, "3f007fff", "6f46"))
            self.assertEqual(self.sent(), [read_tlvs(SESSION_GW, 0x6f46, "3f007fff")])
        rc, reply = self.read("2", "3f00")
        self.assertEqual(rc, UNKNOWN_ERROR)
        self.assertEqual(self.sent(), [read_tlvs(SESSION_GW, 0x0002, "3f00")])

    def test_read_longest_path(self):
        path = "3f007fff5f3a4f304f314f324f334f34"
        self.dev.cmd(cmd="fake", service=UIM, files=FILES + [
            {"session": 0, "path": path, "file_id": "4f35", "data": "0102"}])
        rc, reply = self.read("4f35", path)
        self.assertEqual(rc, 0)
        self.assertEqual(reply, [["data", "0102"], ["sw1", 0x90], ["sw2", 0]])
        self.assertEqual(self.sent(), [read_tlvs(SESSION_GW, 0x4f35, path)])

    def test_file_not_found(self):
        # a QMI error, not a reply: uqmi's text, nothing more
        rc, reply = self.read("6f08", "3f007fff")
        self.assertEqual(rc, UNKNOWN_ERROR)
        self.assertEqual(reply, [["error", "SIM file not found"]])
        self.assertEqual(len(self.sent()), 1)

        # the same file on another session is another file
        rc, reply = self.read("6f07", "3f007fff", "1")
        self.assertEqual(rc, UNKNOWN_ERROR)
        self.assertEqual(reply, [["error", "SIM file not found"]])

    def test_answer_without_data(self):
        # a modem that answers without the card result and the data
        self.dev.cmd(cmd="fake", service=UIM, files=[], strict=False)
        self.dev.cmd(cmd="respond", service=UIM, message=READ_TRANSPARENT, tlvs=[], replace=True)
        rc, reply = self.read("6f07", "3f007fff")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, [["data", ""]])

        # only the card result
        self.dev.cmd(cmd="respond", service=UIM, message=READ_TRANSPARENT,
                     tlvs=[[0x10, "6300"]], replace=True)
        rc, reply = self.read("6f07", "3f007fff")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, [["data", ""], ["sw1", 0x63], ["sw2", 0]])

    def test_large_files(self):
        big = bytes(range(256)) * 4
        self.dev.cmd(cmd="fake", service=UIM, files=FILES + [
            {"session": 0, "path": "3f00", "file_id": "2f00", "data": big.hex()},
            {"session": 0, "path": "3f00", "file_id": "2f01", "data": (big * 3).hex()}])
        rc, reply = self.read("2f00", "3f00")
        self.assertEqual(rc, 0)
        self.assertEqual(reply[0], ["data", big.hex()])

        # beyond uqmi's parse buffer
        rc, reply = self.read("2f01", "3f00")
        self.assertEqual(rc, UNKNOWN_ERROR)
        self.assertEqual(reply, [["error", "Answer too large"]])

    def test_no_state_between_calls(self):
        # the slot and the path of one call are not kept for the next
        rc, _ = self.read("2fe2", "3f00", "1")
        self.assertEqual(rc, 0)
        rc, reply = self.read("6f07", "3f007fff")
        self.assertEqual(rc, 0)
        self.assertEqual(self.sent(), [read_tlvs(SESSION_GW, 0x6f07, "3f007fff")])
        rc, reply = self.call("uim_read_transparent", {"value": "6f07"})
        self.assertEqual(rc, INVALID_ARGUMENT)
        self.assertEqual(reply, [["error", "UIM file path not set. Use --uim-file-path <path> to set it."]])

    # --- argument errors -------------------------------------------------

    def bad(self, params, text):
        self.dev.cmd(cmd="clear_log")
        rc, reply = self.call("uim_read_transparent", params)
        self.assertEqual(rc, INVALID_ARGUMENT, params)
        self.assertEqual(reply, [["error", text]], params)
        self.assertEqual(self.sent(), [], params)

    def test_bad_file_id(self):
        for value in ("", "xyz", "6f07z", "10000", "0x", "-1", "ffffffffffffffff1"):
            self.bad({"value": value, "uim_file_path": "3f00"}, "Invalid file ID")
        self.bad({"uim_file_path": "3f00"}, "Missing argument 'value'")

    def test_bad_path(self):
        for path in ("", "3f0", "3f007f", "3f00zz00", "3f00 7fff",
                     "3f007fff5f3a4f304f314f324f334f344f35"):
            self.bad({"value": "6f07", "uim_file_path": path}, "Invalid UIM file path")
        self.bad({"value": "6f07"}, "UIM file path not set. Use --uim-file-path <path> to set it.")

    def test_bad_slot(self):
        for slot in ("0", "3", "x"):
            self.bad({"value": "2fe2", "uim_file_path": "3f00", "uim_slot": slot},
                     "Invalid UIM-Slot value. Allowed: [1,2]")

    def test_other_methods_refuse_the_path(self):
        # uim_file_path is an argument of the uim methods only
        rc, _ = self.call("dms_get_imei", {"uim_file_path": "3f00"})
        self.assertEqual(rc, INVALID_ARGUMENT)

    # --- the uqmi method -------------------------------------------------

    def uqmi(self, *args):
        self.dev.cmd(cmd="clear_log")
        rc, reply = self.call("uqmi", {"args": list(args)})
        self.assertEqual(rc, 0)
        return dict(reply)

    def test_uqmi_line(self):
        # options anywhere on the line, as uqmi reads them
        reply = self.uqmi("--uim-read-transparent", "2fe2", "--uim-file-path", "3f00",
                          "--uim-slot", "1")
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["output"], [[["value", expected(SESSION_SLOT1, "3f00", "2fe2")]]])
        self.assertEqual(self.sent(), [read_tlvs(SESSION_SLOT1, 0x2fe2, "3f00")])

        # two reads on one line share the path and the slot
        reply = self.uqmi("--uim-file-path", "3f007fff", "--uim-read-transparent", "6f07",
                          "--uim-read-transparent", "6fad")
        self.assertTrue(reply["ok"])
        self.assertEqual(len(reply["output"]), 2)
        self.assertEqual(self.sent(), [read_tlvs(SESSION_GW, 0x6f07, "3f007fff"),
                                       read_tlvs(SESSION_GW, 0x6fad, "3f007fff")])

    def test_uqmi_line_errors(self):
        reply = self.uqmi("--uim-read-transparent", "6f07")
        self.assertFalse(reply["ok"])
        self.assertEqual(self.sent(), [])

        reply = self.uqmi("--uim-file-path", "3f0", "--uim-read-transparent", "6f07")
        self.assertFalse(reply["ok"])
        self.assertEqual(self.sent(), [])

        # a read that fails stops the line
        reply = self.uqmi("--uim-file-path", "3f007fff", "--uim-read-transparent", "6f08",
                          "--uim-read-transparent", "6f07")
        self.assertFalse(reply["ok"])
        self.assertEqual(len(self.sent()), 1)


if __name__ == "__main__":
    unittest.main()
