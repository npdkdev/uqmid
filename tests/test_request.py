# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 4: the raw request method (docs/ubus-api.md, "request").

One raw QMI message on uqmid's client of the service, TLVs in and out as
hex. Tested against the fake device only.
"""

import concurrent.futures
import time
import unittest

from golden import GoldenTestCase, OBJ

CTL, WDS, DMS, NAS, WMS, UIM = 0x00, 0x01, 0x02, 0x03, 0x05, 0x0b
LOC = 0x10  # not in the fake modem's version list
DMS_GET_IDS = 0x25
NAS_GET_SERVING_SYSTEM = 0x24
# a message id no NAS version has, answered by a fixture of the test
NAS_MADE_UP = 0x7e7e
CTL_GET_VERSION_INFO = 0x21
QMI_ERR_NOT_SUPPORTED = 0x5e

INVALID = (2, {"error": "Invalid argument"})
REFUSED_CTL = (8, {"error": "Refused by uqmid: client ids are managed by uqmid"})
REFUSED_WDS = (8, {"error": "Refused by uqmid: data sessions are managed by uqmid, "
                            "use ifup/ifdown or 'ubus call uqmid.modem.<name> up|down'"})
REFUSED_CLIENT = (8, {"error": "Refused by uqmid: the message would change the state "
                               "of uqmid's client"})

# marker, QMUX header, service SDU header (CTL's is one byte shorter)
MSG_LEN = 4096
SVC_HDR = 1 + 5 + 7


class Request(GoldenTestCase):
    def call(self, params, timeout=10):
        return self.env.ubus(OBJ, "request", params, timeout=timeout)

    def sent(self, service, message):
        return self.dev.requests(service, message)

    def test_dms(self):
        self.clear()
        rc, reply = self.call({"service": DMS, "message": DMS_GET_IDS, "tlvs": []})
        self.assertEqual(rc, 0)
        self.assertEqual(reply, {
            "result": 0, "error": 0,
            "tlvs": [{"type": 2, "value": "00000000"},
                     {"type": 17, "value": "343930313534323033323337353138"},
                     {"type": 19, "value": "3031"}]})
        sent = self.sent(DMS, DMS_GET_IDS)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["tlvs"], [])

        # on uqmid's own client, the one the per-command methods use
        rc, _ = self.env.ubus(OBJ, "dms_get_imei")
        self.assertEqual(rc, 0)
        clients = {e["client"] for e in self.sent(DMS, DMS_GET_IDS)}
        self.assertEqual(len(clients), 1)

    def test_tlvs_optional(self):
        rc, reply = self.call({"service": DMS, "message": DMS_GET_IDS})
        self.assertEqual(rc, 0)
        self.assertEqual(reply["result"], 0)

    def test_nas_tlvs_in_and_out(self):
        # the TLVs go out as given, in order, duplicates and empty ones too
        self.dev.cmd(cmd="respond", service=NAS, message=NAS_MADE_UP,
                     match={"16": "abcd"}, replace=True,
                     tlvs=[[0x11, "0300"], [0x10, "01"], [0x14, "FFFF"]])
        self.clear()
        tlvs = [{"type": 16, "value": "ABcd"}, {"type": 1, "value": ""},
                {"type": 1, "value": "00"}]
        rc, reply = self.call({"service": NAS, "message": NAS_MADE_UP, "tlvs": tlvs})
        self.assertEqual(rc, 0)
        self.assertEqual(reply, {
            "result": 0, "error": 0,
            "tlvs": [{"type": 2, "value": "00000000"}, {"type": 17, "value": "0300"},
                     {"type": 16, "value": "01"}, {"type": 20, "value": "ffff"}]})
        sent = self.sent(NAS, NAS_MADE_UP)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["tlvs"], [[16, "abcd"], [1, ""], [1, "00"]])

        # a fixture of the default modem
        rc, reply = self.call({"service": NAS, "message": NAS_GET_SERVING_SYSTEM})
        self.assertEqual(rc, 0)
        self.assertEqual(reply["tlvs"][1], {"type": 1, "value": "010101020108"})

    def test_qmi_error_is_not_a_ubus_error(self):
        rc, reply = self.call({"service": DMS, "message": 0x5555})
        self.assertEqual(rc, 0)
        self.assertEqual(reply, {"result": 1, "error": QMI_ERR_NOT_SUPPORTED,
                                 "tlvs": [{"type": 2, "value": "01005e00"}]})

    def test_ctl(self):
        self.clear()
        for message in (0x0000, 0x0020, 0x0022, 0x0023, 0x0026, 0x0027, 0x0028, 0xffff):
            self.assertEqual(self.call({"service": CTL, "message": message}), REFUSED_CTL,
                             "CTL 0x%04x" % message)
        self.assertEqual(self.dev.log(), [])

        rc, reply = self.call({"service": CTL, "message": CTL_GET_VERSION_INFO})
        self.assertEqual(rc, 0)
        self.assertEqual((reply["result"], reply["error"]), (0, 0))
        self.assertEqual([t["type"] for t in reply["tlvs"]], [2, 1])
        self.assertTrue(reply["tlvs"][1]["value"].startswith("07"))
        self.assertEqual(len(self.sent(CTL, CTL_GET_VERSION_INFO)), 1)

    def test_refused(self):
        self.clear()
        for message in (0x0020, 0x0021, 0x0051):
            self.assertEqual(self.call({"service": WDS, "message": message}), REFUSED_WDS,
                             "WDS 0x%04x" % message)
        for service, message in ((WDS, 0x0000), (DMS, 0x0000), (NAS, 0x0000), (WMS, 0x0000),
                                 (UIM, 0x0000), (0x1a, 0x0000),
                                 (WDS, 0x004d), (WDS, 0x00a2), (WDS, 0x0001), (WDS, 0x0003),
                                 (DMS, 0x0001), (NAS, 0x0002), (NAS, 0x0003), (WMS, 0x0001),
                                 (UIM, 0x002e)):
            self.assertEqual(self.call({"service": service, "message": message,
                                        "tlvs": [{"type": 1, "value": "01"}]}),
                             REFUSED_CLIENT, "service %d message 0x%04x" % (service, message))
        self.assertEqual(self.dev.log(), [])

        # the same ids on other services go out
        rc, reply = self.call({"service": UIM, "message": 0x0001})
        self.assertEqual((rc, reply["error"]), (0, QMI_ERR_NOT_SUPPORTED))

    def test_timeout(self):
        self.dev.cmd(cmd="delay", ms=1500)
        start = time.monotonic()
        rc, reply = self.call({"service": DMS, "message": DMS_GET_IDS, "timeout_ms": 500})
        self.assertLess(time.monotonic() - start, 1.4)
        self.assertEqual((rc, reply), (7, {"error": "Request timed out"}))

        # the default is 5 s
        rc, reply = self.call({"service": DMS, "message": DMS_GET_IDS})
        self.assertEqual(rc, 0)
        self.assertEqual(reply["result"], 0)

    def test_bad_arguments(self):
        self.clear()
        ok = {"service": DMS, "message": DMS_GET_IDS}
        bad = [
            {},
            {"service": DMS},
            {"message": DMS_GET_IDS},
            dict(ok, service=256),
            dict(ok, service=-1),
            dict(ok, service=4294967298),  # a 64 bit integer
            dict(ok, service="2"),
            dict(ok, message=65536),
            dict(ok, message=-1),
            dict(ok, message=True),
            dict(ok, bogus=1),
            dict(ok, timeout_ms=0),
            dict(ok, timeout_ms=120001),
            dict(ok, timeout_ms="500"),
            dict(ok, tlvs={}),
            dict(ok, tlvs=[1]),
            dict(ok, tlvs=[{}]),
            dict(ok, tlvs=[{"type": 1}]),
            dict(ok, tlvs=[{"value": "00"}]),
            dict(ok, tlvs=[{"type": 256, "value": "00"}]),
            dict(ok, tlvs=[{"type": -1, "value": "00"}]),
            dict(ok, tlvs=[{"type": "1", "value": "00"}]),
            dict(ok, tlvs=[{"type": 1, "value": 0}]),
            dict(ok, tlvs=[{"type": 1, "value": "0"}]),
            dict(ok, tlvs=[{"type": 1, "value": "abc"}]),
            dict(ok, tlvs=[{"type": 1, "value": "0g"}]),
            dict(ok, tlvs=[{"type": 1, "value": "00 "}]),
            dict(ok, tlvs=[{"type": 1, "value": "0x00"}]),
            dict(ok, tlvs=[{"type": 1, "value": "00", "extra": 1}]),
            dict(ok, tlvs=[{"type": 1, "value": "00"}, {"type": 2, "value": "1"}]),
        ]
        for params in bad:
            self.assertEqual(self.call(params), INVALID, params)
        self.assertEqual(self.dev.log(), [])

        # the largest accepted values go out
        rc, _ = self.call({"service": DMS, "message": 0xffff, "timeout_ms": 120000,
                           "tlvs": [{"type": 255, "value": ""}]})
        self.assertEqual(rc, 0)
        self.assertEqual(self.sent(DMS, 0xffff)[0]["tlvs"], [[255, ""]])

    def test_message_size(self):
        self.clear()
        room = MSG_LEN - SVC_HDR
        # one TLV that just fits, and one byte more
        rc, reply = self.call({"service": DMS, "message": 0x5555,
                               "tlvs": [{"type": 1, "value": "ab" * (room - 3)}]})
        self.assertEqual((rc, reply["error"]), (0, QMI_ERR_NOT_SUPPORTED))
        self.assertEqual(len(self.sent(DMS, 0x5555)[0]["tlvs"][0][1]), 2 * (room - 3))
        self.clear()
        self.assertEqual(self.call({"service": DMS, "message": 0x5555,
                                    "tlvs": [{"type": 1, "value": "ab" * (room - 2)}]}),
                         INVALID)
        # a TLV far beyond the message
        self.assertEqual(self.call({"service": DMS, "message": 0x5555,
                                    "tlvs": [{"type": 1, "value": "ab" * 60000}]}),
                         INVALID)
        # TLVs that fit one by one, but not together
        tlvs = [{"type": i, "value": "cd" * 1000} for i in range(5)]
        self.assertEqual(self.call({"service": DMS, "message": 0x5555, "tlvs": tlvs}), INVALID)
        # many empty TLVs
        tlvs = [{"type": 1, "value": ""}] * (room // 3 + 1)
        self.assertEqual(self.call({"service": DMS, "message": 0x5555, "tlvs": tlvs}), INVALID)
        self.assertEqual(self.dev.log(), [])

        # CTL has a shorter header: one byte more fits
        self.assertEqual(self.call({"service": CTL, "message": CTL_GET_VERSION_INFO,
                                    "tlvs": [{"type": 9, "value": "ab" * (room - 2)}]})[0], 0)
        self.assertEqual(self.call({"service": CTL, "message": CTL_GET_VERSION_INFO,
                                    "tlvs": [{"type": 9, "value": "ab" * (room - 1)}]}),
                         INVALID)

    def test_service_the_modem_lacks(self):
        self.clear()
        self.assertEqual(self.call({"service": LOC, "message": 0x0022}),
                         (8, {"error": "Service not supported by the modem"}))
        self.assertEqual(self.call({"service": 0xff, "message": 0x0001}),
                         (8, {"error": "Service not supported by the modem"}))
        self.assertEqual(self.dev.log(), [])

    def test_no_client_id(self):
        cids = self.dev.cmd(cmd="cids")["cids"]
        if cids.get(str(WMS)):
            self.skipTest("uqmid holds a WMS client already")
        self.dev.cmd(cmd="fail_cid", service=WMS, count=1, error=5)
        self.assertEqual(self.call({"service": WMS, "message": 0x0020}),
                         (9, {"error": "Failed to connect to service"}))
        # the next one gets a client
        rc, reply = self.call({"service": WMS, "message": 0x0020})
        self.assertEqual(rc, 0)
        self.assertIn("result", reply)

    def test_waits_for_a_uqmi_run(self):
        # a raw request never goes out in the middle of a uqmi run
        self.dev.cmd(cmd="delay", ms=300)
        self.clear()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            run = pool.submit(self.env.ubus, OBJ, "uqmi",
                              {"args": ["--get-imei", "--get-imei", "--get-imei"]})
            time.sleep(0.1)
            raw = pool.submit(self.call, {"service": DMS, "message": DMS_GET_IDS,
                                          "tlvs": [{"type": 1, "value": "aa"}]})
            rc, reply = run.result()
            self.assertEqual((rc, reply["ok"]), (0, True))
            self.assertEqual(raw.result()[0], 0)
        dms = [e for e in self.dev.log() if e["service"] == DMS]
        self.assertEqual([e["tlvs"] for e in dms], [[], [], [], [[1, "aa"]]])
        self.assertGreaterEqual(dms[-1]["t"] - dms[-2]["t"], 0.25)

    def test_timeout_counts_from_the_start_of_the_run(self):
        self.dev.cmd(cmd="delay", ms=700)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.env.ubus, OBJ, "dms_get_imei")
            time.sleep(0.1)
            start = time.monotonic()
            raw = pool.submit(self.call, {"service": DMS, "message": DMS_GET_IDS,
                                          "timeout_ms": 1000})
            self.assertEqual(first.result()[0], 0)
            rc, reply = raw.result()
        # it waited about 0.6 s for the first run, then got its answer
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(time.monotonic() - start, 1.1)

    def test_modem_gone(self):
        self.dev.cmd(cmd="delay", ms=1000)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            f = pool.submit(self.call, {"service": DMS, "message": DMS_GET_IDS})
            time.sleep(0.1)
            g = pool.submit(self.call, {"service": NAS, "message": NAS_GET_SERVING_SYSTEM})
            time.sleep(0.2)
            self.dev.cmd(cmd="vanish")
            self.assertEqual(f.result(), (10, {"error": "Modem not available"}))
            self.assertEqual(g.result(), (10, {"error": "Modem not available"}))
        rc, _ = self.call({"service": DMS, "message": DMS_GET_IDS})
        self.assertIn(rc, (4, 10))

    def test_uqmid_still_works(self):
        # after refused and failed requests the per-command methods still work
        self.call({"service": WDS, "message": 0x0020})
        self.call({"service": DMS, "message": DMS_GET_IDS, "tlvs": [{"type": 1, "value": "z"}]})
        rc, reply = self.env.ubus(OBJ, "dms_get_imei")
        self.assertEqual(rc, 0)
        self.assertIn("value", reply)


if __name__ == "__main__":
    unittest.main()
