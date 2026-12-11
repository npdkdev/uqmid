# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 4: LOC (loc_start, loc_stop) and the nmea event.

Upstream uqmi has no LOC commands, so there is no golden reference: each
method is checked by the requests it sends (docs/ubus-api.md, service
note `loc`) and the events it leads to, on the fake device
(tests/fake/loc.py).
"""

import os
import struct
import time
import unittest

from golden import DEFAULT_FIXTURE, MODEM, OBJ
from harness import REPO, EnvTestCase, wait_for

# The LOC messages come from libqmi's data file; until it is imported the
# LOC commands are not built (docs/phase3-parallel.md, phase4-loc).
IMPORTED = os.path.exists(os.path.join(REPO, "data", "qmi-service-loc.json"))

LOC = 0x10
REGISTER_EVENTS = 0x0021
START = 0x0022
STOP = 0x0023
NMEA_IND = 0x0026

EVENT_NMEA = 0x4
SESSION_ID = 1
PERIODIC = 1

GGA = "$GPGGA,,,,,,0,,,,,,,,*66"
RMC = "$GPRMC,,V,,,,,,,,,,N*53"
GSV = "$GPGSV,1,1,00*79"


def u8(v):
    return struct.pack("<B", v).hex()


def u32(v):
    return struct.pack("<I", v).hex()


def u64(v):
    return struct.pack("<Q", v).hex()


def start_tlvs(interval_ms):
    return [[0x01, u8(SESSION_ID)], [0x10, u32(PERIODIC)], [0x13, u32(interval_ms)]]


@unittest.skipUnless(IMPORTED, "LOC messages not imported yet (data/qmi-service-loc.json)")
class LocTestCase(EnvTestCase):
    settled = ("poweroff", "failed", "wait_uim")

    def setUp(self):
        super().setUp()
        self.dev = self.add_modem(MODEM, "cdc-wdm0")

    def add_modem(self, name, devname):
        dev = self.env.fake_device(devname, fixtures=[DEFAULT_FIXTURE])
        if not self.env.uqmid:
            self.env.start_uqmid()
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": name, "device": dev.path})
        self.assertEqual(rc, 0)
        obj = "uqmid.modem." + name
        wait_for(lambda: self.state(obj) in self.settled, timeout=15, what="modem settled")
        # uqmid's own requests are done
        time.sleep(0.2)
        dev.cmd(cmd="clear_log")
        return dev

    def state(self, obj=OBJ):
        rc, data = self.env.ubus(obj, "status")
        return data["state"] if rc == 0 and data else None

    def call(self, method, params=None, obj=OBJ, timeout=10):
        return self.env.ubus(obj, method, params, timeout=timeout)

    def loc_requests(self, dev=None):
        """[(message, tlvs, client)] of the LOC requests seen"""
        dev = dev or self.dev
        return [(e["message"], [list(t) for t in e["tlvs"]], e["client"])
                for e in dev.log() if e["service"] == LOC]

    def loc_state(self, dev=None):
        return (dev or self.dev).cmd(cmd="fake", service=LOC)

    def nmea(self, text, dev=None):
        return (dev or self.dev).cmd(cmd="fake", service=LOC, nmea=text)["sent"]

    def loc_cids(self, dev=None):
        return (dev or self.dev).cmd(cmd="cids")["cids"].get(str(LOC), [])

    def sentences(self, events, n, timeout=3):
        wait_for(lambda: len(events.events()) >= n, timeout=timeout, what="%d nmea events" % n)
        time.sleep(0.2)
        return [(ev, data) for ev, data in events.events()]


class Start(LocTestCase):
    def test_start_default_interval(self):
        self.assertEqual(self.call("loc_start"), (0, None))
        reqs = self.loc_requests()
        self.assertEqual([(m, t) for m, t, _ in reqs], [
            (REGISTER_EVENTS, [[0x01, u64(EVENT_NMEA)]]),
            (START, start_tlvs(1000)),
        ])
        # both on one client, uqmid's own, which stays after the run
        clients = {c for _, _, c in reqs}
        self.assertEqual(len(clients), 1)
        self.assertEqual(self.loc_cids(), list(clients))
        state = self.loc_state()
        client = str(clients.pop())
        self.assertEqual(state["masks"], {client: EVENT_NMEA})
        self.assertEqual(state["sessions"][client],
                         {"id": SESSION_ID, "recurrence": PERIODIC, "interval_ms": 1000})

    def test_start_interval(self):
        self.assertEqual(self.call("loc_start", {"interval_ms": "250"}), (0, None))
        self.assertEqual([(m, t) for m, t, _ in self.loc_requests()][1], (START, start_tlvs(250)))
        self.dev.cmd(cmd="clear_log")
        self.assertEqual(self.call("loc_start", {"interval_ms": "3600000"}), (0, None))
        self.assertEqual([(m, t) for m, t, _ in self.loc_requests()][1],
                         (START, start_tlvs(3600000)))
        self.dev.cmd(cmd="clear_log")
        self.assertEqual(self.call("loc_start", {"interval_ms": "100"}), (0, None))
        self.assertEqual([(m, t) for m, t, _ in self.loc_requests()][1], (START, start_tlvs(100)))

    def test_bad_interval(self):
        for bad in ("0", "99", "3600001", "abc", "", "1000x", "-1000", "4294968296"):
            self.assertEqual(self.call("loc_start", {"interval_ms": bad}),
                             (2, {"error": "Invalid interval (100-3600000 ms)"}), bad)
        # the wrong type and unknown arguments, as for every method
        self.assertEqual(self.call("loc_start", {"interval_ms": 1000})[0], 2)
        self.assertEqual(self.call("loc_start", {"value": "1"})[0], 2)
        self.assertEqual(self.loc_requests(), [])

    def test_not_supported(self):
        self.dev.cmd(cmd="fake", service=LOC, enabled=False)
        self.assertEqual(self.call("loc_start"), (9, {"error": "Not supported"}))
        # the run stops at the first error
        self.assertEqual([m for m, _, _ in self.loc_requests()], [REGISTER_EVENTS])
        self.assertEqual(self.call("loc_stop"), (9, {"error": "Not supported"}))

    def test_uqmi_method(self):
        rc, reply = self.call("uqmi", {"args": ["--loc-start", "--interval-ms", "500"]})
        self.assertEqual((rc, reply), (0, {"output": [], "ok": True}))
        self.assertEqual([(m, t) for m, t, _ in self.loc_requests()], [
            (REGISTER_EVENTS, [[0x01, u64(EVENT_NMEA)]]),
            (START, start_tlvs(500)),
        ])
        self.dev.cmd(cmd="clear_log")
        rc, reply = self.call("uqmi", {"args": ["--loc-start", "--interval-ms", "5"]})
        self.assertEqual((rc, reply), (0, {"output": [{"value": "Invalid interval (100-3600000 ms)"}],
                                           "ok": False}))
        rc, reply = self.call("uqmi", {"args": ["--loc-stop"]})
        self.assertEqual((rc, reply), (0, {"output": [], "ok": True}))
        self.assertEqual([(m, t) for m, t, _ in self.loc_requests()], [
            (REGISTER_EVENTS, [[0x01, u64(0)]]),
            (STOP, [[0x01, u8(SESSION_ID)]]),
        ])


class Stop(LocTestCase):
    def test_stop(self):
        self.assertEqual(self.call("loc_start"), (0, None))
        self.dev.cmd(cmd="clear_log")
        self.assertEqual(self.call("loc_stop"), (0, None))
        reqs = self.loc_requests()
        self.assertEqual([(m, t) for m, t, _ in reqs], [
            (REGISTER_EVENTS, [[0x01, u64(0)]]),
            (STOP, [[0x01, u8(SESSION_ID)]]),
        ])
        self.assertEqual({c for _, _, c in reqs}, set(self.loc_cids()))
        state = self.loc_state()
        self.assertEqual(state["sessions"], {})
        self.assertEqual(list(state["masks"].values()), [0])

    def test_stop_refused(self):
        # the modem refuses the stop: the events are already off
        self.assertEqual(self.call("loc_start"), (0, None))
        self.dev.cmd(cmd="respond", service=LOC, message=STOP, result=1, error=0x1a, tlvs=[])
        self.dev.cmd(cmd="fake", service=LOC, enabled=False)
        self.dev.cmd(cmd="respond", service=LOC, message=REGISTER_EVENTS, result=0, error=0, tlvs=[])
        rc, reply = self.call("loc_stop")
        self.assertEqual((rc, reply), (9, {"error": "No effect"}))
        self.assertEqual([m for m, _, _ in self.loc_requests()][-2:], [REGISTER_EVENTS, STOP])


class Nmea(LocTestCase):
    def test_events_while_started(self):
        events = self.env.listen(OBJ + ".nmea")
        self.assertEqual(self.nmea(GGA), [])
        self.assertEqual(self.call("loc_start"), (0, None))
        self.assertEqual(len(self.nmea(GGA + "\r\n")), 1)
        self.assertEqual(self.sentences(events, 1),
                         [(OBJ + ".nmea", {"name": MODEM, "sentence": GGA})])

        # several sentences in one indication: one event each, in order;
        # empty lines and a missing last line end are fine
        self.nmea(RMC + "\r\n\r\n" + GSV + "\n" + GGA)
        got = self.sentences(events, 4)
        self.assertEqual([d["sentence"] for _, d in got], [GGA, RMC, GSV, GGA])

        self.assertEqual(self.call("loc_stop"), (0, None))
        self.assertEqual(self.nmea(GGA), [])
        time.sleep(0.5)
        self.assertEqual(len(events.events()), 4)

    def test_subscription_changes_nothing(self):
        # subscribe_indications takes nmea but starts nothing: the events
        # follow loc_start and loc_stop
        events = self.env.listen(OBJ + ".nmea")
        n = len(self.loc_requests())
        self.assertEqual(self.call("subscribe_indications", {"event": "nmea"}), (0, None))
        self.assertEqual(len(self.loc_requests()), n)
        self.assertEqual(self.nmea(GGA + "\r\n"), [])
        self.assertEqual(self.call("loc_start"), (0, None))
        self.assertEqual(self.call("unsubscribe_indications", {"event": "nmea"}), (0, None))
        self.assertEqual(len(self.nmea(GGA + "\r\n")), 1)
        self.assertEqual(self.sentences(events, 1),
                         [(OBJ + ".nmea", {"name": MODEM, "sentence": GGA})])

    def test_events_after_other_runs(self):
        # the indications stay on uqmid's client while other methods run
        events = self.env.listen(OBJ + ".nmea")
        self.assertEqual(self.call("loc_start"), (0, None))
        self.assertEqual(self.call("dms_get_imei")[0], 0)
        self.assertEqual(self.call("uqmi", {"args": ["--get-serving-system"]})[0], 0)
        self.nmea(GGA)
        self.assertEqual([d["sentence"] for _, d in self.sentences(events, 1)], [GGA])

    def test_nul_and_garbage(self):
        # a NUL ends the string (some modems send one); a missing TLV or
        # an empty string gives no event; uqmid stays up
        events = self.env.listen(OBJ + ".nmea")
        self.assertEqual(self.call("loc_start"), (0, None))
        client = self.loc_cids()[0]
        for tlvs in ([[0x01, (GGA + "\r\n").encode().hex() + "00" + "4142"]],
                     [], [[0x01, ""]], [[0x02, "00"]], [[0x01, "0d0a00"]]):
            self.dev.cmd(cmd="indicate", service=LOC, message=NMEA_IND, tlvs=tlvs, client=client)
        self.nmea(RMC)
        got = self.sentences(events, 2)
        self.assertEqual([d["sentence"] for _, d in got], [GGA, RMC])
        self.assertEqual(self.call("status")[0], 0)

    def test_long_sentence(self):
        # the longest NMEA string LOC carries is 200 bytes
        events = self.env.listen(OBJ + ".nmea")
        self.assertEqual(self.call("loc_start"), (0, None))
        long = "$GPTXT," + "A" * 189 + "*00"
        self.assertEqual(len(long), 199)
        self.nmea(long)
        self.assertEqual([d["sentence"] for _, d in self.sentences(events, 1)], [long])

    def test_other_client_not_forwarded(self):
        # an NMEA indication for a client that is not uqmid's LOC client
        events = self.env.listen(OBJ + ".nmea")
        self.assertEqual(self.call("loc_start"), (0, None))
        client = self.loc_cids()[0]
        self.dev.cmd(cmd="indicate", service=LOC, message=NMEA_IND,
                     tlvs=[[0x01, GGA.encode().hex()]], client=(client % 254) + 1)
        time.sleep(0.5)
        self.assertEqual(events.events(), [])

    def test_two_modems(self):
        dev2 = self.add_modem("wwan2", "cdc-wdm1")
        ev1 = self.env.listen(OBJ + ".nmea")
        ev2 = self.env.listen("uqmid.modem.wwan2.nmea")
        self.assertEqual(self.call("loc_start"), (0, None))
        self.assertEqual(self.call("loc_start", {"interval_ms": "2000"}, obj="uqmid.modem.wwan2"), (0, None))
        self.nmea(GGA)
        self.nmea(RMC, dev=dev2)
        self.assertEqual(self.sentences(ev1, 1),
                         [(OBJ + ".nmea", {"name": MODEM, "sentence": GGA})])
        self.assertEqual(self.sentences(ev2, 1),
                         [("uqmid.modem.wwan2.nmea", {"name": "wwan2", "sentence": RMC})])

        # stop one; the other goes on
        self.assertEqual(self.call("loc_stop"), (0, None))
        self.assertEqual(self.nmea(GGA), [])
        self.nmea(GSV, dev=dev2)
        self.assertEqual([d["sentence"] for _, d in self.sentences(ev2, 2)], [RMC, GSV])
        self.assertEqual(len(ev1.events()), 1)

    def test_modem_gone_and_back(self):
        events = self.env.listen(OBJ + ".nmea")
        self.assertEqual(self.call("loc_start"), (0, None))
        self.dev.cmd(cmd="vanish")
        wait_for(lambda: self.state() == "gone", timeout=10, what="gone")
        self.dev.cmd(cmd="appear")
        wait_for(lambda: self.state() not in ("gone", None), timeout=15, what="back")
        wait_for(lambda: self.state() in self.settled, timeout=15, what="modem settled")
        # the session went with the client ids: nothing comes
        self.assertEqual(self.nmea(GGA), [])
        time.sleep(0.3)
        self.assertEqual(events.events(), [])
        # started again, the events come again
        self.assertEqual(self.call("loc_start"), (0, None))
        self.nmea(RMC)
        self.assertEqual([d["sentence"] for _, d in self.sentences(events, 1)], [RMC])

    def test_remove_modem(self):
        self.assertEqual(self.call("loc_start"), (0, None))
        rc, _ = self.env.ubus("uqmid", "remove_modem", {"name": MODEM})
        self.assertEqual(rc, 0)
        self.nmea(GGA)
        time.sleep(0.3)
        self.assertIsNone(self.env.uqmid.poll(), "uqmid exited")
