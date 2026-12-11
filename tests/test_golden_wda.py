# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the WDA commands of uqmi, through uqmid (worked example).

The fake device keeps the data format between set and get
(tests/fake/wda.py), so a set followed by a get shows what was sent.
"""

import unittest

from golden import GoldenTestCase, OBJ

WDA = 0x1a


class Wda(GoldenTestCase):
    def test_get_data_format(self):
        self.golden("--wda-get-data-format")
        self.golden_method("wda_get_data_format")

    def test_set_data_format(self):
        for mode in ("raw-ip", "802.3"):
            self.golden("--wda-set-data-format", mode)
            self.golden_method("wda_set_data_format", {"value": mode})
            self.golden("--wda-get-data-format")

    def test_set_data_format_options(self):
        options = [
            ("--ul-aggregation-protocol", "qmapv5"),
            ("--dl-aggregation-protocol", "qmap"),
            ("--ul-datagram-max-count", "11"),
            ("--dl-datagram-max-count", "32"),
            ("--ul-datagram-max-size", "8192"),
            ("--dl-datagram-max-size", "31744"),
            ("--flow-control", "1"),
        ]
        args = [a for opt in options for a in opt]
        self.golden(*args, "--wda-set-data-format", "raw-ip", "--wda-get-data-format")

        params = {opt[2:].replace("-", "_"): value for opt, value in options}
        params["value"] = "raw-ip"
        self.golden_method("wda_set_data_format", params)
        _, reply = self.golden_method("wda_get_data_format")
        self.assertEqual(reply["data-aggregation-protocol"], "qmapv5")
        self.assertEqual(reply["downlink-data-aggregation-max-size"], 31744)
        self.assertEqual(reply["flow-control"], 1)

    def test_options_do_not_leak(self):
        # option values are reset between calls, as in a new uqmi process
        self.golden("--dl-datagram-max-count", "32", "--wda-set-data-format", "raw-ip")
        self.golden("--wda-set-data-format", "raw-ip")
        self.golden_method("wda_set_data_format", {"value": "raw-ip", "flow_control": "1"})
        self.golden_method("wda_set_data_format", {"value": "raw-ip"})

    def test_invalid_option_values(self):
        self.golden("--dl-aggregation-protocol", "bogus", "--wda-set-data-format", "raw-ip")
        self.golden("--flow-control", "2", "--wda-set-data-format", "raw-ip")
        self.golden_method("wda_set_data_format", {"value": "raw-ip", "flow_control": "2"})

    def test_invalid_link_layer(self):
        # upstream uqmi sends an uninitialized value here (a bug, see
        # docs/status.md); uqmid refuses it, so there is no golden compare
        rc, reply = self.env.ubus(OBJ, "wda_set_data_format", {"value": "bogus"})
        self.assertEqual(rc, 2)  # INVALID_ARGUMENT
        self.assertEqual(reply, {"error": "Invalid auth mode (valid: 802.3, raw-ip)"})
        self.assertEqual(self.dev.requests(WDA, 0x20), [])

    def test_not_supported(self):
        # a modem without WDA
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="fake", service=WDA, enabled=False)
        reply = self.golden("--wda-get-data-format")
        self.assertEqual(reply["output"], [{"value": "Not supported"}])
        rc, reply = self.golden_method("wda_get_data_format")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))


if __name__ == "__main__":
    unittest.main()
