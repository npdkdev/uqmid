# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 1: the data session as the protocol handler drives it.

configure only stores the settings, up starts the session and down stops it
and keeps the modem registered. status reports the session; a session the
network drops comes back by itself. All values come from the made-up modem
in fixtures/default-modem.json.

Tested against the fake device only.
"""

import ipaddress
import os
import threading
import time
import unittest

from harness import EnvTestCase, wait_for

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEM = os.path.join(HERE, "fixtures", "default-modem.json")

UBUS_STATUS_INVALID_ARGUMENT = 2
UBUS_STATUS_NOT_SUPPORTED = 8
UBUS_STATUS_CONNECTION_FAILED = 10
MODEM = "uqmid.modem.modem0"
STATE_EVENT = MODEM + ".state"
PACKET_EVENT = MODEM + ".packet_service"
DMS_OPMODE_ONLINE = 0


class SessionBase(EnvTestCase):
    def setUp(self):
        super().setUp()
        self.dev = self.env.fake_device(fixtures=[DEFAULT_MODEM])
        self.before_add()
        self.env.start_uqmid(*(["-d"] if getattr(self, "debug_option", False) else []))
        self.log = self.env.listen("uqmid.*")
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "modem0", "device": self.dev.path})
        self.assertEqual(rc, 0)
        self.wait_state("POWEROFF")

    def before_add(self):
        pass

    def call(self, method, args=None, rc=0):
        got, reply = self.env.ubus(MODEM, method, args)
        self.assertEqual(got, rc, "%s returned %s" % (method, got))
        return reply

    def state(self):
        rc, dump = self.env.ubus(MODEM, "dump")
        return dump.get("state_name") if rc == 0 and dump else None

    def wait_state(self, name, timeout=15):
        wait_for(lambda: self.state() == name, timeout=timeout,
                 what="modem reaching %s (now %s)" % (name, self.state()))

    def sessions(self):
        return self.dev.cmd(cmd="modem")["sessions"]


class Session(SessionBase):
    def test_modem_info_and_sim(self):
        dump = self.call("dump")
        self.assertEqual(dump["manufactor"], "Example Inc")
        self.assertEqual(dump["model"], "EX100")
        self.assertEqual(dump["imei"], "490154203237518")
        wait_for(lambda: self.call("dump")["sim_state_name"] == "READY", what="SIM ready")
        self.assertEqual(self.call("dump")["imsi"], "001010000000001")

    def test_list(self):
        rc, reply = self.env.ubus("uqmid", "list")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, {"modems": [
            {"name": "modem0", "device": self.dev.path, "state": "poweroff"}]})

    def test_up_before_configure_is_refused(self):
        self.call("up", rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.assertEqual(self.state(), "POWEROFF")

    def test_configure_does_not_connect(self):
        self.call("configure", {"apn": "internet.example"})
        # give a wrong implementation time to start
        with self.assertRaises(AssertionError):
            wait_for(lambda: self.state() != "POWEROFF", timeout=1.5)
        self.assertEqual(self.dev.cmd(cmd="modem")["opmode"], 1)
        status = self.call("status")
        self.assertEqual(status["state"], "poweroff")
        self.assertFalse(status["connected"])
        self.assertNotIn("ipv4", status)

    def test_up_down_up(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        self.assertEqual(self.dev.cmd(cmd="modem")["opmode"], DMS_OPMODE_ONLINE)
        self.assertEqual(len(self.sessions()), 1)

        wait_for(lambda: self.call("status")["connected"], what="status connected")
        status = self.call("status")
        self.assertEqual(status["name"], "modem0")
        self.assertEqual(status["state"], "live")
        self.assertEqual(status["data_format"], "raw-ip")
        self.assertEqual(status["last_error"], "")
        self.assertEqual(status["ipv4"], {
            "address": "192.0.2.20",
            "prefix": 30,
            "gateway": "192.0.2.21",
            "dns": ["192.0.2.53", "198.51.100.53"],
            "mtu": 1500,
        })
        self.assertNotIn("ipv6", status)
        wait_for(lambda: any(d["connected"] for _, d in self.log.events(PACKET_EVENT)),
                 what="packet_service connected event")

        self.call("down")
        self.wait_state("REGISTERED")
        self.assertEqual(self.sessions(), {})
        status = self.call("status")
        self.assertFalse(status["connected"])
        self.assertNotIn("ipv4", status)
        # down keeps the radio on and the modem registered
        self.assertEqual(self.dev.cmd(cmd="modem")["opmode"], DMS_OPMODE_ONLINE)

        self.call("up")
        self.wait_state("LIVE")
        self.assertEqual(len(self.sessions()), 1)

    def test_dropped_session_comes_back(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        first = set(self.sessions())

        self.dev.cmd(cmd="drop_session")
        wait_for(lambda: any(not d["connected"] for _, d in self.log.events(PACKET_EVENT)),
                 what="packet_service disconnected event")
        wait_for(lambda: self.sessions() and set(self.sessions()) != first, timeout=10,
                 what="a new session")
        self.wait_state("LIVE")

    def test_packet_service_event_has_the_verbose_reason(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        # 3GPP (type 6) cause 36, regular deactivation
        self.dev.cmd(cmd="drop_session", reason=3, verbose=[6, 36])
        wait_for(lambda: any(not d["connected"] for _, d in self.log.events(PACKET_EVENT)),
                 what="packet_service disconnected event")
        ev = [d for _, d in self.log.events(PACKET_EVENT) if not d["connected"]][0]
        self.assertEqual((ev["reason"], ev["verbose_type"], ev["verbose_reason"]), (3, 6, 36))
        connected = [d for _, d in self.log.events(PACKET_EVENT) if d["connected"]]
        self.assertTrue(all("verbose_type" not in d for d in connected))

    def test_no_autoconnect_stays_down(self):
        self.call("configure", {"apn": "internet.example", "autoconnect": False})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        self.dev.cmd(cmd="drop_session")
        self.wait_state("REGISTERED")
        with self.assertRaises(AssertionError):
            wait_for(lambda: self.sessions(), timeout=3)
        self.assertEqual(self.call("status")["last_error"], "Connection lost")

    def test_configure_keeps_values_and_live_session(self):
        self.call("configure", {"apn": "internet.example", "username": "user"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        handles = set(self.sessions())
        # a later configure changes nothing that is running
        self.call("configure", {"pin": ""})
        self.assertEqual(self.state(), "LIVE")
        self.assertEqual(set(self.sessions()), handles)

    def test_up_while_gone(self):
        self.call("configure", {"apn": "internet.example"})
        self.dev.cmd(cmd="vanish")
        self.wait_state("GONE", timeout=5)
        self.call("up", rc=UBUS_STATUS_CONNECTION_FAILED)
        self.call("down")



class LoggingBase(SessionBase):
    """Every QMI message and FSM event is logged only with uqmid -d; state
    changes, session changes and errors always are (hardware test of
    2026-12-12: the per-message lines filled the system log)."""

    PER_MESSAGE = ("Transmit message", "Process message", "Received Event")

    def go_live(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        wait_for(lambda: self.call("status")["connected"], what="connected")
        return self.env.uqmid_output()


class Logging(LoggingBase):
    def test_default(self):
        out = self.go_live()
        for line in self.PER_MESSAGE:
            self.assertNotIn(line, out)
        self.assertIn("state_chg to LIVE", out)
        self.assertIn("IPv4: got the current settings, address 192.0.2.20", out)


class DebugLogging(LoggingBase):
    def setUp(self):
        self.debug_option = True
        super().setUp()

    def test_debug_option(self):
        out = self.go_live()
        for line in self.PER_MESSAGE:
            self.assertIn(line, out)
        self.assertIn("state_chg to LIVE", out)


class DualStack(SessionBase):
    """pdptype ipv4v6 runs one session per family on two WDS clients."""

    V6 = {
        "address": "2001:db8:1::20",
        "prefix": 64,
        "gateway": "2001:db8:1::1",
        "dns": ["2001:db8::53"],
        "mtu": 1500,
    }

    def families(self):
        modem = self.dev.cmd(cmd="modem")
        return sorted(modem["families"][str(c)] for c in modem["sessions"].values())

    def test_bad_pdptype_is_refused(self):
        self.call("configure", {"pdptype": "ipx"}, rc=UBUS_STATUS_INVALID_ARGUMENT)

    def test_dual_stack(self):
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        self.assertEqual(self.families(), [4, 6])
        wait_for(lambda: "ipv6" in self.call("status") and "ipv4" in self.call("status"),
                 what="both families in status")
        status = self.call("status")
        self.assertEqual(status["ipv4"]["address"], "192.0.2.20")
        self.assertEqual(status["ipv6"], self.V6)
        self.assertEqual(status["last_error"], "")
        events = [d["family"] for _, d in self.log.events(PACKET_EVENT) if d["connected"]]
        self.assertEqual(sorted(events), ["ipv4", "ipv6"])

        self.call("down")
        self.wait_state("REGISTERED")
        self.assertEqual(self.sessions(), {})
        self.assertNotIn("ipv6", self.call("status"))

    def test_ipv6_only(self):
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv6"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        self.assertEqual(self.families(), [6])
        wait_for(lambda: self.call("status")["connected"], what="status connected")
        status = self.call("status")
        self.assertEqual(status["ipv6"], self.V6)
        self.assertNotIn("ipv4", status)

    def test_refused_ipv6_keeps_ipv4(self):
        self.dev.cmd(cmd="refuse_family", family=6)
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        self.assertEqual(self.families(), [4])
        wait_for(lambda: self.call("status")["connected"], what="status connected")
        status = self.call("status")
        self.assertNotIn("ipv6", status)
        self.assertTrue(status["last_error"].startswith("IPv6: "), status["last_error"])

    def test_dropped_dual_stack_comes_back(self):
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        first = set(self.sessions())
        self.dev.cmd(cmd="drop_session")
        wait_for(lambda: len(self.sessions()) == 2 and not set(self.sessions()) & first, timeout=10,
                 what="two new sessions")
        self.wait_state("LIVE")
        self.assertEqual(self.families(), [4, 6])


SESSION_EVENT = MODEM + ".session"
SVC_WDS, SVC_NAS = 1, 3
WDS_STOP_NETWORK = 0x0021
WDS_PACKET_SERVICE_STATUS = 0x0022
WDS_GET_CURRENT_SETTINGS = 0x002D
NAS_SERVING_SYSTEM = 0x0024
# registered, attached, 3GPP, LTE (as in test_events.py)
SERVING_SYSTEM = [[0x01, "010101020108"]]


def ipv4_settings(address, gateway, dns1="350200c0", dns2="356433c6"):
    """get current settings TLVs as in the fixture: address and gateway
    as little endian hex, a /30"""
    return [[21, dns1], [22, dns2], [30, address], [32, gateway], [33, "fcffffff"],
            [41, "dc050000"], [43, "04"]]


# 198.51.100.40/30, gateway .41: what the modem set up again with
NEW_V4 = ipv4_settings("286433c6", "296433c6")


class SessionChange(SessionBase):
    """The modem sets the session up again by itself with other addresses
    (hardware test of 2026-12-12: after a mode change the interface kept
    10.103.148.106 while the modem had 10.93.13.229, and no data went
    through). uqmid reads the current settings again, after an indication
    and every 30 seconds, and counts a change as a new session."""

    def go_live(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        return wait_for(lambda: self.call("status")["connected"] and self.call("status"),
                        what="status connected")

    def session_events(self):
        return [d for _, d in self.log.events(SESSION_EVENT)]

    def new_settings(self, tlvs=NEW_V4):
        self.dev.cmd(cmd="respond", service=SVC_WDS, message=WDS_GET_CURRENT_SETTINGS,
                     tlvs=tlvs, replace=True)

    def wait_address(self, address, timeout=10):
        return wait_for(lambda: self.call("status").get("ipv4", {}).get("address") == address
                        and self.call("status"), timeout=timeout,
                        what="status address %s (now %s)" % (address, self.call("status").get("ipv4")))

    def test_first_session(self):
        status = self.go_live()
        self.assertEqual(status["session"], 1)
        wait_for(lambda: self.session_events(), what="session event")
        self.assertEqual(self.session_events(), [{"name": "modem0", "session": 1, "reason": "started"}])

    def test_new_address_after_serving_system_indication(self):
        self.go_live()
        self.new_settings()
        self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM, tlvs=SERVING_SYSTEM)
        status = self.wait_address("198.51.100.40")
        self.assertEqual(status["ipv4"], {"address": "198.51.100.40", "prefix": 30,
                                          "gateway": "198.51.100.41",
                                          "dns": ["192.0.2.53", "198.51.100.53"], "mtu": 1500})
        self.assertEqual(status["session"], 2)
        self.assertTrue(status["connected"])
        self.assertEqual(status["state"], "live")
        wait_for(lambda: len(self.session_events()) == 2, what="second session event")
        self.assertEqual(self.session_events()[1], {"name": "modem0", "session": 2, "reason": "changed"})
        # the modem's session is used as it is: nothing was stopped
        self.assertEqual(self.dev.requests(SVC_WDS, WDS_STOP_NETWORK), [])
        self.assertIn("changed the session settings, address 192.0.2.20 -> 198.51.100.40",
                      self.env.uqmid_output())

    def test_new_address_after_packet_service_indication(self):
        self.go_live()
        self.new_settings()
        # connected, 3GPP, LTE: the modem's own reconnect
        self.dev.cmd(cmd="indicate", service=SVC_WDS, message=WDS_PACKET_SERVICE_STATUS,
                     tlvs=[[0x01, "0200"]])
        self.assertEqual(self.wait_address("198.51.100.40")["session"], 2)

    def test_new_address_without_indication(self):
        # no indication at all: the check every 30 seconds finds it
        self.go_live()
        self.new_settings()
        self.assertEqual(self.wait_address("198.51.100.40", timeout=40)["session"], 2)

    def test_same_settings_keep_the_session(self):
        self.go_live()
        before = len(self.dev.requests(SVC_WDS, WDS_GET_CURRENT_SETTINGS))
        for _ in range(3):
            self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM,
                         tlvs=SERVING_SYSTEM)
        wait_for(lambda: len(self.dev.requests(SVC_WDS, WDS_GET_CURRENT_SETTINGS)) > before,
                 timeout=10, what="a session check")
        time.sleep(1)
        # indications close together give one check
        self.assertEqual(len(self.dev.requests(SVC_WDS, WDS_GET_CURRENT_SETTINGS)), before + 1)
        status = self.call("status")
        self.assertEqual((status["session"], status["ipv4"]["address"]), (1, "192.0.2.20"))
        self.assertEqual(len(self.session_events()), 1)

    def test_check_refused_starts_again(self):
        # a modem that answers the check with an error has no session
        self.go_live()
        first = set(self.sessions())
        self.dev.cmd(cmd="respond", service=SVC_WDS, message=WDS_GET_CURRENT_SETTINGS,
                     result=1, error=0x0f, replace=True)
        self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM, tlvs=SERVING_SYSTEM)
        wait_for(lambda: self.call("status")["last_error"] == "Failed to get the current settings",
                 timeout=10, what="the failed check")
        self.new_settings()
        wait_for(lambda: self.sessions() and set(self.sessions()) != first, timeout=20,
                 what="a new session")
        self.assertEqual(self.wait_address("198.51.100.40", timeout=20)["session"], 2)

    def test_check_without_answer_keeps_the_session(self):
        self.go_live()
        self.dev.cmd(cmd="drop", service=SVC_WDS, message=WDS_GET_CURRENT_SETTINGS)
        self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM, tlvs=SERVING_SYSTEM)
        wait_for(lambda: "no answer to get current settings" in self.env.uqmid_output(),
                 timeout=30, what="the request timing out")
        status = self.call("status")
        self.assertEqual((status["state"], status["connected"], status["session"]), ("live", True, 1))


def ipv6_settings(address, gateway, prefix=64):
    """IPv6 get current settings TLVs as in the fixture: address and
    gateway with their prefix length, the fixture's DNS, MTU and family"""
    def addr(a):
        return ipaddress.IPv6Address(a).packed.hex() + "%02x" % prefix
    return [[37, addr(address)], [38, addr(gateway)], [39, "20010db8000000000000000000000053"],
            [41, "dc050000"], [43, "06"]]


