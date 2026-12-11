# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the CTL commands of uqmi, through uqmid (worked example)."""

import unittest

from golden import GoldenTestCase, OBJ

REFUSED_SESSION = ("Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown "
                   "or 'ubus call uqmid.modem.<name> up|down'")
REFUSED_CID = "Refused by uqmid: client ids are managed by uqmid"
REFUSED_SYNC = "Refused by uqmid: --sync would release the client ids of uqmid"


class Ctl(GoldenTestCase):
    def test_get_versions(self):
        self.golden("--get-versions")
        self.golden_method("ctl_version")

    def test_set_data_format(self):
        for mode in ("raw-ip", "802.3"):
            self.golden("--set-data-format", mode)
            self.golden_method("ctl_set_data_format", {"value": mode})

    def test_set_data_format_invalid(self):
        self.golden("--set-data-format", "bogus")
        self.golden_method("ctl_set_data_format", {"value": "bogus"})

    def test_batch(self):
        # several commands in one call, in order, as uqmi runs them
        reply = self.golden("--get-versions", "--set-data-format", "raw-ip", "--get-versions")
        self.assertTrue(reply["ok"])
        self.assertEqual(len(reply["output"]), 2)


class Refused(GoldenTestCase):
    def refused(self, args, text):
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": args})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["output"], [{"value": text}])
        self.assertEqual(self.dev.log(), [], "a refused command sends nothing")

    def test_data_session_commands(self):
        self.refused(["--start-network", "--apn", "internet"], REFUSED_SESSION)
        self.refused(["--stop-network", "0x1234"], REFUSED_SESSION)
        self.refused(["--set-autoconnect", "enabled"], REFUSED_SESSION)

    def test_client_ids(self):
        self.refused(["--get-client-id", "wds"], REFUSED_CID)
        self.refused(["--set-client-id", "wds,1", "--get-imei"], REFUSED_CID)

    def test_sync(self):
        self.refused(["--sync"], REFUSED_SYNC)

    def test_no_method(self):
        for method in ("wds_start_network", "wds_stop_network", "sync", "get_client_id"):
            rc, _ = self.env.ubus(OBJ, method, {})
            self.assertEqual(rc, 3, method)  # METHOD_NOT_FOUND

    def test_unknown_option(self):
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--foo"]})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["output"], [])
        self.assertEqual(reply["usage"], "unrecognized option '--foo'")

    def test_missing_argument(self):
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--set-data-format"]})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["output"], [])
        self.assertEqual(reply["usage"], "option '--set-data-format' requires an argument")

        # upstream uqmi: the same message from getopt, the usage text, exit 1
        rc, out, err = self.run_ref("--set-data-format")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("option '--set-data-format' requires an argument", err)


if __name__ == "__main__":
    unittest.main()
