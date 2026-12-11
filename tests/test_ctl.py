# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 0: uqmid talks CTL to the fake device."""

import unittest

from harness import EnvTestCase, wait_for

CTL = 0
CTL_SYNC = 0x0027
CTL_GET_VERSION_INFO = 0x0021


class CtlSync(EnvTestCase):
    def test_add_modem_sends_ctl_sync(self):
        dev = self.env.fake_device()
        self.env.start_uqmid()

        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "modem0", "device": dev.path})
        self.assertEqual(rc, 0)
        self.assertIn("uqmid.modem.modem0", self.env.ubus_list())

        # uqmid starts with a CTL sync and asks for the service versions after
        # the fake device answered it
        wait_for(lambda: dev.requests(CTL, CTL_SYNC), what="CTL sync")
        wait_for(lambda: dev.requests(CTL, CTL_GET_VERSION_INFO), what="CTL get version info")

        rc, dump = self.env.ubus("uqmid.modem.modem0", "dump")
        self.assertEqual(rc, 0)
        self.assertNotIn(dump["state_name"], ("UNCONFIGURED", "RESYNC", "FAILED"))


    def test_mbim_is_not_supported(self):
        dev = self.env.fake_device()
        self.env.start_uqmid()

        rc, _ = self.env.ubus("uqmid", "add_modem",
                              {"name": "modem0", "device": dev.path, "driver": "mbim"})
        self.assertEqual(rc, 8)  # UBUS_STATUS_NOT_SUPPORTED
        self.assertNotIn("uqmid.modem.modem0", self.env.ubus_list())
        self.assertFalse(dev.requests(CTL, CTL_SYNC), "the device is not opened")


if __name__ == "__main__":
    unittest.main()