class IPv6SessionChange(SessionBase):
    """The DW5821E gives the IPv6 session the same /64 with a new interface
    identifier and a new gateway in every get current settings answer
    (hardware test of 2026-12-12, release 2026.12.12: wwan restarted every
    10 to 30 seconds). Only a new prefix or prefix length is a new IPv6
    session; the address of the session's start stays in status."""

    FIRST = {"address": "2001:db8:1::20", "prefix": 64, "gateway": "2001:db8:1::1",
             "dns": ["2001:db8::53"], "mtu": 1500}

    def go_live(self):
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        status = wait_for(lambda: self.call("status")["connected"] and "ipv6" in self.call("status")
                          and self.call("status"), what="both families in status")
        self.assertEqual((status["session"], status["ipv6"]), (1, self.FIRST))
        # from now on the IPv4 answer stays and IPv6 answers come in order
        self.dev.cmd(cmd="respond", service=SVC_WDS, message=WDS_GET_CURRENT_SETTINGS,
                     tlvs=ipv4_settings("140200c0", "150200c0"), replace=True)

    def answer_ipv6(self, address, gateway, prefix=64):
        self.dev.cmd(cmd="respond", service=SVC_WDS, message=WDS_GET_CURRENT_SETTINGS,
                     tlvs=ipv6_settings(address, gateway, prefix), ip_family=6)

    def check(self):
        """one session check, both families answered"""
        before = len(self.dev.requests(SVC_WDS, WDS_GET_CURRENT_SETTINGS))
        self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM, tlvs=SERVING_SYSTEM)
        wait_for(lambda: len(self.dev.requests(SVC_WDS, WDS_GET_CURRENT_SETTINGS)) >= before + 2,
                 timeout=10, what="a session check")
        time.sleep(0.5)

    def new_identifiers(self, n=3, then=None):
        """n answers with the same 2001:db8:1::/64, a new interface
        identifier and gateway each time, then the answer then (address,
        gateway) if given; one check for each (the last answer stays)"""
        answers = [("2001:db8:1::a%d:%x" % (i, 0x1000 + i), "fe80::%x" % (0xb0 + i)) for i in range(n)]
        if then:
            answers.append(then)
        for address, gateway in answers:
            self.answer_ipv6(address, gateway)
        for _ in answers:
            self.check()

    def session_events(self):
        return [d for _, d in self.log.events(SESSION_EVENT)]

    def test_new_interface_identifier_keeps_the_session(self):
        self.go_live()
        self.new_identifiers()
        self.assertNotIn("changed the session settings", self.env.uqmid_output())
        status = self.call("status")
        self.assertEqual((status["state"], status["connected"], status["session"]), ("live", True, 1))
        self.assertEqual(status["ipv6"], self.FIRST)
        self.assertEqual(status["ipv4"]["address"], "192.0.2.20")
        self.assertEqual(len(self.session_events()), 1)
        self.assertEqual(self.dev.requests(SVC_WDS, WDS_STOP_NETWORK), [])

    def test_new_prefix_is_a_new_session(self):
        self.go_live()
        self.new_identifiers(2, then=("2001:db8:2::20", "2001:db8:2::1"))
        status = wait_for(lambda: self.call("status").get("ipv6", {}).get("address") == "2001:db8:2::20"
                          and self.call("status"), timeout=10, what="the new prefix in status")
        # the new interface identifiers before were no new sessions
        self.assertEqual(status["session"], 2)
        self.assertEqual(status["ipv6"], {"address": "2001:db8:2::20", "prefix": 64,
                                          "gateway": "2001:db8:2::1", "dns": ["2001:db8::53"],
                                          "mtu": 1500})
        self.assertEqual(status["ipv4"]["address"], "192.0.2.20")
        wait_for(lambda: len(self.session_events()) == 2, what="second session event")
        self.assertEqual(self.session_events()[1], {"name": "modem0", "session": 2, "reason": "changed"})
        self.assertIn("IPv6: the modem changed the session settings, address 2001:db8:1::20 -> 2001:db8:2::20",
                      self.env.uqmid_output())
        self.assertEqual(self.env.uqmid_output().count("changed the session settings"), 1)
        # the same new prefix again is the same session
        self.check()
        self.assertEqual(self.call("status")["session"], 2)


