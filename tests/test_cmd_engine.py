# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: how uqmid runs uqmi commands (queue, timeouts, errors).

These are not golden tests: upstream uqmi runs one command line per
process and has none of this.
"""

import concurrent.futures
import time
import unittest

from golden import GoldenTestCase, OBJ
from harness import wait_for

DMS = 0x02
DMS_GET_IMEI = 0x25
QUEUE_LIMIT = 32


class Engine(GoldenTestCase):
    def call(self, method, params=None, timeout=10):
        return self.env.ubus(OBJ, method, params, timeout=timeout)

    def test_one_run_at_a_time(self):
        self.dev.cmd(cmd="delay", ms=300)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.call("dms_get_imei"), range(4)))
        for rc, reply in results:
            self.assertEqual(rc, 0)
            self.assertIn("value", reply)
        times = [e["t"] for e in self.dev.log() if (e["service"], e["message"]) == (DMS, DMS_GET_IMEI)]
        self.assertEqual(len(times), 4)
        for a, b in zip(times, times[1:]):
            self.assertGreaterEqual(b - a, 0.25, "a request was sent before the last one ended")

    def test_too_many_requests(self):
        self.dev.cmd(cmd="delay", ms=3000)
        n = QUEUE_LIMIT + 8
        with concurrent.futures.ThreadPoolExecutor(n) as pool:
            futures = [pool.submit(self.call, "dms_get_imei", None, 60) for _ in range(n)]
            # all calls have arrived before the first answer (3 s); the
            # refused ones are back at once, the rest waits in the queue
            time.sleep(2.5)
            self.dev.cmd(cmd="delay", ms=0)
            results = [f.result() for f in futures]
        refused = [r for r in results if r[0] != 0]
        self.assertGreaterEqual(len(refused), 1)
        for rc, reply in refused:
            self.assertEqual((rc, reply), (9, {"error": "Too many requests"}))
        self.assertLessEqual(len(refused), n - QUEUE_LIMIT - 1)

    def test_timeout_ms(self):
        self.dev.cmd(cmd="delay", ms=1500)
        start = time.monotonic()
        rc, reply = self.call("dms_get_imei", {"timeout_ms": 500})
        self.assertLess(time.monotonic() - start, 1.4)
        self.assertEqual((rc, reply), (7, {"error": "Request timed out"}))

        # without timeout_ms a request may take up to 5 s
        rc, reply = self.call("dms_get_imei")
        self.assertEqual(rc, 0)

    def test_timeout_ms_uqmi(self):
        self.dev.cmd(cmd="delay", ms=1500)
        rc, reply = self.call("uqmi", {"args": ["--get-imei"], "timeout_ms": 500})
        self.assertEqual(rc, 0)
        self.assertEqual(reply, {"output": [{"value": "Unknown error"}],
                                 "ok": False, "timed_out": True})

    def test_timeout_ms_limit(self):
        rc, _ = self.call("dms_get_imei", {"timeout_ms": 120001})
        self.assertEqual(rc, 2)
        rc, _ = self.call("dms_get_imei", {"timeout_ms": 0})
        self.assertEqual(rc, 2)

    def test_bad_arguments(self):
        self.assertEqual(self.call("dms_get_imei", {"bogus": 1})[0], 2)
        self.assertEqual(self.call("wda_set_data_format", {"value": 5})[0], 2)
        self.assertEqual(self.call("wda_set_data_format", {}),
                         (2, {"error": "Missing argument 'value'"}))
        self.assertEqual(self.call("uqmi", {})[0], 2)

    def test_argument_limits(self):
        # one argument over 1024 bytes, or more than 1536 in all: refused
        # before anything is sent (uqmi could abort or send a broken request)
        self.clear()
        long = "a" * 1025
        self.assertEqual(self.call("wds_get_profile_list", {"value": long}),
                         (2, {"error": "Invalid argument"}))
        rc, reply = self.call("uqmi", {"args": ["--apn", long, "--get-imei"]})
        self.assertEqual((rc, reply), (0, {"output": [{"value": "Invalid argument"}], "ok": False}))
        rc, reply = self.call("wds_create_profile", {"value": "3gpp", "apn": "a" * 600,
                                                     "username": "u" * 600, "password": "p" * 600})
        self.assertEqual((rc, reply), (2, {"error": "Invalid argument"}))
        self.assertEqual(self.dev.log(), [])

        # at the limits a request still goes out
        rc, _ = self.call("uqmi", {"args": ["--apn", "a" * 1024, "--get-imei"]})
        self.assertEqual(rc, 0)

    def test_hidden_command(self):
        # nas_set_system_selection runs only when an option queued it
        self.assertEqual(self.call("nas_set_system_selection", {}),
                         (2, {"error": "Missing argument"}))

    def test_client_state_does_not_outlive_the_run(self):
        # --set-ip-family changes the WDS client it is sent on. uqmi sent it
        # on a client of its own, released at exit; uqmid sends such a run
        # on a client of its own too, released when the run ends.
        WDS, SET_IP_FAMILY, GET_CURRENT_SETTINGS = 0x01, 0x4d, 0x2d
        reply = self.golden("--set-ip-family", "ipv6", "--get-current-settings")
        self.assertTrue(reply["ok"])
        run_log = self.dev.log()
        _, v4 = self.golden_method("wds_get_current_settings")
        self.assertNotEqual(reply["output"][-1]["value"], v4, "the IPv6 settings came back")
        next_log = self.dev.log()

        def clients(log, message):
            return [e["client"] for e in log if (e["service"], e["message"]) == (WDS, message)]

        own = clients(run_log, SET_IP_FAMILY)
        self.assertEqual(len(own), 1)
        self.assertEqual(clients(run_log, GET_CURRENT_SETTINGS), own,
                         "the run's requests share its client")
        main = clients(next_log, GET_CURRENT_SETTINGS)
        self.assertEqual(len(main), 1)
        self.assertNotEqual(main, own, "the next call uses uqmid's client")
        wait_for(lambda: self.dev.cmd(cmd="cids")["cids"].get(str(WDS)) == main,
                 what="the run's client released, uqmid's kept")

    def test_modem_gone(self):
        self.dev.cmd(cmd="delay", ms=1000)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            f = pool.submit(self.call, "dms_get_imei")
            time.sleep(0.3)
            self.dev.cmd(cmd="vanish")
            rc, reply = f.result()
        self.assertEqual((rc, reply), (10, {"error": "Modem not available"}))
        rc, _ = self.call("dms_get_imei")
        self.assertIn(rc, (4, 10))  # the modem object may be gone already


if __name__ == "__main__":
    unittest.main()
