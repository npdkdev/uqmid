# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 1: the request layer of uqmid against the fake device.

Every request has a timeout, a lost reply does not stall the modem, the QMUX
reader survives garbage and replies that arrive in pieces, and a failed client
id allocation fails the waiting requests instead of leaving them queued.

Tested against the fake device only.
"""

import time
import unittest

from harness import EnvTestCase, wait_for

CTL = 0
DMS = 2
DMS_GET_MANUFACTURER = 0x0021
DMS_GET_MODEL = 0x0022
DMS_GET_REVISION = 0x0023
DMS_GET_IDS = 0x0025
DMS_GET_OPERATING_MODE = 0x002d
QMI_ERR_CLIENT_IDS_EXHAUSTED = 0x0005
UBUS_STATUS_TIMEOUT = 7

# uqmid waits for the configure call in POWEROFF once it read the modem info
IDLE_STATE = "POWEROFF"


class RequestLayer(EnvTestCase):
    def add_modem(self, dev):
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "modem0", "device": dev.path})
        self.assertEqual(rc, 0)

    def state(self):
        rc, dump = self.env.ubus("uqmid.modem.modem0", "dump")
        return dump.get("state_name") if rc == 0 and dump else None

    def wait_idle(self, timeout=15):
        wait_for(lambda: self.state() == IDLE_STATE, timeout=timeout,
                 what="modem reaching %s" % IDLE_STATE)

    def test_lost_reply_times_out(self):
        dev = self.env.fake_device()
        dev.cmd(cmd="drop", service=DMS, message=DMS_GET_MODEL, count=1)
        self.env.start_uqmid()
        start = time.monotonic()
        self.add_modem(dev)
        # without a timeout uqmid would wait for the model forever
        self.wait_idle()
        self.assertGreaterEqual(time.monotonic() - start, 4.5)
        self.assertTrue(dev.requests(DMS, DMS_GET_MANUFACTURER))
        self.assertIn("timed out", self.env.uqmid_output())

    def test_garbage_and_split_replies(self):
        dev = self.env.fake_device()
        # junk before the next replies, and replies written in two parts
        dev.cmd(cmd="garbage", hex="00ff0102", count=3)
        dev.cmd(cmd="split", count=8, ms=30)
        self.env.start_uqmid()
        self.add_modem(dev)
        self.wait_idle(timeout=10)
        self.assertTrue(dev.requests(DMS, DMS_GET_IDS))

    def test_client_id_allocation_failure(self):
        dev = self.env.fake_device()
        dev.cmd(cmd="fail_cid", service=DMS, count=1, error=QMI_ERR_CLIENT_IDS_EXHAUSTED)
        self.env.start_uqmid()
        self.add_modem(dev)
        # the first DMS request fails with the allocation, the next one gets a
        # new client id and the modem carries on
        self.wait_idle(timeout=10)
        self.assertTrue(dev.requests(DMS, DMS_GET_IDS))
        self.assertEqual(len(dev.cmd(cmd="cids")["cids"].get(str(DMS), [])), 1)

    def test_ubus_call_answers_when_modem_is_silent(self):
        dev = self.env.fake_device()
        self.env.start_uqmid()
        self.add_modem(dev)
        self.wait_idle(timeout=10)
        dev.cmd(cmd="mute", on=True)
        start = time.monotonic()
        rc, reply = self.env.ubus("uqmid.modem.modem0", "opmode", timeout=15)
        took = time.monotonic() - start
        self.assertEqual(rc, UBUS_STATUS_TIMEOUT, reply)
        self.assertLess(took, 9)
        self.assertTrue(dev.requests(DMS, DMS_GET_OPERATING_MODE))
        dev.cmd(cmd="mute", on=False)
        # still alive afterwards
        self.assertEqual(self.state(), IDLE_STATE)


if __name__ == "__main__":
    unittest.main()