class DownThenUp(SessionBase):
    """ifup on a live interface: netifd runs the teardown (down) and the
    setup (up) right after it. Until the modem answered the stop, status
    must not say live, or the setup takes the old session (hardware test of
    2026-12-12: wwan_4 got no address)."""

    def test_status_is_not_live_until_stopped(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        # the modem does not answer the stop
        self.dev.cmd(cmd="drop", service=SVC_WDS, message=WDS_STOP_NETWORK)
        self.call("down")
        status = self.call("status")
        self.assertEqual(status["state"], "stop_iface")
        self.assertFalse(status["connected"])
        self.assertNotIn("ipv4", status)
        # the stop is taken as done after 10 seconds
        self.wait_state("REGISTERED", timeout=20)

    def test_up_right_after_down_gets_a_new_session(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        wait_for(lambda: self.call("status")["connected"], what="connected")
        first = set(self.sessions())
        self.dev.cmd(cmd="delay", ms=300)
        self.call("down")
        self.call("up")
        # live here was the old session: a setup that waits for live took
        # it while it was being stopped
        self.assertNotEqual(self.call("status")["state"], "live")
        status = wait_for(lambda: self.call("status")["connected"] and self.call("status"),
                          timeout=20, what="the new session")
        self.assertEqual(status["session"], 2)
        self.assertTrue(self.sessions() and not set(self.sessions()) & first, self.sessions())


SIM_EVENT = MODEM + ".sim"


class SimReady(SessionBase):
    def test_ready_event(self):
        wait_for(lambda: self.log.events(SIM_EVENT), what="sim event")
        name, data = self.log.events(SIM_EVENT)[-1]
        self.assertEqual(data, {"name": "modem0", "state": "ready", "pin_retries": 3, "puk_retries": 10})


class SimLocked(SessionBase):
    """The SIM asks for a PIN; uqmid tries a configured PIN once."""

    lock = {}

    def before_add(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", puk="12345678", **self.lock)

    def sim_events(self):
        return [d["state"] for _, d in self.log.events(SIM_EVENT)]

    def wait_sim(self, state, timeout=5):
        wait_for(lambda: self.sim_events() and self.sim_events()[-1] == state, timeout=timeout,
                 what="sim event %s (got %s)" % (state, self.sim_events()))

    def test_waits_for_a_pin(self):
        self.wait_sim("pin_required")
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 3)
        self.assertEqual(self.call("dump")["sim_state_name"], "FAIL_PIN_REQUIRED")

    def test_configured_pin_unlocks(self):
        self.wait_sim("pin_required")
        self.call("configure", {"apn": "internet.example", "pin": "1234"})
        self.wait_sim("ready")
        self.assertEqual(self.dev.cmd(cmd="sim")["state"], "ready")
        self.call("up")
        self.wait_state("LIVE", timeout=20)

    def test_wrong_pin_is_tried_once(self):
        self.wait_sim("pin_required")
        self.call("configure", {"pin": "0000"})
        wait_for(lambda: self.dev.cmd(cmd="sim")["pin_retries"] == 2, what="one PIN try")
        with self.assertRaises(AssertionError):
            wait_for(lambda: self.dev.cmd(cmd="sim")["pin_retries"] < 2, timeout=2)
        self.assertEqual(self.call("dump")["sim_state_name"], "FAIL_PIN_REQUIRED")
        # the right PIN still works afterwards
        self.call("configure", {"pin": "1234"})
        self.wait_sim("ready")


class SimBlocked(SimLocked):
    lock = {"state": "puk_required"}

    def test_waits_for_a_pin(self):
        self.wait_sim("puk_required")

    test_configured_pin_unlocks = None
    test_wrong_pin_is_tried_once = None

    def test_puk_sets_a_new_pin(self):
        self.wait_sim("puk_required")
        self.call("configure", {"pin": "4321", "puk": "12345678"})
        self.wait_sim("ready")
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 3)



# a slot power cycle takes about 8 s: 3 s off, 5 s for the card to start
POWER_CYCLE_S = 15


class SimAbsent(SimLocked):
    """No usable card: uqmid powers the slot off and on once (as qmi.sh)."""

    card = {"state": "absent"}
    reason = "No SIM"
    sim_state_name = "NO_SIM_PRESENT"

    def before_add(self):
        self.dev.cmd(cmd="sim_card", **self.card)

    def cycles(self):
        return self.dev.cmd(cmd="sim")["power_cycles"]

    test_waits_for_a_pin = None
    test_configured_pin_unlocks = None
    test_wrong_pin_is_tried_once = None

    def test_power_cycles_once(self):
        self.wait_sim("absent", timeout=POWER_CYCLE_S)
        self.assertEqual(self.cycles(), 1)
        self.assertEqual(self.call("dump")["sim_state_name"], self.sim_state_name)
        with self.assertRaises(AssertionError):
            wait_for(lambda: self.cycles() > 1, timeout=2)
        # up looks again, once, and the modem says why it waits
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        wait_for(lambda: self.cycles() == 2, timeout=POWER_CYCLE_S, what="second power cycle")
        wait_for(lambda: self.call("status")["last_error"] == self.reason, timeout=POWER_CYCLE_S,
                 what="last_error %r" % self.reason)
        self.assertEqual(self.call("status")["state"], "wait_uim")

    def test_up_checks_again(self):
        self.wait_sim("absent", timeout=POWER_CYCLE_S)
        # the modem only sees the new card after a power cycle
        self.dev.cmd(cmd="sim_card", state="absent", after_power_cycle="ready")
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_sim("ready", timeout=POWER_CYCLE_S)
        self.assertEqual(self.cycles(), 2)
        self.wait_state("LIVE", timeout=20)
        self.assertEqual(self.call("status")["last_error"], "")

    def test_card_inserted(self):
        self.wait_sim("absent", timeout=POWER_CYCLE_S)
        self.dev.cmd(cmd="sim_card", state="ready", indicate=True)
        self.wait_sim("ready")
        self.assertEqual(self.call("status")["last_error"], "")


class SimRecovers(SimAbsent):
    """The card shows up after the power cycle."""

    card = {"state": "absent", "after_power_cycle": "ready"}

    test_power_cycles_once = None
    test_up_checks_again = None
    test_card_inserted = None

    def test_power_cycle_brings_the_card(self):
        self.wait_sim("ready", timeout=POWER_CYCLE_S)
        self.assertEqual(self.sim_events(), ["ready"])
        self.assertEqual(self.cycles(), 1)


class SimIllegal(SimRecovers):
    """An application stuck in the illegal state, as qmi.sh handles it."""

    card = {"state": "illegal", "after_power_cycle": "ready"}


class SimError(SimAbsent):
    """A card in error that a power cycle does not fix."""

    card = {"state": "error"}
    reason = "SIM error"
    sim_state_name = "FAILED"

    test_up_checks_again = None
    test_card_inserted = None

    def wait_sim(self, state, timeout=5):
        # this card is reported as error, not absent
        super().wait_sim("error" if state == "absent" else state, timeout)


class SimRemoved(SimAbsent):
    """A card removed while the modem uses it."""

    card = {"state": "ready"}

    test_power_cycles_once = None
    test_up_checks_again = None
    test_card_inserted = None

    def test_card_removed(self):
        self.wait_sim("ready")
        self.dev.cmd(cmd="sim_card", state="absent", indicate=True)
        self.wait_sim("absent", timeout=POWER_CYCLE_S)
        self.assertEqual(self.cycles(), 1)
        self.dev.cmd(cmd="sim_card", state="ready", indicate=True)
        self.wait_sim("ready")


# not registered, CS and PS detached, 3GPP, no radio: the radio is off or
# out of coverage
NOT_REGISTERED = [[0x01, "0002020100"]]


class SessionCoverageBack(SessionChange):
    """Hardware test of 2026-12-12: the radio was off for 20 s. uqmid
    retried with a growing backoff; the radio came back at 15:30:26 and the
    next try was at 15:30:38. A reconnect that waits starts at once when
    the modem registers again after it said it was not registered."""

    def radio(self, value):
        self.call("dms_set_operating_mode", {"value": value})

    def serving(self, tlvs):
        self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM, tlvs=tlvs)

    def test_registered_again_reconnects_at_once(self):
        self.go_live()
        self.radio("low_power")
        self.serving(NOT_REGISTERED)
        wait_for(lambda: "Reconnecting in 8 seconds" in self.env.uqmid_output(), timeout=20,
                 what="a backoff of 8 s")
        self.radio("online")
        start = time.monotonic()
        self.serving(SERVING_SYSTEM)
        self.wait_state("LIVE", timeout=5)
        self.assertLess(time.monotonic() - start, 3)
        self.assertIn("Registered again, reconnecting now", self.env.uqmid_output())

    def test_backoff_starts_over_after_coverage_is_back(self):
        self.go_live()
        self.radio("low_power")
        self.serving(NOT_REGISTERED)
        wait_for(lambda: "Reconnecting in 4 seconds" in self.env.uqmid_output(), timeout=15,
                 what="a backoff of 4 s")
        self.radio("online")
        self.serving(SERVING_SYSTEM)
        self.wait_state("LIVE", timeout=5)
        out = len(self.env.uqmid_output())
        self.radio("low_power")
        wait_for(lambda: "Reconnecting in 1 seconds" in self.env.uqmid_output()[out:], timeout=10,
                 what="the backoff starting at 1 s again")

    def test_registered_without_loss_keeps_backoff(self):
        # the network refuses the call while the modem stays registered:
        # a registered indication does not cut the backoff short
        self.go_live()
        self.radio("low_power")
        wait_for(lambda: "Reconnecting in 2 seconds" in self.env.uqmid_output(), timeout=10,
                 what="a backoff of 2 s")
        self.serving(SERVING_SYSTEM)
        wait_for(lambda: "Reconnecting in 4 seconds" in self.env.uqmid_output(), timeout=10,
                 what="a backoff of 4 s")
        self.assertNotIn("Registered again", self.env.uqmid_output())


