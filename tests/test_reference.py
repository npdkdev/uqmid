# SPDX-License-Identifier: GPL-2.0-or-later
"""The upstream uqmi reference works against the fake device.

Golden tests compare this binary with the new uqmi client; this checks the
reference side of that comparison on its own.
"""

import json
import unittest

from harness import EnvTestCase, run_uqmi, uqmi_ref_binary


class Reference(EnvTestCase):
    def test_get_versions(self):
        ref = uqmi_ref_binary()
        dev = self.env.fake_device()
        rc, out, err = run_uqmi(ref, dev.path, "--get-versions")
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(data["service_0"], "1,5")
        self.assertEqual(data["service_1"], "1,67")

    def test_qmi_error_text(self):
        ref = uqmi_ref_binary()
        dev = self.env.fake_device()
        rc, out, err = run_uqmi(ref, dev.path, "--get-imei")
        self.assertEqual(rc, 255)
        self.assertEqual(out, '"Not supported"\n')

    def test_fixture_reply(self):
        ref = uqmi_ref_binary()
        dev = self.env.fake_device()
        imei = "490154203237518"  # made up, valid Luhn
        dev.cmd(cmd="respond", service=2, message=0x25,
                tlvs=[[0x11, imei.encode().hex()]])
        rc, out, err = run_uqmi(ref, dev.path, "--get-imei")
        self.assertEqual((rc, out), (0, '"%s"\n' % imei), err)
        # the client id uqmi allocated is released again
        self.assertEqual(dev.cmd(cmd="cids")["cids"].get("2", []), [])


if __name__ == "__main__":
    unittest.main()
