# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 4: the DMS methods beyond uqmi (docs/ubus-api.md, "Methods beyond
uqmi" and "Service `dms`"): dms_get_ids, dms_get_model, dms_get_revision,
dms_get_manufacturer.

Upstream uqmi has none of them, so there is no reference to compare with:
each reply is checked strictly (member order included) against what the
fixtures in tests/fixtures/methods/dms.json hold, together with the QMI
requests uqmid sent. All values are made up; tested against the fake
device only.
"""

import json
import os
import subprocess
import time
import unittest

from golden import (DEFAULT_FIXTURE, FIXTURES, MODEM, OBJ, Loose, members,
                    requests)
from harness import EnvTestCase, wait_for

DMS = 0x02
GET_MANUFACTURER = 0x0021
GET_MODEL = 0x0022
GET_REVISION = 0x0023
GET_IDS = 0x0025

# QMI errors and the texts uqmi prints for them
NOT_PROVISIONED = 16
DEVICE_NOT_READY = 52

# ubus status
OK = 0
UNKNOWN_ERROR = 9

IDS = ("80A1B2C3", "004999010640000", "A0000000000001", "07")


def text(s):
    return s.encode().hex()


def obj(*pairs):
    return ("{}", list(pairs))


class DmsMethods(EnvTestCase):
    settled = ("poweroff", "failed", "wait_uim")

    def setUp(self):
        super().setUp()
        files = [DEFAULT_FIXTURE, os.path.join(FIXTURES, "methods", "dms.json")]
        self.dev = self.env.fake_device("cdc-wdm0", fixtures=files)
        self.env.start_uqmid()
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": MODEM, "device": self.dev.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.state() in self.settled, timeout=15, what="modem settled")
        time.sleep(0.2)

    def state(self):
        rc, data = self.env.ubus(OBJ, "status")
        return data["state"] if rc == 0 and data else None

    def reply(self, message, tlvs=(), result=0, error=0):
        self.dev.cmd(cmd="respond", service=DMS, message=message, tlvs=list(tlvs),
                     result=result, error=error, replace=True)

    def call(self, method, params=None, timeout=10):
        """(ubus status, reply as a Loose value or None, requests sent)"""
        self.dev.cmd(cmd="clear_log")
        cmd = [self.env.ubus_bin, "-s", self.env.sock, "-S", "-t", str(timeout),
               "call", OBJ, method]
        if params is not None:
            cmd.append(json.dumps(params))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        out = r.stdout.strip()
        return r.returncode, Loose.parse(out) if out else None, requests(self.dev)

    def uqmi(self, *args):
        rc, raw, sent = self.call("uqmi", {"args": list(args)})
        self.assertEqual(rc, OK)
        reply = members(raw)
        out = [(members(e).get("name"), members(e)["value"]) for e in reply["output"][1]]
        return reply["ok"], out, reply.get("stderr", ""), sent

    # dms_get_ids

    def test_get_ids(self):
        rc, raw, sent = self.call("dms_get_ids")
        self.assertEqual(rc, OK)
        self.assertEqual(raw, obj(("esn", IDS[0]), ("imei", IDS[1]),
                                  ("meid", IDS[2]), ("imeisv", IDS[3])))
        self.assertEqual(sent, [(DMS, GET_IDS, [])])

    def test_get_ids_some_missing(self):
        self.reply(GET_IDS, [[0x11, text(IDS[1])], [0x13, text(IDS[3])]])
        rc, raw, _ = self.call("dms_get_ids")
        self.assertEqual(rc, OK)
        self.assertEqual(raw, obj(("imei", IDS[1]), ("imeisv", IDS[3])))

    def test_get_ids_meid_only(self):
        self.reply(GET_IDS, [[0x12, text(IDS[2])]])
        rc, raw, _ = self.call("dms_get_ids")
        self.assertEqual(rc, OK)
        self.assertEqual(raw, obj(("meid", IDS[2])))

    def test_get_ids_none(self):
        self.reply(GET_IDS)
        rc, raw, _ = self.call("dms_get_ids")
        self.assertEqual(rc, OK)
        self.assertEqual(raw, obj())

    def test_get_ids_error(self):
        self.reply(GET_IDS, result=1, error=DEVICE_NOT_READY)
        rc, raw, sent = self.call("dms_get_ids")
        self.assertEqual(rc, UNKNOWN_ERROR)
        self.assertEqual(raw, obj(("error", "Device not ready")))
        self.assertEqual(sent, [(DMS, GET_IDS, [])])

    def test_get_ids_ignores_arguments(self):
        rc, raw, sent = self.call("dms_get_ids", {"timeout_ms": 2000})
        self.assertEqual(rc, OK)
        self.assertEqual(members(raw)["imei"], IDS[1])
        self.assertEqual(sent, [(DMS, GET_IDS, [])])

    def test_get_ids_escaped(self):
        odd = 'a"b\\c'
        self.reply(GET_IDS, [[0x10, text(odd)]])
        rc, raw, _ = self.call("dms_get_ids")
        self.assertEqual(rc, OK)
        self.assertEqual(raw, obj(("esn", odd)))

    def test_get_ids_through_uqmi(self):
        ok, out, err, sent = self.uqmi("--get-ids")
        self.assertTrue(ok)
        self.assertEqual(err, "")
        self.assertEqual(out, [(None, obj(("esn", IDS[0]), ("imei", IDS[1]),
                                          ("meid", IDS[2]), ("imeisv", IDS[3])))])
        self.assertEqual(sent, [(DMS, GET_IDS, [])])

    # dms_get_model, dms_get_revision, dms_get_manufacturer

    STRINGS = (("dms_get_model", "--get-model", GET_MODEL, "QX-100"),
               ("dms_get_revision", "--get-revision", GET_REVISION, "QX100_01.02.03"),
               ("dms_get_manufacturer", "--get-manufacturer", GET_MANUFACTURER,
                "Example Wireless"))

    def test_get_strings(self):
        for method, _, message, value in self.STRINGS:
            with self.subTest(method):
                rc, raw, sent = self.call(method)
                self.assertEqual(rc, OK)
                self.assertEqual(raw, obj(("value", value)))
                self.assertEqual(sent, [(DMS, message, [])])

    def test_get_strings_missing(self):
        for method, _, message, _ in self.STRINGS:
            with self.subTest(method):
                self.reply(message)
                rc, raw, sent = self.call(method)
                self.assertEqual(rc, OK)
                self.assertIsNone(raw)
                self.assertEqual(sent, [(DMS, message, [])])

    def test_get_strings_error(self):
        for method, _, message, _ in self.STRINGS:
            with self.subTest(method):
                self.reply(message, result=1, error=NOT_PROVISIONED)
                rc, raw, _ = self.call(method)
                self.assertEqual(rc, UNKNOWN_ERROR)
                self.assertEqual(raw, obj(("error", "Not provisioned")))

    def test_get_strings_long(self):
        long = "R" * 200 + " " + "é"
        for method, _, message, _ in self.STRINGS:
            with self.subTest(method):
                self.reply(message, [[0x01, text(long)]])
                rc, raw, _ = self.call(method)
                self.assertEqual(rc, OK)
                self.assertEqual(raw, obj(("value", long)))

    def test_get_strings_through_uqmi(self):
        for method, option, message, value in self.STRINGS:
            with self.subTest(option):
                ok, out, err, sent = self.uqmi(option)
                self.assertTrue(ok)
                self.assertEqual(err, "")
                self.assertEqual(out, [(None, value)])
                self.assertEqual(sent, [(DMS, message, [])])

    def test_get_strings_through_uqmi_error(self):
        self.reply(GET_MODEL, result=1, error=DEVICE_NOT_READY)
        ok, out, _, _ = self.uqmi("--get-model")
        self.assertFalse(ok)
        self.assertEqual(out, [(None, "Device not ready")])

    def test_several_in_one_run(self):
        ok, out, _, sent = self.uqmi("--get-manufacturer", "--get-model", "--get-revision")
        self.assertTrue(ok)
        self.assertEqual(out, [(None, "Example Wireless"), (None, "QX-100"),
                               (None, "QX100_01.02.03")])
        self.assertEqual(sent, [(DMS, GET_MANUFACTURER, []), (DMS, GET_MODEL, []),
                                (DMS, GET_REVISION, [])])

    def test_modem_state_untouched(self):
        """The methods run on the shared DMS client and change nothing:
        status still shows the ids read at start."""
        rc, before = self.env.ubus(OBJ, "status")
        self.assertEqual(rc, OK)
        for method, _, _, _ in self.STRINGS + (("dms_get_ids", None, None, None),):
            self.assertEqual(self.call(method)[0], OK)
        rc, after = self.env.ubus(OBJ, "status")
        self.assertEqual(rc, OK)
        self.assertEqual(after.get("state"), before.get("state"))


if __name__ == "__main__":
    unittest.main()