NAS_ATTACH_DETACH = 0x0023
DMS_SET_OPERATING_MODE = 0x002E
SVC_DMS = 2
# the DW5821E while it is not attached: call manager, no service
NO_SERVICE = [3, 2001]
# registered, but the packet switched domain is detached
SERVING_DETACHED = [[0x01, "010102020108"]]


class FamilyWithoutService(SessionBase):
    """Router test of 2026-12-28: after Reconnect Modem, IPv4 was asked for
    before the modem was attached and refused (verbose 3/2001, no service);
    IPv6, asked for in the same moment, waited and came up. uqmid went live
    without IPv4 and never asked for it again."""

    families = DualStack.families

    def go_dual(self):
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)

    def test_family_refused_without_service_is_started_again(self):
        self.dev.cmd(cmd="refuse_family", family=4, verbose=NO_SERVICE, count=1)
        self.go_dual()
        self.assertEqual(self.families(), [4, 6])
        wait_for(lambda: self.call("status")["connected"], what="status connected")
        status = self.call("status")
        self.assertIn("ipv4", status)
        self.assertIn("ipv6", status)
        self.assertEqual((status["session"], status["last_error"]), (1, ""))

    def test_no_endless_tries(self):
        self.dev.cmd(cmd="refuse_family", family=4, verbose=NO_SERVICE)
        self.go_dual()
        self.assertEqual(self.families(), [6])
        self.assertTrue(self.call("status")["last_error"].startswith("IPv4: "))

    def test_family_the_network_refuses_is_not_tried_again(self):
        # 6/33: 3GPP, requested service option not subscribed
        self.dev.cmd(cmd="refuse_family", family=6, verbose=[6, 33])
        self.go_dual()
        self.assertEqual(self.families(), [4])
        self.assertEqual(len(self.dev.requests(SVC_WDS, 0x0020)), 2)


