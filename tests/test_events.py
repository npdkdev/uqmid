# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 5: events from modem indications and subscribe_indications.

docs/ubus-api.md, "Events" and "subscribe_indications". Every indication
comes from the fake device ({"cmd": "indicate", ...}); the requests uqmid
sends to turn indications on and off are read from the device's log. All
values are made up.

Tested against the fake device only.
"""

import os
import time
import unittest

from harness import wait_for
from test_budget import BUDGET, private_dirty
from test_session import DEFAULT_MODEM, SessionBase, MODEM

UBUS_STATUS_INVALID_ARGUMENT = 2
UBUS_STATUS_NOT_SUPPORTED = 8

SVC_NAS = 3
SVC_WMS = 5

NAS_REGISTER_INDICATIONS = 0x0003
NAS_SERVING_SYSTEM = 0x0024
NAS_GET_SIGNAL_INFO = 0x004F
NAS_CONFIG_SIGNAL_INFO = 0x0050
NAS_SIGNAL_INFO_IND = 0x0051
WMS_EVENT_REPORT = 0x0001

# register indications TLVs
REG_SERVING_SYSTEM = 0x13
REG_SUBSCRIPTION_INFO = 0x15
REG_SYSTEM_INFO = 0x18
REG_SIGNAL_INFO = 0x19

# serving system: registered, attached, 3GPP, LTE; PLMN 001/01 "Example"
SERVING_SYSTEM = [[0x01, "010101020108"], [0x10, "01"], [0x11, "010b"],
                  [0x12, "01000100074578616d706c65"]]
# what only the indication has, from 0x19 on: PLMN name flag, UTC and time
# zone, LAC, cell id; with the answer's numbers they would be read wrong
SERVING_SYSTEM_IND_ONLY = [[0x19, "00"], [0x1C, "e90706150c00000000"],
                           [0x1D, "3412"], [0x1E, "78563412"]]
SEARCHING = [[0x01, "020202020108"]]

# LTE: rssi -67, rsrq -9, rsrp -95, snr 12.4 dB
LTE_SIGNAL = [[0x14, "bdf7a1ff7c00"]]
LTE_SIGNAL_EVENT = {"type": "lte", "rssi": -67, "rsrq": -9, "rsrp": -95, "snr": 12.4}


def tlvs_of(entry):
    return {t: v for t, v in entry["tlvs"]}


def s8(values):
    return "".join("%02x" % (v & 0xff) for v in values)


def s16(values):
    """int16 values, little endian, as hex"""
    return "".join((v & 0xFFFF).to_bytes(2, "little").hex() for v in values)


class EventsBase(SessionBase):
    def setUp(self):
        super().setUp()
        for message in (NAS_CONFIG_SIGNAL_INFO,):
            self.dev.cmd(cmd="respond", service=SVC_NAS, message=message, replace=True)
        self.dev.cmd(cmd="respond", service=SVC_WMS, message=WMS_EVENT_REPORT, replace=True)

    def go_live(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)

    def indicate(self, service, message, tlvs):
        self.dev.cmd(cmd="indicate", service=service, message=message, tlvs=tlvs)

    def events(self, name):
        return [data for _, data in self.log.events(MODEM + "." + name)]

    def wait_events(self, name, count, what=None):
        return wait_for(lambda: len(self.events(name)) >= count and self.events(name),
                        what=what or "%d %s events" % (count, name))

    def assert_no_more(self, name, count, wait=0.5):
        time.sleep(wait)
        self.assertEqual(len(self.events(name)), count, self.events(name))

    def requests(self, service, message):
        return self.dev.requests(service, message)

    def wait_requests(self, service, message, count):
        return wait_for(lambda: len(self.requests(service, message)) >= count
                        and self.requests(service, message),
                        what="%d requests %d/0x%04x" % (count, service, message))

    def subscribe(self, args, rc=0):
        return self.call("subscribe_indications", args, rc=rc)

    def unsubscribe(self, args, rc=0):
        return self.call("unsubscribe_indications", args, rc=rc)

    def signal_register(self):
        """the signal info TLV of every register indications request"""
        return [tlvs_of(r).get(REG_SIGNAL_INFO)
                for r in self.requests(SVC_NAS, NAS_REGISTER_INDICATIONS)]

    def thresholds_sent(self):
        return [tlvs_of(r).get(0x10) for r in self.requests(SVC_NAS, NAS_CONFIG_SIGNAL_INFO)]

    def sms_report(self):
        return [tlvs_of(r).get(0x10) for r in self.requests(SVC_WMS, WMS_EVENT_REPORT)]


class ServingSystem(EventsBase):
    def test_register_indications(self):
        self.go_live()
        reg = tlvs_of(self.requests(SVC_NAS, NAS_REGISTER_INDICATIONS)[-1])
        self.assertEqual(reg[REG_SERVING_SYSTEM], "01")
        self.assertEqual(reg[REG_SIGNAL_INFO], "00")
        self.assertEqual(reg[REG_SYSTEM_INFO], "00")
        self.assertEqual(reg[REG_SUBSCRIPTION_INFO], "00")

    def test_same_fields_as_nas_get_serving_system(self):
        self.go_live()
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_SERVING_SYSTEM,
                     tlvs=SERVING_SYSTEM, replace=True)
        reply = self.call("nas_get_serving_system")
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM + SERVING_SYSTEM_IND_ONLY)
        ev = self.wait_events("serving_system", 1)[0]
        self.assertEqual(list(ev.items()), [("name", "modem0")] + list(reply.items()))
        self.assertEqual(ev["registration"], "registered")
        self.assertEqual(ev["plmn_description"], "Example")

    def test_every_indication_is_sent(self):
        self.go_live()
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM)
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SEARCHING)
        evs = self.wait_events("serving_system", 2)
        self.assertEqual(evs[1], {"name": "modem0", "registration": "searching",
                                  "radio_interface": ["lte"]})
        # the indication does not move a live modem
        self.assertEqual(self.state(), "LIVE")

    def test_empty_indication_sends_nothing(self):
        self.go_live()
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, [[0x1D, "3412"]])
        self.assert_no_more("serving_system", 0)

    def test_sent_without_subscription_and_subscribe_changes_nothing(self):
        self.go_live()
        for name in ("state", "sim", "serving_system", "packet_service", "nmea"):
            self.assertIsNone(self.subscribe({"event": name}))
            self.assertIsNone(self.unsubscribe({"event": name}))
        self.assertIsNone(self.unsubscribe({"event": "serving_system"}))
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM)
        self.wait_events("serving_system", 1)


class Netsearch(EventsBase):
    def before_add(self):
        # the modem searches until the indication says otherwise
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_SERVING_SYSTEM,
                     tlvs=SEARCHING, replace=True)

    def test_registered_indication_ends_the_search(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("NETSEARCH", timeout=20)
        # past the first poll, which saw "searching"
        self.wait_requests(SVC_NAS, NAS_SERVING_SYSTEM, 1)
        time.sleep(0.3)
        self.assertEqual(self.state(), "NETSEARCH")
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_SERVING_SYSTEM,
                     tlvs=SERVING_SYSTEM, replace=True)
        polls = len(self.requests(SVC_NAS, NAS_SERVING_SYSTEM))
        start = time.monotonic()
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM)
        self.wait_state("LIVE", timeout=4)
        # well before the next 5 s poll, and not by a poll
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(len(self.requests(SVC_NAS, NAS_SERVING_SYSTEM)), polls)
        self.wait_events("serving_system", 1)


class Signal(EventsBase):
    def test_subscribe_with_thresholds(self):
        self.go_live()
        self.dev.cmd(cmd="clear_log")
        self.assertIsNone(self.subscribe({"event": "signal", "thresholds": [-70, -100, -85]}))
        self.wait_requests(SVC_NAS, NAS_CONFIG_SIGNAL_INFO, 1)
        self.assertEqual(self.signal_register(), ["01"])
        self.assertEqual(tlvs_of(self.requests(SVC_NAS, NAS_REGISTER_INDICATIONS)[0])
                         [REG_SERVING_SYSTEM], "01")
        self.assertEqual(self.thresholds_sent(), ["03" + s8([-100, -85, -70])])

    def test_rsrp_and_snr_thresholds(self):
        self.go_live()
        self.dev.cmd(cmd="clear_log")
        self.assertIsNone(self.subscribe({"event": "signal", "rsrp_thresholds": [-90, -110],
                                          "snr_thresholds": [10, 0]}))
        self.wait_requests(SVC_NAS, NAS_CONFIG_SIGNAL_INFO, 1)
        cfg = tlvs_of(self.requests(SVC_NAS, NAS_CONFIG_SIGNAL_INFO)[-1])
        # RSRP in dBm (TLV 0x16), SNR in 0.1 dB (TLV 0x13), no RSSI TLV
        self.assertEqual(cfg[0x16], "02" + s16([-110, -90]))
        self.assertEqual(cfg[0x13], "02" + s16([0, 100]))
        self.assertNotIn(0x10, cfg)
        # the same lists in another order undo it
        self.assertIsNone(self.unsubscribe({"event": "signal", "rsrp_thresholds": [-110, -90],
                                            "snr_thresholds": [0, 10]}))

    def test_rsrp_threshold_out_of_range(self):
        self.go_live()
        self.subscribe({"event": "signal", "rsrp_thresholds": [-30]}, rc=2)
        self.subscribe({"event": "sim", "rsrp_thresholds": [-90]}, rc=2)

    def test_same_fields_as_nas_get_signal_info(self):
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_GET_SIGNAL_INFO,
                     tlvs=LTE_SIGNAL, replace=True)
        self.go_live()
        reply = self.call("nas_get_signal_info")
        self.assertEqual(reply, LTE_SIGNAL_EVENT)
        self.subscribe({"event": "signal"})
        self.wait_requests(SVC_NAS, NAS_REGISTER_INDICATIONS, 2)
        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
        ev = self.wait_events("signal", 1)[0]
        self.assertEqual(list(ev.items()), [("name", "modem0")] + list(reply.items()))

    def test_en_dc_is_an_array_in_value(self):
        self.go_live()
        self.subscribe({"event": "signal"})
        self.wait_requests(SVC_NAS, NAS_REGISTER_INDICATIONS, 2)
        # LTE plus 5G NR: rsrp -90, snr 15.0
        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL + [[0x17, "a6ff9600"]])
        ev = self.wait_events("signal", 1)[0]
        self.assertEqual(ev, {"name": "modem0", "value": [
            LTE_SIGNAL_EVENT, {"type": "5gnr", "rsrp": -90, "snr": 15.0}]})

    def test_no_event_without_subscription(self):
        self.go_live()
        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM)
        self.wait_events("serving_system", 1)
        self.assert_no_more("signal", 0)

    def test_counted_per_call(self):
        self.go_live()
        self.dev.cmd(cmd="clear_log")
        self.subscribe({"event": "signal"})
        self.subscribe({"event": "signal"})
        self.wait_requests(SVC_NAS, NAS_REGISTER_INDICATIONS, 1)
        time.sleep(0.3)
        # only the first turned them on; no thresholds, nothing configured
        self.assertEqual(self.signal_register(), ["01"])
        self.assertEqual(self.thresholds_sent(), [])

        self.unsubscribe({"event": "signal"})
        time.sleep(0.3)
        self.assertEqual(self.signal_register(), ["01"])
        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
        self.wait_events("signal", 1)

        self.unsubscribe({"event": "signal"})
        wait_for(lambda: self.signal_register() == ["01", "00"], what="signal info off")
        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
        self.assert_no_more("signal", 1)

        reply = self.unsubscribe({"event": "signal"}, rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.assertEqual(reply, {"error": "Not subscribed"})

    def test_thresholds_union(self):
        self.go_live()
        self.dev.cmd(cmd="clear_log")
        self.subscribe({"event": "signal", "thresholds": [-85, -100]})
        self.subscribe({"event": "signal", "thresholds": [-90, -85]})
        wait_for(lambda: len(self.thresholds_sent()) == 2, what="two configs")
        self.assertEqual(self.thresholds_sent(),
                         ["02" + s8([-100, -85]), "03" + s8([-100, -90, -85])])
        # in any order, repeats ignored
        self.unsubscribe({"event": "signal", "thresholds": [-100, -85, -100]})
        wait_for(lambda: len(self.thresholds_sent()) == 3, what="third config")
        self.assertEqual(self.thresholds_sent()[-1], "02" + s8([-90, -85]))
        reply = self.unsubscribe({"event": "signal", "thresholds": [-100]},
                                 rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.assertEqual(reply, {"error": "Not subscribed"})
        # still on
        self.assertEqual(self.signal_register(), ["01"])

    def test_at_most_16_thresholds(self):
        self.go_live()
        self.subscribe({"event": "signal", "thresholds": list(range(-120, -104))})
        reply = self.subscribe({"event": "signal", "thresholds": [-50]},
                               rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.assertEqual(reply, {"error": "Invalid argument"})
        # the refused one is not counted: one unsubscribe is enough
        self.unsubscribe({"event": "signal"})
        self.unsubscribe({"event": "signal"}, rc=UBUS_STATUS_INVALID_ARGUMENT)

    def test_bad_arguments(self):
        cases = [
            ({}, UBUS_STATUS_INVALID_ARGUMENT, "Unknown event"),
            ({"event": "weather"}, UBUS_STATUS_INVALID_ARGUMENT, "Unknown event"),
            ({"event": "sms_new", "thresholds": [-90]}, UBUS_STATUS_INVALID_ARGUMENT,
             "Invalid argument"),
            ({"event": "signal", "thresholds": [-200]}, UBUS_STATUS_INVALID_ARGUMENT,
             "Invalid argument"),
            ({"event": "signal", "thresholds": [128]}, UBUS_STATUS_INVALID_ARGUMENT,
             "Invalid argument"),
            ({"event": "signal", "thresholds": ["-90"]}, UBUS_STATUS_INVALID_ARGUMENT,
             "Invalid argument"),
            ({"event": "signal", "thresholds": list(range(-120, -103))},
             UBUS_STATUS_INVALID_ARGUMENT, "Invalid argument"),
        ]
        for method in ("subscribe_indications", "unsubscribe_indications"):
            for args, rc, text in cases:
                with self.subTest(method=method, args=args):
                    self.assertEqual(self.call(method, args, rc=rc), {"error": text})
        # nothing was counted
        self.unsubscribe({"event": "signal"}, rc=UBUS_STATUS_INVALID_ARGUMENT)


class SmsNew(EventsBase):
    def test_subscribe_and_event(self):
        self.go_live()
        self.dev.cmd(cmd="clear_log")
        self.subscribe({"event": "sms_new"})
        self.wait_requests(SVC_WMS, WMS_EVENT_REPORT, 1)
        self.assertEqual(self.sms_report(), ["01"])
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0103000000"]])
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0000010000"]])
        # a message routed to the host carries no storage: no event
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x12, "01"]])
        evs = self.wait_events("sms_new", 2)
        self.assertEqual(evs, [{"name": "modem0", "storage": "me", "index": 3},
                               {"name": "modem0", "storage": "sim", "index": 256}])
        self.assert_no_more("sms_new", 2)

        self.unsubscribe({"event": "sms_new"})
        wait_for(lambda: self.sms_report() == ["01", "00"], what="event report off")
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0103000000"]])
        self.assert_no_more("sms_new", 2)

    def test_subscribe_before_up(self):
        # POWEROFF: the modem answers, so the request goes now
        self.subscribe({"event": "sms_new"})
        self.wait_requests(SVC_WMS, WMS_EVENT_REPORT, 1)
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0001000000"]])
        self.assertEqual(self.wait_events("sms_new", 1),
                         [{"name": "modem0", "storage": "sim", "index": 1}])
        # and again when the network search starts
        self.go_live()
        wait_for(lambda: self.sms_report() == ["01", "01"], what="event report again")


class Lifecycle(EventsBase):
    def test_subscriptions_outlive_the_device(self):
        self.go_live()
        self.subscribe({"event": "signal", "thresholds": [-90]})
        self.subscribe({"event": "sms_new"})
        self.wait_requests(SVC_WMS, WMS_EVENT_REPORT, 1)

        self.dev.cmd(cmd="vanish")
        self.wait_state("GONE", timeout=5)
        self.dev.cmd(cmd="clear_log")
        self.dev.cmd(cmd="appear")
        self.wait_state("LIVE", timeout=30)

        wait_for(lambda: self.thresholds_sent() == ["01" + s8([-90])], what="thresholds again")
        self.assertEqual(self.signal_register(), ["01"])
        self.assertEqual(self.sms_report(), ["01"])

        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0102000000"]])
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM)
        self.wait_events("signal", 1)
        self.wait_events("sms_new", 1)
        self.wait_events("serving_system", 1)

    def test_subscribe_while_gone(self):
        self.go_live()
        self.dev.cmd(cmd="vanish")
        self.wait_state("GONE", timeout=5)
        self.subscribe({"event": "signal"})
        self.dev.cmd(cmd="clear_log")
        self.dev.cmd(cmd="appear")
        self.wait_state("LIVE", timeout=30)
        self.assertEqual(self.signal_register(), ["01"])
        self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
        self.wait_events("signal", 1)

    def test_removed_modem(self):
        self.subscribe({"event": "sms_new"})
        rc, _ = self.env.ubus("uqmid", "remove_modem", {"name": "modem0"})
        self.assertEqual(rc, 0)
        # on phase3-base a removed modem waits in state destroy for the
        # device to close; either way uqmid keeps answering
        def gone_or_destroying():
            rc, reply = self.env.ubus("uqmid", "list")
            self.assertEqual(rc, 0)
            return all(m["state"] == "destroy" for m in reply["modems"])
        wait_for(gone_or_destroying, what="modem removed")
        self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0103000000"]])
        time.sleep(0.5)
        self.assertEqual(self.events("sms_new"), [])
        self.assertIsNone(self.env.uqmid.poll())


class Memory(EventsBase):
    """tests/test_budget.py's measure, with the modem live: the default
    events on, then every subscription."""

    def measure(self, what):
        time.sleep(1)
        _, own1 = private_dirty(self.env.uqmid.pid)
        time.sleep(float(os.environ.get("UQMID_IDLE_SECONDS", "3")))
        _, own2 = private_dirty(self.env.uqmid.pid)
        print("\nuqmid anonymous memory, %s: %d KB without libc, after idle %d KB, budget %d KB"
              % (what, own1 // 1024, own2 // 1024, BUDGET // 1024))
        self.assertLessEqual(own2, BUDGET)
        return own2

    def test_idle_memory_with_events(self):
        self.go_live()
        for _ in range(20):
            self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, SERVING_SYSTEM)
        self.wait_events("serving_system", 20)
        self.measure("live, default events")

        self.subscribe({"event": "signal", "thresholds": list(range(-120, -104))})
        self.subscribe({"event": "sms_new"})
        for _ in range(20):
            self.indicate(SVC_NAS, NAS_SIGNAL_INFO_IND, LTE_SIGNAL)
            self.indicate(SVC_WMS, WMS_EVENT_REPORT, [[0x10, "0103000000"]])
        self.wait_events("signal", 20)
        self.wait_events("sms_new", 20)
        self.measure("live, signal and sms_new subscribed")


if __name__ == "__main__":
    unittest.main()
