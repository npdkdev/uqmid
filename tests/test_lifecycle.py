# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 1: the modem lifecycle against the fake device.

A modem whose device node goes away moves to "gone", answers ubus calls with
CONNECTION_FAILED and comes back by itself when the node appears again. A
modem that stops answering is resynced, then marked "unresponsive", and
recovers once it answers again. Each change sends the state event.

Tested against the fake device only.
"""

import os
import threading
import time
import unittest

from harness import EnvTestCase, wait_for

UBUS_STATUS_INVALID_ARGUMENT = 2
UBUS_STATUS_TIMEOUT = 7
UBUS_STATUS_CONNECTION_FAILED = 10
CTL = 0
CTL_SYNC = 0x0027
STATE_EVENT = "uqmid.modem.modem0.state"


class Lifecycle(EnvTestCase):
    def add_modem(self, dev):
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "modem0", "device": dev.path})
        self.assertEqual(rc, 0)

    def state(self):
        rc, dump = self.env.ubus("uqmid.modem.modem0", "dump")
        return dump.get("state_name") if rc == 0 and dump else None

    def wait_state(self, name, timeout=15):
        wait_for(lambda: self.state() == name, timeout=timeout,
                 what="modem reaching %s (now %s)" % (name, self.state()))

    def start(self):
        dev = self.env.fake_device()
        self.env.start_uqmid()
        self.add_modem(dev)
        self.wait_state("POWEROFF")
        return dev

    def states(self, log):
        return [data["state"] for _, data in log.events(STATE_EVENT)]

    def test_bad_names(self):
        # the name becomes part of the ubus object: names that cannot be
        # used are refused, nothing is opened, uqmid stays up
        dev = self.env.fake_device()
        self.env.start_uqmid()
        for name in ("", "wwan/0", "a.b", "a b", "x" * 65, "a;b"):
            with self.subTest(name=name):
                rc, _ = self.env.ubus("uqmid", "add_modem", {"name": name, "device": dev.path})
                self.assertEqual(rc, UBUS_STATUS_INVALID_ARGUMENT)
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "wwan-0_x", "device": dev.path})
        self.assertEqual(rc, 0)
        # the same name again
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "wwan-0_x", "device": dev.path})
        self.assertEqual(rc, UBUS_STATUS_INVALID_ARGUMENT)
        rc, _ = self.env.ubus("uqmid.modem.wwan-0_x", "dump")
        self.assertEqual(rc, 0)

    def test_device_removed_and_back(self):
        dev = self.start()
        log = self.env.listen("uqmid.*")
        dev.cmd(cmd="vanish")
        self.wait_state("GONE", timeout=5)

        wait_for(lambda: "gone" in self.states(log), what="state event gone")
        gone = [d for _, d in log.events(STATE_EVENT) if d["state"] == "gone"][0]
        self.assertEqual(gone["name"], "modem0")
        self.assertEqual(gone["previous"], "poweroff")
        self.assertEqual(gone["reason"], "Device removed")

        # calls fail at once instead of waiting for a modem that is not there
        start = time.monotonic()
        rc, reply = self.env.ubus("uqmid.modem.modem0", "opmode")
        self.assertEqual(rc, UBUS_STATUS_CONNECTION_FAILED)
        self.assertLess(time.monotonic() - start, 2)
        # the object stays, so a client can still see the modem and its state
        self.assertIn("uqmid.modem.modem0", self.env.ubus_list())

        dev.cmd(cmd="clear_log")
        dev.cmd(cmd="appear")
        self.wait_state("POWEROFF", timeout=10)
        self.assertTrue(dev.requests(CTL, CTL_SYNC), "a new device starts with a CTL sync")
        wait_for(lambda: self.states(log)[-1:] == ["poweroff"], what="state event poweroff")
        self.assertEqual(self.states(log)[:2], ["gone", "resync"])
        back = log.events(STATE_EVENT)[-1][1]
        self.assertEqual(back["reason"], "")
        rc, _ = self.env.ubus("uqmid.modem.modem0", "opmode")
        self.assertEqual(rc, 0)

    def bind(self, sysfs, driver, name):
        """Point the sysfs driver link of the node called name at driver."""
        node = os.path.join(sysfs, "class/usbmisc", name, "device")
        os.makedirs(node, exist_ok=True)
        link = os.path.join(node, "driver")
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink("../../../../bus/usb/drivers/" + driver, link)

    @staticmethod
    def node_name(dev):
        # uqmid looks the node up in sysfs by the name its path resolves
        # to; the fake node is a link to a pty, so that is the pty's number
        return os.path.basename(os.path.realpath(dev.path))

    def test_device_back_as_another_driver_stays_gone(self):
        # the modem moved to MBIM: /dev/cdc-wdm0 is back, but bound to
        # cdc_mbim; QMI sent there would starve umbim (DW5821E, 2026-12-12)
        sysfs = os.path.join(self.env.workdir, "sys")
        os.environ["UQMID_SYSFS"] = sysfs
        self.addCleanup(os.environ.pop, "UQMID_SYSFS", None)
        dev = self.env.fake_device()
        self.bind(sysfs, "qmi_wwan", self.node_name(dev))
        self.env.start_uqmid()
        self.add_modem(dev)
        self.wait_state("POWEROFF")
        dev.cmd(cmd="vanish")
        self.wait_state("GONE", timeout=5)

        # the node comes back as a new pty whose number is only known once
        # it is there, and uqmid looks at once: every pty number it can get
        # (the lowest free one) is bound to cdc_mbim before it appears
        for n in range(len(os.listdir("/dev/pts")) + 64):
            self.bind(sysfs, "cdc_mbim", str(n))
        dev.cmd(cmd="clear_log")
        dev.cmd(cmd="appear")
        name = self.node_name(dev)
        self.assertTrue(os.path.lexists(os.path.join(sysfs, "class/usbmisc", name)),
                        "the new node %s was bound before it appeared" % name)
        time.sleep(3)
        self.assertEqual(self.state(), "GONE")
        self.assertFalse(dev.requests(CTL, CTL_SYNC), "no QMI to a node of another driver")
        self.assertIn("not qmi_wwan", self.env.uqmid_output())

        # back in QMI mode: reopened as before
        self.bind(sysfs, "qmi_wwan", name)
        self.wait_state("POWEROFF", timeout=10)
        self.assertTrue(dev.requests(CTL, CTL_SYNC))

    def test_silent_modem_is_resynced_then_unresponsive(self):
        dev = self.start()
        log = self.env.listen("uqmid.*")
        dev.cmd(cmd="mute", on=True)

        # three requests timing out in a row make uqmid resync the modem
        calls = [threading.Thread(target=self.env.ubus,
                                  args=("uqmid.modem.modem0", "opmode"))
                 for _ in range(3)]
        for t in calls:
            t.start()
        for t in calls:
            t.join()
        wait_for(lambda: "resync" in self.states(log), timeout=5, what="state event resync")
        # the CTL sync gets no answer either
        self.wait_state("UNRESPONSIVE", timeout=12)
        unresponsive = [d for _, d in log.events(STATE_EVENT) if d["state"] == "unresponsive"][0]
        self.assertEqual(unresponsive["reason"], "Modem does not answer")

        # calls on an unresponsive modem fail with TIMEOUT, they do not hang
        rc, _ = self.env.ubus("uqmid.modem.modem0", "opmode", timeout=15)
        self.assertIn(rc, (UBUS_STATUS_TIMEOUT, UBUS_STATUS_CONNECTION_FAILED))

        # uqmid tries again every 30 seconds
        dev.cmd(cmd="mute", on=False)
        self.wait_state("POWEROFF", timeout=40)
        self.assertEqual(self.states(log)[-1], "poweroff")


if __name__ == "__main__":
    unittest.main()
