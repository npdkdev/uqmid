# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: how uqmid runs uqmi commands (queue, timeouts, errors).

These are not golden tests: upstream uqmi runs one command line per
process and has none of this.
"""

import concurrent.futures
import time
import unittest

from golden import GoldenTestCase, OBJ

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

    def test_hidden_command(self):
        # nas_set_system_selection runs only when an option queued it
        self.assertEqual(self.call("nas_set_system_selection", {}),
                         (2, {"error": "Missing argument"}))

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
