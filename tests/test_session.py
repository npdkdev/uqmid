# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 1: the data session as the protocol handler drives it.

configure only stores the settings, up starts the session and down stops it
and keeps the modem registered. status reports the session; a session the
network drops comes back by itself. All values come from the made-up modem
in fixtures/default-modem.json.

Tested against the fake device only.
"""

import os
import unittest

from harness import EnvTestCase, wait_for

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEM = os.path.join(HERE, "fixtures", "default-modem.json")

UBUS_STATUS_INVALID_ARGUMENT = 2
UBUS_STATUS_CONNECTION_FAILED = 10
MODEM = "uqmid.modem.modem0"
STATE_EVENT = MODEM + ".state"
PACKET_EVENT = MODEM + ".packet_service"
DMS_OPMODE_ONLINE = 0


class SessionBase(EnvTestCase):
    def setUp(self):
        super().setUp()
        self.dev = self.env.fake_device(fixtures=[DEFAULT_MODEM])
        self.env.start_uqmid()
        self.log = self.env.listen("uqmid.*")
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "modem0", "device": self.dev.path})
        self.assertEqual(rc, 0)
        self.wait_state("POWEROFF")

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


if __name__ == "__main__":
    unittest.main()