class AddressEvent(SessionBase):
    """The address event tells of a family that is up while the other one is
    still starting: the DW5821E starts IPv6 0.5 s after IPv4."""

    def addresses(self):
        return [d for _, d in self.log.events(MODEM + ".address")]

    def test_ipv4_is_told_before_ipv6_is_up(self):
        self.dev.cmd(cmd="hold_family", family=6)
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        wait_for(self.addresses, timeout=20, what="the address event")
        self.assertEqual(self.addresses(), [{"name": "modem0", "family": "ipv4",
                                             "address": "192.0.2.20", "session": 1}])
        # status still waits for every family, as documented
        status = self.call("status")
        self.assertEqual((status["state"], status["connected"]), ("start_iface", False))
        self.dev.cmd(cmd="hold_family")
        self.wait_state("LIVE")
        wait_for(lambda: self.call("status")["connected"], what="status connected")
        self.assertEqual(self.call("status")["session"], 1)
        self.assertEqual(len(self.addresses()), 1)

    def test_no_event_for_a_single_family(self):
        self.call("configure", {"apn": "internet.example"})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        wait_for(lambda: self.call("status")["connected"], what="status connected")
        self.assertEqual(self.addresses(), [])


class Reregister(SessionBase):
    """reregister: detach from the network and attach again with the radio
    on, for a new registration (QMI NAS "Attach Detach")."""

    go_live = SessionChange.go_live

    def actions(self):
        """the actions of the attach detach requests so far"""
        return [dict(r["tlvs"])[0x10] for r in self.dev.requests(SVC_NAS, NAS_ATTACH_DETACH)]

    def radio_requests(self):
        return self.dev.requests(SVC_DMS, DMS_SET_OPERATING_MODE)

    def test_new_session_with_the_radio_on(self):
        self.go_live()
        first = set(self.sessions())
        radio = len(self.radio_requests())
        start = time.monotonic()
        self.call("reregister")
        wait_for(lambda: self.sessions() and set(self.sessions()) != first, timeout=5,
                 what="a new session")
        # at once, not after the backoff of a dropped session
        self.assertLess(time.monotonic() - start, 0.9)
        self.wait_state("LIVE")
        self.assertEqual(self.actions(), ["02", "01"])
        self.assertEqual(len(self.radio_requests()), radio)
        wait_for(lambda: self.call("status")["connected"], what="status connected")
        self.assertEqual(self.call("status")["session"], 2)

    def test_waits_for_the_attach(self):
        # start network before the modem is attached would be refused
        self.go_live()
        self.dev.cmd(cmd="attach_auto", on=False)
        starts = len(self.dev.requests(SVC_WDS, 0x0020))
        self.call("reregister")
        self.wait_state("REREGISTER")
        time.sleep(0.5)
        self.dev.cmd(cmd="indicate", service=SVC_NAS, message=NAS_SERVING_SYSTEM, tlvs=SERVING_DETACHED)
        time.sleep(0.5)
        self.assertEqual(self.state(), "REREGISTER")
        self.assertEqual(self.call("status")["state"], "reregister")
        self.assertEqual(len(self.dev.requests(SVC_WDS, 0x0020)), starts)
        self.dev.cmd(cmd="attach")
        self.wait_state("LIVE", timeout=5)
        self.assertEqual(len(self.dev.requests(SVC_WDS, 0x0020)), starts + 1)

    def test_radio_off_and_on_when_the_modem_does_not_attach(self):
        # a modem that stays detached must not stay without internet
        self.go_live()
        self.dev.cmd(cmd="attach_auto", on=False)
        radio = len(self.radio_requests())
        self.call("reregister")
        wait_for(lambda: len(self.actions()) >= 3, timeout=15, what="a second attach")
        wait_for(lambda: len(self.radio_requests()) > radio, timeout=25, what="the radio off")
        self.dev.cmd(cmd="attach")
        self.wait_state("LIVE", timeout=25)

    def test_refused_detach_keeps_the_session(self):
        self.go_live()
        first = self.sessions()
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_ATTACH_DETACH, result=1, error=0x5e)
        self.call("reregister", rc=UBUS_STATUS_NOT_SUPPORTED)
        self.assertEqual(self.state(), "LIVE")
        self.assertEqual(self.sessions(), first)
        self.assertTrue(self.call("status")["connected"])

    def test_attaches_when_the_session_was_being_stopped(self):
        # the answer to the detach comes while the modem stops the session
        self.go_live()
        self.dev.cmd(cmd="delay", ms=300)
        self.dev.cmd(cmd="drop", service=SVC_WDS, message=0x0021, count=1)
        again = threading.Thread(target=self.call, args=("reregister",))
        again.start()
        time.sleep(0.1)
        self.call("down")
        self.call("up")
        self.assertEqual(self.state(), "STOP_IFACE")
        again.join()
        self.dev.cmd(cmd="delay", ms=0)
        wait_for(lambda: self.actions() == ["02", "01"], timeout=2, what="the attach")
        self.wait_state("LIVE", timeout=5)

    def test_without_up_there_is_no_session_after_it(self):
        self.go_live()
        self.call("down")
        self.wait_state("REGISTERED")
        self.call("reregister")
        wait_for(lambda: self.actions() == ["02", "01"], what="detach and attach")
        self.wait_state("REGISTERED")
        time.sleep(0.5)
        self.assertEqual(self.sessions(), {})

    def test_radio_on_again_without_up(self):
        # the radio must not stay off because nobody asked for a session
        self.go_live()
        self.call("down")
        self.wait_state("REGISTERED")
        self.dev.cmd(cmd="attach_auto", on=False)
        radio = len(self.radio_requests())
        self.call("reregister")
        wait_for(lambda: len(self.radio_requests()) > radio, timeout=25, what="the radio off")
        self.wait_state("REGISTERED", timeout=25)
        self.assertEqual(self.radio_requests()[-1]["tlvs"][0][1], "00")
        self.assertEqual(self.sessions(), {})

    def test_without_autoconnect_the_session_starts_again(self):
        # the modem says that the session ended before it answers the detach
        self.call("configure", {"apn": "internet.example", "autoconnect": False})
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        self.call("reregister")
        wait_for(lambda: self.call("status")["session"] == 2, timeout=5, what="a new session")

    def test_packet_service_event_of_the_detach(self):
        # listeners see the session end, whatever comes first
        for first in (False, True):
            with self.subTest(answer_first=first):
                self.dev.cmd(cmd="detach_answer_first", on=first)
                self.go_live()
                ended = lambda: [d for _, d in self.log.events(MODEM + ".packet_service")
                                 if not d["connected"]]
                before = len(ended())
                self.call("reregister")
                wait_for(lambda: len(ended()) > before, timeout=5, what="the packet_service event")
                self.assertEqual((ended()[-1]["verbose_type"], ended()[-1]["verbose_reason"]), (3, 1028))
                self.wait_state("LIVE", timeout=5)

    def test_attached_already(self):
        # NO_EFFECT to the attach: no radio off and on
        self.go_live()
        radio = len(self.radio_requests())
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_ATTACH_DETACH, result=1, error=0x1a)
        self.call("reregister")
        self.wait_state("LIVE", timeout=5)
        self.assertEqual(self.actions(), ["02", "01"])
        self.assertEqual(len(self.radio_requests()), radio)

    def test_late_answer_of_the_start_before(self):
        # IPv6 was still starting: its answer, a refusal, comes when the
        # new sessions start and is not theirs
        self.dev.cmd(cmd="hold_family", family=6)
        self.call("configure", {"apn": "internet.example", "pdptype": "ipv4v6"})
        self.call("up")
        wait_for(lambda: self.dev.requests(SVC_WDS, 0x0020)[1:], timeout=20, what="two starts")
        self.dev.cmd(cmd="attach_auto", on=False)
        self.call("reregister")
        self.wait_state("REREGISTER")
        self.dev.cmd(cmd="attach")
        wait_for(lambda: len(self.dev.requests(SVC_WDS, 0x0020)) == 4, timeout=5, what="two new starts")
        self.dev.cmd(cmd="answer_held", error=0x0e, count=1)
        time.sleep(0.5)
        self.assertEqual(self.state(), "START_IFACE")
        self.dev.cmd(cmd="hold_family")
        self.wait_state("LIVE")
        self.assertEqual(DualStack.families(self), [4, 6])

    def test_refused_while_not_registered(self):
        self.call("reregister", rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.assertEqual(self.actions(), [])


NAS_GET_HOME_NETWORK = 0x0025
WDS_START_NETWORK, WDS_MODIFY_PROFILE = 0x0020, 0x0028
APN, FULL = "internet.example", "internet.example.mnc001.mcc001.gprs"


class Renew(SessionBase):
    """renew: a new data connection without a new registration. The modem
    keeps the connection it registered with as long as the APN is the same
    text, so the session starts under the APN's full name, with the operator
    identifier behind it. That connection ends with its session."""

    def setUp(self):
        super().setUp()
        # MCC 1, MNC 1, no description
        self.dev.cmd(cmd="respond", service=SVC_NAS, message=NAS_GET_HOME_NETWORK,
                     tlvs=[[0x01, "0100010000"]], replace=True)

    def go_live(self, **config):
        self.call("configure", dict({"apn": APN}, **config))
        self.call("up")
        self.wait_state("LIVE", timeout=20)
        wait_for(lambda: self.call("status")["connected"], what="status connected")

    def apns(self, message=WDS_START_NETWORK):
        return [bytes.fromhex(dict(r["tlvs"])[0x14]).decode() for r in self.dev.requests(SVC_WDS, message)]

    def renew(self):
        session = self.call("status")["session"]
        self.call("renew")
        wait_for(lambda: self.call("status")["connected"] and self.call("status")["session"] == session + 1,
                 timeout=5, what="a new session")

    def test_starts_under_the_full_name(self):
        self.go_live()
        radio = len(self.dev.requests(SVC_DMS, DMS_SET_OPERATING_MODE))
        first = set(self.sessions())
        start = time.monotonic()
        self.renew()
        self.assertLess(time.monotonic() - start, 0.9)
        self.assertFalse(first & set(self.sessions()))
        self.renew()
        self.renew()
        # never the configured name again: that is the connection of the
        # registration, as old as before
        self.assertEqual(self.apns(), [APN, FULL, FULL, FULL])
        # which the profile keeps
        self.assertEqual(self.apns(WDS_MODIFY_PROFILE), [APN])
        # neither the radio nor the registration
        self.assertEqual(len(self.dev.requests(SVC_DMS, DMS_SET_OPERATING_MODE)), radio)
        self.assertEqual(self.dev.requests(SVC_NAS, NAS_ATTACH_DETACH), [])

    def test_both_families(self):
        self.go_live(pdptype="ipv4v6")
        self.renew()
        self.assertEqual(self.apns(), [APN, APN, FULL, FULL])
        self.assertEqual(DualStack.families(self), [4, 6])

    def test_refused_name_goes_back_at_once(self):
        self.go_live(autoconnect=False)
        self.dev.cmd(cmd="refuse_apn", end=".gprs")
        start = time.monotonic()
        self.renew()
        self.assertLess(time.monotonic() - start, 0.9)
        self.assertEqual(self.apns(), [APN, FULL, APN])
        # and is not tried again: the session stays
        first = self.sessions()
        self.call("renew", rc=UBUS_STATUS_NOT_SUPPORTED)
        self.assertEqual(self.sessions(), first)

    def test_goes_back_when_one_family_is_lost(self):
        self.go_live(pdptype="ipv4v6")
        self.dev.cmd(cmd="refuse_family", family=6, count=1)
        self.renew()
        self.assertEqual(self.apns(), [APN, APN, FULL, FULL, APN, APN])
        self.assertEqual(DualStack.families(self), [4, 6])

    def test_reconnect_keeps_the_name(self):
        self.go_live()
        self.renew()
        self.dev.cmd(cmd="drop_session")
        wait_for(lambda: self.call("status")["session"] == 3, timeout=10, what="the reconnect")
        self.assertEqual(self.apns()[-1], FULL)

    def test_reconnect_leaves_a_name_the_network_refuses(self):
        # another network than the one that took it, say
        self.go_live()
        self.renew()
        self.dev.cmd(cmd="refuse_apn", end=".gprs")
        self.dev.cmd(cmd="drop_session")
        wait_for(lambda: self.call("status")["session"] == 3, timeout=10, what="the reconnect")
        self.assertEqual(self.apns()[-2:], [FULL, APN])

    def test_goes_on_until_there_is_service(self):
        # the user's session, also without autoconnect
        self.go_live(autoconnect=False)
        self.dev.cmd(cmd="refuse_family", family=4, verbose=[3, 2001])  # no service
        self.call("renew")
        wait_for(lambda: "Reconnecting in" in self.env.uqmid_output(), what="another try")
        self.dev.cmd(cmd="refuse_family", family=None)
        self.wait_state("LIVE", timeout=5)
        # and the name was not refused
        self.renew()

    def test_down_ends_it(self):
        self.go_live(autoconnect=False)
        self.dev.cmd(cmd="refuse_family", family=4, verbose=[3, 2001])  # no service
        self.call("renew")
        wait_for(lambda: "Reconnecting in" in self.env.uqmid_output(), what="another try")
        self.call("down")
        self.call("up")
        self.wait_state("REGISTERED")
        tries = self.env.uqmid_output().count("Reconnecting in")
        time.sleep(1.5)
        self.assertEqual(self.env.uqmid_output().count("Reconnecting in"), tries)

    def test_not_while_registering_again(self):
        self.go_live()
        self.dev.cmd(cmd="delay", ms=300)
        again = threading.Thread(target=self.call, args=("reregister",))
        again.start()
        time.sleep(0.1)
        self.call("renew", rc=UBUS_STATUS_INVALID_ARGUMENT)
        again.join()
        self.dev.cmd(cmd="delay", ms=0)
        wait_for(lambda: self.call("status")["session"] == 2, timeout=10, what="a new session")

    def test_new_apn_is_asked_for_as_configured(self):
        self.go_live()
        self.renew()
        self.call("configure", {"apn": "second.example"})
        self.call("down")
        self.wait_state("REGISTERED")
        self.call("up")
        self.wait_state("LIVE")
        self.assertEqual(self.apns()[-1], "second.example")

    def test_without_a_full_name(self):
        for apn in ("", FULL, "a" * 90):
            with self.subTest(apn=apn):
                self.go_live(apn=apn)
                first = self.sessions()
                self.call("renew", rc=UBUS_STATUS_NOT_SUPPORTED)
                self.assertEqual(self.sessions(), first)
                self.call("down")
                self.wait_state("REGISTERED")

    def test_without_a_session(self):
        self.call("renew", rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.go_live()
        self.call("down")
        self.wait_state("REGISTERED")
        self.call("renew", rc=UBUS_STATUS_INVALID_ARGUMENT)


class DetachedByTheNetwork(SessionBase):
    """The network detached the modem (XL does every 2 hours): it stays
    registered, and the reconnect starts as soon as it is attached again."""

    go_live = SessionChange.go_live

    def test_reconnects_when_attached_again(self):
        self.go_live()
        self.dev.cmd(cmd="attach", on=False)
        wait_for(lambda: "Reconnecting in 4 seconds" in self.env.uqmid_output(), timeout=15,
                 what="a backoff of 4 s")
        start = time.monotonic()
        self.dev.cmd(cmd="attach")
        self.wait_state("LIVE", timeout=5)
        self.assertLess(time.monotonic() - start, 2)


if __name__ == "__main__":
    unittest.main()
