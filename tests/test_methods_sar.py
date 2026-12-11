# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 4: the SAR methods (docs/ubus-api.md, "Service `sar`").

Upstream uqmi has no SAR commands, so there is no reference to compare
with: each method is checked against the JSON the doc fixes and the
requests the fake device saw (tests/fake/sar.py keeps the state).
"""

import unittest

from golden import GoldenTestCase, OBJ, commands

SAR = 0x11
RF_SET_STATE = 0x0001
RF_GET_STATE = 0x0002

INVALID_ARGUMENT = 2
TIMEOUT = 7
UNKNOWN_ERROR = 9

INVALID_STATE = "Invalid SAR RF state (0-8)"


# The SAR commands are built once data/qmi-service-sar.json (libqmi's file)
# is imported; until then the branch carries the tests, the fake device and
# the handlers, and these tests are skipped.
WIRED = any(c["method"] == "sar_get_state" for c in commands())


@unittest.skipUnless(WIRED, "SAR is not in the command table yet (waits for data/qmi-service-sar.json)")
class Sar(GoldenTestCase):
    def call(self, method, params=None, timeout=10):
        return self.env.ubus(OBJ, method, params, timeout=timeout)

    def sent(self, message):
        return [e["tlvs"] for e in self.dev.requests(SAR, message)]

    def test_get_state(self):
        self.assertEqual(self.call("sar_get_state"), (0, {"state": 0}))
        self.assertEqual(self.sent(RF_GET_STATE), [[]])

        self.dev.cmd(cmd="fake", service=SAR, state=5)
        self.assertEqual(self.call("sar_get_state"), (0, {"state": 5}))

    def test_set_state(self):
        for state in (0, 1, 7, 8):
            self.clear()
            self.assertEqual(self.call("sar_set_state", {"value": str(state)}), (0, None))
            self.assertEqual(self.sent(RF_SET_STATE),
                             [[[1, "%02x000000" % state]]])
            self.assertEqual(self.dev.cmd(cmd="fake", service=SAR)["state"], state)
            self.assertEqual(self.call("sar_get_state"), (0, {"state": state}))

    def test_invalid_state(self):
        for value in ("9", "-1", "abc", "", "1x", "4294967296", " 1"):
            rc, reply = self.call("sar_set_state", {"value": value})
            self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": INVALID_STATE}), value)
        self.assertEqual(self.sent(RF_SET_STATE), [])
        self.assertEqual(self.dev.cmd(cmd="fake", service=SAR)["state"], 0)

    def test_missing_value(self):
        rc, reply = self.call("sar_set_state", {})
        self.assertEqual((rc, reply), (INVALID_ARGUMENT, {"error": "Missing argument 'value'"}))
        # the value is a string, as for every per-command method
        rc, _ = self.call("sar_set_state", {"value": 2})
        self.assertEqual(rc, INVALID_ARGUMENT)
        # sar_get_state takes no value
        rc, _ = self.call("sar_get_state", {"value": "1"})
        self.assertEqual(rc, INVALID_ARGUMENT)
        self.assertEqual(self.sent(RF_SET_STATE), [])

    def test_state_refused_by_modem(self):
        # a firmware that defines fewer states answers "invalid argument"
        self.dev.cmd(cmd="fake", service=SAR, max_state=2)
        rc, reply = self.call("sar_set_state", {"value": "3"})
        self.assertEqual((rc, reply), (UNKNOWN_ERROR, {"error": "Invalid argument"}))
        self.assertEqual(self.sent(RF_SET_STATE), [[[1, "03000000"]]])
        self.assertEqual(self.call("sar_get_state"), (0, {"state": 0}))

    def test_not_supported(self):
        # a modem without SAR
        self.dev.cmd(cmd="fake", service=SAR, enabled=False)
        self.assertEqual(self.call("sar_get_state"), (UNKNOWN_ERROR, {"error": "Not supported"}))
        self.assertEqual(self.call("sar_set_state", {"value": "1"}),
                         (UNKNOWN_ERROR, {"error": "Not supported"}))

    def test_answer_without_state(self):
        self.dev.cmd(cmd="fake", service=SAR, enabled=False)
        self.dev.cmd(cmd="respond", service=SAR, message=RF_GET_STATE, tlvs=[],
                     result=0, error=0)
        self.assertEqual(self.call("sar_get_state"), (0, None))

    def test_timeout(self):
        self.dev.cmd(cmd="mute", on=True)
        rc, reply = self.call("sar_get_state", {"timeout_ms": 500})
        self.assertEqual((rc, reply), (TIMEOUT, {"error": "Request timed out"}))
        self.dev.cmd(cmd="mute", on=False)
        self.assertEqual(self.call("sar_get_state"), (0, {"state": 0}))

    def test_uqmi_method(self):
        rc, reply = self.call("uqmi", {"args": ["--sar-rf-set-state", "4", "--sar-rf-get-state"]})
        self.assertEqual(rc, 0)
        self.assertEqual(reply["ok"], True)
        self.assertEqual(reply["output"], [{"name": "state", "value": 4}])
        self.assertEqual(self.sent(RF_SET_STATE), [[[1, "04000000"]]])
        self.assertEqual(len(self.sent(RF_GET_STATE)), 1)

    def test_uqmi_method_invalid_state(self):
        rc, reply = self.call("uqmi", {"args": ["--sar-rf-set-state", "9", "--sar-rf-get-state"]})
        self.assertEqual(rc, 0)
        self.assertEqual(reply["ok"], False)
        self.assertEqual(reply["output"], [{"value": INVALID_STATE}])
        self.assertEqual(self.sent(RF_SET_STATE), [])
        self.assertEqual(self.sent(RF_GET_STATE), [])

    def test_one_client(self):
        # both methods use uqmid's main SAR client, kept between calls
        self.call("sar_get_state")
        self.call("sar_set_state", {"value": "1"})
        self.call("sar_get_state")
        cids = self.dev.cmd(cmd="cids")["cids"].get(str(SAR), [])
        self.assertEqual(len(cids), 1)
        clients = {e["client"] for e in self.dev.log() if e["service"] == SAR}
        self.assertEqual(clients, set(cids))


if __name__ == "__main__":
    unittest.main()
