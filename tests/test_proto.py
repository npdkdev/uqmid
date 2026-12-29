# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 3: the netifd protocol handlers proto uqmid and the qmi.sh hand-over.

The handlers run under busybox sh (bash when busybox is missing) with
tests/netifd/ standing in for netifd: netifd-proto.sh records what the
handler hands to netifd, and the ubus and uqmi commands record their
calls. ubus calls to uqmid go to the real uqmid on the fake device. Old
"proto qmi" configs are run through qmi.sh, which must never run uqmi.

Tested against the fake device only; the router cases are in
docs/hardware-test.md ("Phase 3: phase3-proto").
"""

import json
import os
import threading
import shutil
import subprocess
import time
import unittest

from harness import DEPS, REPO, EnvTestCase, find_tool, missing, wait_for

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEM = os.path.join(HERE, "fixtures", "default-modem.json")
SHIM = os.path.join(HERE, "netifd")

# the options of OpenWrt 24.10's qmi.sh, in its order, with their types
QMI_OPTIONS = [
    ["device", "string"], ["apn", "string"], ["v6apn", "string"],
    ["auth", "string"], ["username", "string"], ["password", "string"],
    ["pincode", "string"], ["delay", "int"], ["modes", "string"],
    ["pdptype", "string"], ["profile", "int"], ["v6profile", "int"],
    ["dhcp", "boolean"], ["dhcpv6", "boolean"], ["sourcefilter", "boolean"],
    ["delegate", "boolean"], ["autoconnect", "boolean"], ["plmn", "int"],
    ["timeout", "int"], ["mtu", "int"], ["defaultroute", "boolean"],
    ["peerdns", "boolean"], ["renew", "boolean"], ["metric", "int"],
]

# what configure gets from a config that sets nothing but the device
CONFIGURE_DEFAULTS = {
    "apn": "", "v6apn": "", "auth": "", "username": "", "password": "",
    "pin": "", "puk": "", "pdptype": "ipv4", "profile": "", "v6profile": "",
    "modes": "", "timeout": 10, "roaming": True, "autoconnect": True,
}


def shell():
    """busybox sh, as on OpenWrt; bash also runs jshn.sh (dash does not)."""
    for cmd in (["busybox", "sh"], ["bash", "--posix"]):
        if shutil.which(cmd[0]):
            return cmd
    missing("busybox or bash")


def jshn_env():
    """What jshn needs: its library path and its shell functions."""
    lib = os.path.join(DEPS, "lib")
    paths = [lib] + [p for p in os.environ.get("LD_LIBRARY_PATH", "").split(os.pathsep) if p]
    return {"JSHN_SH": jshn_sh(), "LD_LIBRARY_PATH": os.pathsep.join(paths)}


def jshn_sh():
    for p in (os.path.join(DEPS, "share", "libubox", "jshn.sh"),
              "/usr/share/libubox/jshn.sh"):
        if os.path.exists(p):
            return p
    missing("jshn.sh")


class Proto(EnvTestCase):
    """One fake modem, uqmid, and the handlers installed in a test root."""

    def setUp(self):
        super().setUp()
        self.dev = self.env.fake_device(fixtures=[DEFAULT_MODEM])
        self.start_uqmid()
        w = self.env.workdir
        self.proto_dir = os.path.join(w, "lib", "netifd", "proto")
        os.makedirs(self.proto_dir)
        shutil.copy(os.path.join(SHIM, "netifd-proto.sh"), os.path.join(w, "lib", "netifd"))
        shutil.copy(os.path.join(REPO, "uqmid", "uqmid.proto.sh"),
                    os.path.join(self.proto_dir, "uqmid.sh"))
        shutil.copy(os.path.join(REPO, "uqmid", "qmi.proto.sh"),
                    os.path.join(self.proto_dir, "qmi.sh"))
        self.watch = os.path.join(w, "lib", "netifd", "uqmid-watch.sh")
        shutil.copy(os.path.join(REPO, "uqmid", "uqmid.watch.sh"), self.watch)
        self.rundir = os.path.join(w, "run")
        self.bin = os.path.join(w, "bin")
        os.makedirs(self.bin)
        for tool in ("ubus", "uqmi"):
            shutil.copy(os.path.join(SHIM, tool), self.bin)
        self.sysfs = os.path.join(w, "sys")
        self.add_netdev(self.dev.path, "wwan0")
        self.netifd_log = os.path.join(w, "netifd.log")
        open(self.netifd_log, "w").close()
        self.shell = shell()
        self.env_vars = dict(
            os.environ,
            PATH=os.pathsep.join([self.bin, os.path.dirname(find_tool("jshn")),
                                  os.environ.get("PATH", "/usr/bin:/bin")]),
            NETIFD_LOG=self.netifd_log,
            UBUS_REAL=self.env.ubus_bin, UBUS_SOCKET=self.env.sock,
            UQMID_SYSFS=self.sysfs, UQMID_WATCH=self.watch, UQMID_RUNDIR=self.rundir,
            UQMID_NETIFD_PROTO=os.path.join(w, "lib", "netifd", "netifd-proto.sh"),
            UQMID_PROTO=os.path.join(self.proto_dir, "uqmid.sh"),
            NETIFD_STATUS_DIR=os.path.join(w, "ifstatus"),
            UQMID_UDHCPC_PIDFILE=os.path.join(w, "udhcpc.pid"))
        self.env_vars.update(jshn_env())

    def start_uqmid(self):
        self.env.start_uqmid()

    def add_netdev(self, device, ifname):
        devname = os.path.basename(os.path.realpath(device))
        os.makedirs(os.path.join(self.sysfs, "class", "usbmisc", devname,
                                 "device", "net", ifname))

    def run_proto(self, proto, cmd, config, interface="wan", timeout=120):
        """Runs the handler as netifd does: ./<proto>.sh <proto> <cmd> ..."""
        args = self.shell + ["./%s.sh" % proto, proto, cmd]
        if cmd != "dump":
            args += [interface, json.dumps(config), ""]
        start = time.monotonic()
        r = subprocess.run(args, cwd=self.proto_dir, env=self.env_vars,
                           capture_output=True, text=True, timeout=timeout)
        self.elapsed = time.monotonic() - start
        self.output = r.stdout + r.stderr
        return r.returncode

    def setup_ok(self, config, proto="qmi", interface="wan"):
        rc = self.run_proto(proto, "setup", config, interface)
        self.assertEqual(rc, 0, self.output + "\n" + self.env.uqmid_output()[-3000:])
        self.assertEqual(self.errors(), [])

    def config(self, **options):
        c = {"device": self.dev.path}
        c.update(options)
        return c

    # what the handler did, from the log
    def calls(self, name=None):
        found = []
        with open(self.netifd_log) as f:
            for line in f:
                fields = line.rstrip("\n").split("\t")
                if name is None or fields[0] == name:
                    found.append(fields[1:])
        return found

    def ubus_calls(self, obj=None, method=None):
        """[(object, method, args as dict or None)] of ubus call."""
        found = []
        for c in self.calls("ubus"):
            if c[0] != "call":
                continue
            o, m = c[1], c[2]
            a = json.loads(c[3]) if len(c) > 3 and c[3] else None
            if (obj is None or o == obj) and (method is None or m == method):
                found.append((o, m, a))
        return found

    def configure_args(self, modem="wan"):
        found = self.ubus_calls("uqmid.modem." + modem, "configure")
        self.assertEqual(len(found), 1)
        return found[0][2]

    def updates(self):
        """The netifd updates: [{"ifname", "link-up", "data", "calls": [[name, args..]]}]."""
        found = []
        cur = []
        with open(self.netifd_log) as f:
            for line in f:
                fields = line.rstrip("\n").split("\t")
                if fields[0] == "proto_init_update":
                    cur = []
                elif fields[0] == "proto_send_update":
                    u = json.loads(fields[2])
                    u["calls"] = cur
                    found.append(u)
                    cur = []
                elif fields[0].startswith("proto_add_"):
                    cur.append(fields)
        return found

    def dynamic(self):
        return [a for _, _, a in self.ubus_calls("network", "add_dynamic")]

    def errors(self):
        return [c[1:] for c in self.calls("proto_notify_error")]

    def blocked(self):
        return len(self.calls("proto_block_restart")) > 0

    def status(self, modem="wan"):
        rc, st = self.env.ubus("uqmid.modem." + modem, "status")
        self.assertEqual(rc, 0)
        return st

    def check_no_uqmi(self):
        self.assertEqual(self.calls("uqmi"), [], "uqmi was run")


class Dump(Proto):
    def dump(self, proto):
        self.assertEqual(self.run_proto(proto, "dump", None), 0, self.output)
        return json.loads(self.output)

    def test_qmi_has_the_options_of_qmi_sh(self):
        d = self.dump("qmi")
        self.assertEqual(d["name"], "qmi")
        self.assertEqual(d["config"], QMI_OPTIONS)
        self.assertTrue(d["available"])
        self.assertTrue(d["no-device"])

    def test_uqmid_has_them_and_more(self):
        d = self.dump("uqmid")
        self.assertEqual(d["name"], "uqmid")
        self.assertEqual(d["config"], QMI_OPTIONS + [["puk", "string"], ["roaming", "boolean"]])


class QmiConfigs(Proto):
    """Old proto qmi configs come up through uqmid."""

    def tearDown(self):
        self.check_no_uqmi()

    def test_ipv4_dhcp_default(self):
        self.setup_ok(self.config(apn="internet.example"))
        calls = self.ubus_calls()
        self.assertEqual([(o, m) for o, m, _ in calls], [
            ("uqmid", "list"), ("uqmid", "add_modem"),
            ("uqmid.modem.wan", "dump"), ("uqmid.modem.wan", "configure"),
            ("uqmid.modem.wan", "up")] + [("uqmid.modem.wan", "status")] * (len(calls) - 6)
            + [("network", "add_dynamic")])
        self.assertEqual(calls[1][2], {"name": "wan", "device": self.dev.path})
        want = dict(CONFIGURE_DEFAULTS, apn="internet.example")
        self.assertEqual(self.configure_args(), want)
        self.assertEqual(self.status()["state"], "live")
        self.assertTrue(self.dev.cmd(cmd="modem")["sessions"])
        ups = self.updates()
        self.assertEqual(len(ups), 1)
        self.assertEqual(ups[0]["ifname"], "wwan0")
        self.assertTrue(ups[0]["link-up"])
        self.assertEqual(ups[0]["data"], {"modem": "wan"})
        # metric 0 unless set, as qmi.sh
        self.assertEqual(self.dynamic(), [{"name": "wan_4", "ifname": "@wan", "proto": "dhcp",
                                           "metric": 0}])

    def test_ipv4_static(self):
        self.setup_ok(self.config(apn="internet.example", dhcp="0"))
        v4 = self.status()["ipv4"]
        ups = self.updates()
        self.assertEqual(len(ups), 2)
        self.assertEqual(ups[1]["calls"], [
            ["proto_add_ipv4_address", v4["address"], str(v4["prefix"])],
            ["proto_add_ipv4_route", v4["gateway"], "32"],
            ["proto_add_ipv4_route", "0.0.0.0", "0", v4["gateway"]],
        ] + [["proto_add_dns_server", d] for d in v4["dns"]])
        self.assertEqual(self.dynamic(), [])

    def test_ipv4_static_no_defaultroute_no_peerdns(self):
        self.setup_ok(self.config(dhcp="0", defaultroute="0", peerdns="0"))
        v4 = self.status()["ipv4"]
        self.assertEqual(self.updates()[1]["calls"], [
            ["proto_add_ipv4_address", v4["address"], str(v4["prefix"])],
            ["proto_add_ipv4_route", v4["gateway"], "32"]])

    def test_ipv6_static_default(self):
        self.setup_ok(self.config(apn="internet.example", pdptype="ipv6"))
        self.assertEqual(self.configure_args()["pdptype"], "ipv6")
        st = self.status()
        self.assertNotIn("ipv4", st)
        v6 = st["ipv6"]
        net = "%s/%s" % (v6["address"], v6["prefix"])
        ups = self.updates()
        self.assertEqual(len(ups), 2)
        self.assertEqual(ups[1]["calls"], [
            ["proto_add_ipv6_address", v6["address"], "128"],
            ["proto_add_ipv6_prefix", net],
            ["proto_add_ipv6_route", v6["gateway"], "128"],
            ["proto_add_ipv6_route", "::0", "0", v6["gateway"], "", "", net],
        ] + [["proto_add_dns_server", d] for d in v6["dns"]])
        self.assertEqual(self.dynamic(), [])

    def test_ipv4v6_dhcp_both(self):
        self.setup_ok(self.config(apn="internet.example", pdptype="IPv4v6", dhcpv6="1",
                                  ip4table="10", ip6table="11", metric="5",
                                  delegate="0", sourcefilter="0"))
        self.assertEqual(self.configure_args()["pdptype"], "ipv4v6")
        st = self.status()
        self.assertIn("ipv4", st)
        self.assertIn("ipv6", st)
        self.assertEqual(self.dynamic(), [
            {"name": "wan_6", "ifname": "@wan", "iface_464xlat": "0", "proto": "dhcpv6",
             "ip6table": "11", "metric": 5, "extendprefix": "1", "delegate": False,
             "sourcefilter": False},
            {"name": "wan_4", "ifname": "@wan", "proto": "dhcp", "ip4table": "10", "metric": 5},
        ])

    def test_ipv4v6_static(self):
        self.setup_ok(self.config(pdptype="ipv4v6", dhcp="0"))
        st = self.status()
        ups = self.updates()
        self.assertEqual(len(ups), 3)
        self.assertEqual(ups[1]["calls"][0], ["proto_add_ipv6_address", st["ipv6"]["address"], "128"])
        self.assertEqual(ups[2]["calls"][0],
                         ["proto_add_ipv4_address", st["ipv4"]["address"], str(st["ipv4"]["prefix"])])

    def test_ipv4v6_one_family_refused(self):
        # uqmid goes live with the family that started; so does the handler
        self.dev.cmd(cmd="refuse_family", family=6)
        self.setup_ok(self.config(pdptype="ipv4v6", dhcp="0"))
        st = self.status()
        self.assertIn("ipv4", st)
        self.assertNotIn("ipv6", st)
        self.assertEqual(len(self.updates()), 2)

    def test_every_option(self):
        self.setup_ok(self.config(
            apn="internet.example", v6apn="v6.example", auth="chap",
            username="user", password="pass", pincode="", modes="lte,umts",
            pdptype="ipv4v6", profile="2", v6profile="3", autoconnect="0",
            plmn="00101", timeout="15", mtu="1430"))
        self.assertEqual(self.configure_args(), dict(
            CONFIGURE_DEFAULTS, apn="internet.example", v6apn="v6.example",
            auth="chap", username="user", password="pass", modes="lte,umts",
            pdptype="ipv4v6", profile="2", v6profile="3", autoconnect=False,
            plmn="00101", timeout=15, mtu=1430))

    def test_plmn_0_is_automatic(self):
        self.setup_ok(self.config(plmn="0", timeout="0"))
        args = self.configure_args()
        self.assertEqual(args["plmn"], "0")
        self.assertEqual(args["timeout"], 0)

    def test_plmn_not_set_is_not_sent(self):
        # as qmi.sh: no plmn option leaves the network selection alone
        self.setup_ok(self.config())
        self.assertNotIn("plmn", self.configure_args())

    def test_values_are_passed_as_they_are(self):
        odd = "a'b\"c\\d $x `e` {f}"
        self.setup_ok(self.config(apn=odd, password=odd))
        args = self.configure_args()
        self.assertEqual(args["apn"], odd)
        self.assertEqual(args["password"], odd)

    def test_removed_option_is_cleared(self):
        self.setup_ok(self.config(apn="internet.example", username="user"))
        self.assertEqual(self.run_proto("qmi", "teardown", self.config()), 0, self.output)
        open(self.netifd_log, "w").close()
        self.setup_ok(self.config(apn="internet.example"))
        args = self.configure_args()
        self.assertEqual(args["username"], "")
        rc, dump = self.env.ubus("uqmid.modem.wan", "dump")
        self.assertEqual(dump["config_apn"], "internet.example")

    def test_through_wwan_sh(self):
        # wwan.sh sources qmi.sh with INCLUDE_ONLY, sets ctl_device to the
        # control device it found and calls proto_qmi_setup
        script = ('. ../netifd-proto.sh; init_proto wwan setup wan "$1" ""; '
                  'INCLUDE_ONLY=1; . ./qmi.sh; ctl_device="$2"; json_load "$data"; '
                  'proto_qmi_setup wan && type proto_uqmid_setup > /dev/null')
        r = subprocess.run(self.shell + ["-c", script, "wwan.sh",
                                         json.dumps({"apn": "internet.example"}), self.dev.path],
                           cwd=self.proto_dir, env=self.env_vars, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.configure_args()["apn"], "internet.example")
        self.assertEqual(self.status()["state"], "live")

    def test_teardown(self):
        self.setup_ok(self.config())
        open(self.netifd_log, "w").close()
        self.assertEqual(self.run_proto("qmi", "teardown", self.config()), 0, self.output)
        self.assertEqual([(o, m) for o, m, _ in self.ubus_calls()],
                         [("uqmid", "list"), ("uqmid.modem.wan", "down")])
        self.assertEqual(self.calls("proto_init_update"), [["*", "0"]])
        self.assertEqual(len(self.calls("proto_send_update")), 1)
        wait_for(lambda: self.status()["state"] == "registered", timeout=15,
                 what="session down")
        self.assertFalse(self.dev.cmd(cmd="modem")["sessions"])
        # the modem stays in uqmid for other users
        self.assertIn("uqmid.modem.wan", self.env.ubus_list())

    def test_setup_again_after_teardown(self):
        self.setup_ok(self.config())
        self.run_proto("qmi", "teardown", self.config())
        open(self.netifd_log, "w").close()
        self.setup_ok(self.config())
        self.assertEqual(self.ubus_calls("uqmid", "add_modem"), [])
        self.assertEqual(self.status()["state"], "live")

    def test_modem_added_before_is_used(self):
        # a modem uqmid already has (e.g. from OneManager) is used by its name
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "lte", "device": self.dev.path})
        self.assertEqual(rc, 0)
        self.setup_ok(self.config())
        self.assertEqual(self.ubus_calls("uqmid", "add_modem"), [])
        self.assertEqual(self.ubus_calls("uqmid.modem.lte", "configure")[0][2]["pdptype"], "ipv4")
        self.assertEqual(self.updates()[0]["data"], {"modem": "lte"})
        self.assertEqual(self.status("lte")["state"], "live")
        open(self.netifd_log, "w").close()
        self.run_proto("qmi", "teardown", self.config())
        self.assertEqual(len(self.ubus_calls("uqmid.modem.lte", "down")), 1)

    def test_device_through_symlink(self):
        link = os.path.join(self.env.workdir, "by-id-modem")
        os.symlink(self.dev.path, link)
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "lte", "device": self.dev.path})
        self.assertEqual(rc, 0)
        self.setup_ok(self.config(device=link))
        self.assertEqual(self.ubus_calls("uqmid", "add_modem"), [])

    def test_delay(self):
        self.setup_ok(self.config())
        quick = self.elapsed
        self.run_proto("qmi", "teardown", self.config())
        self.setup_ok(self.config(delay="3"))
        self.assertGreaterEqual(self.elapsed, 3)
        self.assertGreater(self.elapsed, quick + 2)



WDS_GET_CURRENT_SETTINGS = 0x002D
WDS_STOP_NETWORK = 0x0021
NAS_SERVING_SYSTEM = 0x0024
# 198.51.100.40/30, gateway .41, the fixture's DNS servers
NEW_V4 = [[21, "350200c0"], [22, "356433c6"], [30, "286433c6"], [32, "296433c6"],
          [33, "fcffffff"], [41, "dc050000"], [43, "04"]]


def watch_options(**given):
    """The options the setup hands to the watch, as the setup writes them."""
    o = dict(ifname="wwan0", dhcp="", dhcpv6="", defaultroute="", peerdns="", zone="")
    o.update(given)
    return ["%s=%s" % (k, o[k]) for k in ("ifname", "dhcp", "dhcpv6", "defaultroute", "peerdns", "zone")]


class NewSession(Proto):
    """netifd gets the session that uqmid has (hardware test of 2026-12-12)."""

    def new_settings(self):
        self.dev.cmd(cmd="respond", service=1, message=WDS_GET_CURRENT_SETTINGS,
                     tlvs=NEW_V4, replace=True)

    def static_address(self):
        for u in self.updates():
            for c in u["calls"]:
                if c[0] == "proto_add_ipv4_address":
                    return c[1]
        return None

    def run_watch(self, session, timeout=30):
        env = dict(self.env_vars, UQMID_WATCH_INTERVAL="0.2")
        return subprocess.run(self.shell + [self.watch, "wan", "wan", str(session)],
                              env=env, capture_output=True, text=True, timeout=timeout)

    def test_setup_starts_the_watch(self):
        self.setup_ok(self.config())
        self.assertEqual(self.calls("proto_run_command"),
                         [["wan", self.watch, "wan", "wan", "1"] + watch_options()])

    def test_ifup_on_a_live_interface(self):
        # ifup: teardown and setup right after it, while the modem is slow
        # to answer; the address that netifd gets is the new session's
        self.setup_ok(self.config(dhcp="0"))
        self.assertEqual(self.static_address(), "192.0.2.20")
        self.new_settings()
        self.dev.cmd(cmd="delay", ms=300)
        self.run_proto("qmi", "teardown", self.config(dhcp="0"))
        open(self.netifd_log, "w").close()
        self.setup_ok(self.config(dhcp="0"))
        status = self.status()
        self.assertEqual(self.static_address(), "198.51.100.40")
        self.assertEqual(self.static_address(), status["ipv4"]["address"])
        self.assertEqual(status["session"], 2)
        self.assertEqual(self.calls("proto_run_command"),
                         [["wan", self.watch, "wan", "wan", "2"] + watch_options(dhcp="0")])

    def test_ifup_with_dhcp_gets_a_new_session(self):
        self.setup_ok(self.config())
        self.dev.cmd(cmd="delay", ms=300)
        self.run_proto("qmi", "teardown", self.config())
        open(self.netifd_log, "w").close()
        self.setup_ok(self.config())
        # the DHCP interface on top was added again (on the router wan_4
        # got no address)
        self.assertEqual(len(self.dynamic()), 1)
        self.assertEqual(self.status()["session"], 2)

    def test_watch_ends_on_a_changed_session(self):
        self.setup_ok(self.config(dhcp="0"))
        self.new_settings()
        self.dev.cmd(cmd="indicate", service=3, message=NAS_SERVING_SYSTEM,
                     tlvs=[[0x01, "010101020108"]])
        r = self.run_watch(1)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("new session (1 -> 2)", r.stdout)
        with open(os.path.join(self.rundir, "wan.restart")) as f:
            self.assertEqual(f.read().strip(), "2")

        # netifd restarts the interface: the teardown keeps the session
        # and the setup hands its addresses on
        open(self.netifd_log, "w").close()
        self.assertEqual(self.run_proto("qmi", "teardown", self.config(dhcp="0")), 0, self.output)
        self.assertEqual(self.ubus_calls("uqmid.modem.wan", "down"), [])
        self.assertFalse(os.path.exists(os.path.join(self.rundir, "wan.restart")))
        self.setup_ok(self.config(dhcp="0"))
        self.assertEqual(self.static_address(), "198.51.100.40")
        self.assertTrue(self.dev.cmd(cmd="modem")["sessions"])
        self.assertEqual(self.dev.requests(1, WDS_STOP_NETWORK), [])

    def test_watch_ends_on_uqmid_reconnect(self):
        # a session that uqmid started again by itself
        self.setup_ok(self.config())
        self.dev.cmd(cmd="drop_session")
        r = self.run_watch(1)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("new session (1 -> 2)", r.stdout)

    def test_watch_keeps_running_without_a_change(self):
        self.setup_ok(self.config())
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_watch(1, timeout=3)
        self.assertFalse(os.path.exists(os.path.join(self.rundir, "wan.restart")))

    # the watch with the options of the setup: a new session without a restart

    def start_watch(self, session, options, interval="0.2", settle="2"):
        env = dict(self.env_vars, UQMID_WATCH_INTERVAL=interval, UQMID_WATCH_SETTLE=settle)
        p = subprocess.Popen(self.shell + [self.watch, "wan", "wan", str(session)] + options,
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(self.stop_watch, p)
        return p

    def stop_watch(self, p):
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        return p.stdout.read()

    def change_session(self):
        """The modem sets the session up again with 198.51.100.40."""
        self.new_settings()
        self.dev.cmd(cmd="indicate", service=3, message=NAS_SERVING_SYSTEM,
                     tlvs=[[0x01, "010101020108"]])

    def update_with(self, address, timeout=15):
        """The netifd update that carries the IPv4 address, once there is one."""
        found = []

        def seen():
            found[:] = [u for u in self.updates()
                        if any(c[0] == "proto_add_ipv4_address" and c[1] == address for c in u["calls"])]
            return bool(found)
        wait_for(seen, timeout=timeout)
        return found[0]

    def restart_flag(self):
        return os.path.exists(os.path.join(self.rundir, "wan.restart"))

    def ifstatus(self, interface, ipv4, dynamic=True):
        d = self.env_vars["NETIFD_STATUS_DIR"]
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, interface), "w") as f:
            json.dump({"up": True, "dynamic": dynamic, "ipv4-address": [{"address": ipv4, "mask": 30}]}, f)

    def test_watch_updates_static_addresses_in_place(self):
        self.setup_ok(self.config(dhcp="0"))
        open(self.netifd_log, "w").close()
        p = self.start_watch(1, watch_options(dhcp="0"))
        self.change_session()
        u = self.update_with("198.51.100.40")
        # one update that replaces the old addresses: no keep, the modem
        # in the data, the new gateway as the default route
        self.assertEqual(u["ifname"], "wwan0")
        self.assertEqual(self.calls("proto_set_keep"), [])
        self.assertEqual(u["data"]["modem"], "wan")
        self.assertIn(["proto_add_ipv4_route", "0.0.0.0", "0", "198.51.100.41"], u["calls"])
        self.assertIsNone(p.poll(), "the watch ended")
        self.assertFalse(self.restart_flag())
        self.assertEqual(self.dev.requests(1, WDS_STOP_NETWORK), [])
        out = self.stop_watch(p)
        self.assertIn("new session (1 -> 2), addresses updated", out)
        # the listener went with the watch
        self.assertEqual([f for f in os.listdir(self.rundir) if ".watch." in f], [])

    def test_watch_follows_a_second_change(self):
        # after an update in place the watch follows the new session
        self.setup_ok(self.config(dhcp="0"))
        p = self.start_watch(1, watch_options(dhcp="0"))
        self.change_session()
        self.update_with("198.51.100.40")
        self.dev.cmd(cmd="drop_session")
        # the setup's update, the first change and the second
        wait_for(lambda: len([u for u in self.updates()
                              if any(c[0] == "proto_add_ipv4_address" for c in u["calls"])]) >= 3,
                 timeout=15)
        self.assertIsNone(p.poll(), "the watch ended")
        self.assertIn("(2 -> 3), addresses updated", self.stop_watch(p))

    def test_watch_wakes_on_the_event(self):
        # a poll every 60 s: only uqmid's event can wake the watch in time
        self.setup_ok(self.config(dhcp="0"))
        p = self.start_watch(1, watch_options(dhcp="0"), interval="60")
        time.sleep(0.5)
        self.change_session()
        start = time.monotonic()
        self.update_with("198.51.100.40", timeout=15)
        self.assertLess(time.monotonic() - start, 10)
        self.assertIsNone(p.poll())

    def fake_udhcpc(self):
        """A process in udhcpc's place that writes down the signals it gets."""
        signals = os.path.join(self.env.workdir, "udhcpc.signals")
        script = ("trap 'echo USR1 >> %s' USR1; trap 'echo USR2 >> %s' USR2; "
                  "while :; do sleep 0.1; done" % (signals, signals))
        p = subprocess.Popen(self.shell + ["-c", script])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        with open(self.env_vars["UQMID_UDHCPC_PIDFILE"], "w") as f:
            f.write("%d\n" % p.pid)
        time.sleep(0.3)
        return signals

    def test_watch_asks_udhcpc_for_a_new_lease(self):
        # the modem does not answer a renew of the old lease: udhcpc lets
        # it go and discovers again, the interface stays up
        self.setup_ok(self.config())
        signals = self.fake_udhcpc()
        p = self.start_watch(1, watch_options())
        self.ifstatus("wan_4", "198.51.100.40")
        self.change_session()

        def received():
            if not os.path.exists(signals):
                return []
            with open(signals) as f:
                return f.read().split()
        # the watch sends USR2, then USR1; the fake's shell runs traps that
        # wait together in signal number order, so only both are checked
        wait_for(lambda: sorted(received()) == ["USR1", "USR2"], timeout=15)
        # longer than the watch waits for the lease (settle 2 s)
        time.sleep(3)
        self.assertIsNone(p.poll(), "the watch ended")
        self.assertFalse(self.restart_flag())
        self.assertEqual(self.ubus_calls("network.interface.wan_4", "renew"), [])
        self.assertIn("addresses updated", self.stop_watch(p))

    def test_watch_asks_for_the_lease_before_ipv6_is_up(self):
        # router test of 2026-12-28: IPv6 came 0.5 s after IPv4, and the
        # lease was asked for only then
        self.setup_ok(self.config(pdptype="ipv4v6"))
        signals = self.fake_udhcpc()
        self.ifstatus("wan_4", "192.0.2.20")
        p = self.start_watch(1, watch_options(), interval="60")
        time.sleep(0.5)
        self.dev.cmd(cmd="hold_family", family=6)
        self.dev.cmd(cmd="drop_session")

        def received():
            if not os.path.exists(signals):
                return []
            with open(signals) as f:
                return f.read().split()
        wait_for(lambda: sorted(received()) == ["USR1", "USR2"], timeout=10, what="the lease asked for")
        self.assertFalse(self.status()["connected"])
        updates = len(self.ipv6_updates())
        self.dev.cmd(cmd="hold_family")
        wait_for(lambda: len(self.ipv6_updates()) > updates, timeout=10, what="IPv6 handed on")
        time.sleep(3)
        # once for the session, not again with IPv6
        self.assertEqual(sorted(received()), ["USR1", "USR2"])
        self.check_in_place(p)

    def test_watch_asks_for_the_lease_when_the_session_is_up(self):
        # router test of 2026-12-29: the addresses uqmid reads came 0.13 s
        # after the session was up, and the lease was asked for only then
        self.setup_ok(self.config())
        signals = self.fake_udhcpc()
        self.ifstatus("wan_4", "192.0.2.20")
        p = self.start_watch(1, watch_options(), interval="60")
        time.sleep(0.5)
        # no answer to get current settings: no session event
        self.dev.cmd(cmd="drop", service=1, message=0x002D, count=1)
        self.dev.cmd(cmd="drop_session")

        def received():
            if not os.path.exists(signals):
                return []
            with open(signals) as f:
                return f.read().split()
        wait_for(lambda: sorted(received()) == ["USR1", "USR2"], timeout=10, what="the lease asked for")
        self.assertFalse(self.status()["connected"])
        self.assertIsNone(p.poll())

    def test_watch_lets_the_lease_go_while_the_next_session_starts(self):
        self.setup_ok(self.config())
        signals = self.fake_udhcpc()
        self.ifstatus("wan_4", "192.0.2.20")
        p = self.start_watch(1, watch_options(), interval="60")
        time.sleep(0.5)
        self.dev.cmd(cmd="hold_family", family=4)
        self.dev.cmd(cmd="drop_session")

        def received():
            if not os.path.exists(signals):
                return []
            with open(signals) as f:
                return f.read().split()
        wait_for(lambda: received() == ["USR2"], timeout=10, what="the lease let go")
        self.dev.cmd(cmd="hold_family")
        # once: a second release would only cost time
        wait_for(lambda: received() == ["USR2", "USR1"], timeout=10, what="the lease asked for")
        time.sleep(1)
        self.assertEqual(received(), ["USR2", "USR1"])
        self.assertIsNone(p.poll())

    def test_watch_renews_through_netifd_without_udhcpc(self):
        self.setup_ok(self.config())
        p = self.start_watch(1, watch_options())
        self.ifstatus("wan_4", "198.51.100.40")
        self.change_session()
        wait_for(lambda: self.ubus_calls("network.interface.wan_4", "renew"), timeout=15)
        time.sleep(3)
        self.assertIsNone(p.poll(), "the watch ended")
        self.assertFalse(self.restart_flag())
        self.assertIn("addresses updated", self.stop_watch(p))

    def test_watch_restarts_when_dhcp_keeps_the_old_address(self):
        self.setup_ok(self.config())
        p = self.start_watch(1, watch_options())
        self.ifstatus("wan_4", "192.0.2.20")
        self.change_session()
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual(len(self.ubus_calls("network.interface.wan_4", "renew")), 1)
        self.assertTrue(self.restart_flag())
        self.assertIn("restarting it", self.stop_watch(p))

    def test_watch_restarts_for_dhcpv6(self):
        # DHCPv6 hands a prefix to the LAN: set up again from the start
        self.setup_ok(self.config(pdptype="ipv4v6", dhcpv6="1"))
        p = self.start_watch(1, watch_options(dhcpv6="1"))
        self.dev.cmd(cmd="drop_session")
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertTrue(self.restart_flag())

    # the families change with the session: <interface>_4 of a session with
    # IPv4 must not outlive it (router M28C of 2026-12-20: the dead default
    # route of wwan_4 stayed ahead of every other way out)

    def removed(self, interface="wan_4"):
        return self.ubus_calls("network.interface." + interface, "remove")

    def ipv6_updates(self):
        return [u for u in self.updates()
                if any(c[0] == "proto_add_ipv6_address" for c in u["calls"])]

    def start_dual_stack(self, dynamic=True, child=True, **options):
        self.setup_ok(self.config(pdptype="ipv4v6", **options))
        if child:
            self.ifstatus("wan_4", "192.0.2.20", dynamic)
        return self.start_watch(1, watch_options(**options))

    def next_session(self, refuse=None):
        """The network drops the session; the next one has no <refuse> family."""
        number = self.status()["session"] + 1
        self.dev.cmd(cmd="refuse_family", family=refuse)
        self.dev.cmd(cmd="drop_session")
        wait_for(lambda: self.status()["connected"] and self.status()["session"] == number,
                 timeout=15, what="session %d" % number)

    def to_ipv6_only(self):
        self.next_session(refuse=4)
        self.assertNotIn("ipv4", self.status())
        # the setup's update and the watch's
        wait_for(lambda: len(self.ipv6_updates()) == 2, timeout=15, what="IPv6 handed on")
        time.sleep(1)

    def check_in_place(self, p, change="(1 -> 2)"):
        self.assertIsNone(p.poll(), "the watch ended")
        self.assertFalse(self.restart_flag())
        self.assertIn(change + ", addresses updated", self.stop_watch(p))

    def test_ipv6_only_after_dual_stack_removes_the_dhcp_interface(self):
        p = self.start_dual_stack()
        self.to_ipv6_only()
        self.assertEqual(len(self.removed()), 1)
        self.check_in_place(p)

    def test_ipv6_only_keeps_an_interface_of_the_config(self):
        # a wan_4 that is not dynamic is the user's
        p = self.start_dual_stack(dynamic=False)
        self.to_ipv6_only()
        self.assertEqual(self.removed(), [])
        self.check_in_place(p)

    def test_ipv6_only_without_the_dhcp_interface(self):
        # something else removed it before
        p = self.start_dual_stack(child=False)
        self.to_ipv6_only()
        self.assertEqual(self.removed(), [])
        self.check_in_place(p)

    def test_ipv6_only_with_static_ipv4_removes_nothing(self):
        # dhcp 0: the handler adds no wan_4
        p = self.start_dual_stack(dhcp="0")
        self.to_ipv6_only()
        self.assertEqual(self.removed(), [])
        self.check_in_place(p)

    def test_dual_stack_after_dual_stack_keeps_the_dhcp_interface(self):
        p = self.start_dual_stack()
        self.next_session()
        wait_for(lambda: self.ubus_calls("network.interface.wan_4", "renew"), timeout=15)
        time.sleep(3)
        self.assertEqual(self.removed(), [])
        self.check_in_place(p)

    def test_dual_stack_after_ipv6_only_adds_the_dhcp_interface_again(self):
        p = self.start_dual_stack()
        self.to_ipv6_only()
        self.assertEqual(len(self.removed()), 1)
        self.next_session()
        # no wan_4 to renew: the watch ends, netifd restarts the interface
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertTrue(self.restart_flag())
        self.assertIn("(2 -> 3), restarting it", self.stop_watch(p))
        open(self.netifd_log, "w").close()
        config = self.config(pdptype="ipv4v6")
        self.assertEqual(self.run_proto("qmi", "teardown", config), 0, self.output)
        self.setup_ok(config)
        self.assertEqual([d["name"] for d in self.dynamic()], ["wan_4"])
        self.assertEqual(self.status()["session"], 3)

    def test_ipv4_only_after_dual_stack_keeps_the_dhcp_interface(self):
        p = self.start_dual_stack()
        self.next_session(refuse=6)
        self.assertNotIn("ipv6", self.status())
        wait_for(lambda: self.ubus_calls("network.interface.wan_4", "renew"), timeout=15)
        time.sleep(3)
        self.assertEqual(self.removed(), [])
        self.check_in_place(p)

    def test_ipv4_only_after_dual_stack_clears_the_ipv6_address(self):
        # wan itself carries the IPv6 address and default route: an update
        # without them (and without keep) takes them off
        p = self.start_dual_stack()
        open(self.netifd_log, "w").close()
        self.next_session(refuse=6)
        wait_for(lambda: self.ubus_calls("network.interface.wan_4", "renew"), timeout=15)
        time.sleep(3)
        self.assertEqual(len(self.updates()), 1)
        u = self.updates()[0]
        self.assertTrue(u["link-up"])
        self.assertEqual(u["calls"], [])
        self.assertEqual(u["data"]["modem"], "wan")
        self.assertEqual(self.calls("proto_set_keep"), [])
        self.check_in_place(p)

    def test_dual_stack_after_ipv4_only_hands_ipv6_on_again(self):
        p = self.start_dual_stack()
        self.next_session(refuse=6)
        wait_for(lambda: len(self.ubus_calls("network.interface.wan_4", "renew")) == 1, timeout=15)
        time.sleep(3)
        open(self.netifd_log, "w").close()
        self.next_session()
        wait_for(lambda: len(self.ipv6_updates()) == 1, timeout=15, what="IPv6 handed on")
        time.sleep(3)
        self.check_in_place(p, "(2 -> 3)")

    def test_ipv4_only_after_dual_stack_removes_the_dhcpv6_interface(self):
        p = self.start_dual_stack(dhcpv6="1")
        self.ifstatus("wan_6", "192.0.2.20")
        self.next_session(refuse=6)
        wait_for(lambda: self.ubus_calls("network.interface.wan_4", "renew"), timeout=15)
        time.sleep(3)
        self.assertEqual(len(self.removed("wan_6")), 1)
        self.assertEqual(self.removed("wan_4"), [])
        self.check_in_place(p)

    def test_ipv4_only_keeps_a_dhcpv6_interface_of_the_config(self):
        p = self.start_dual_stack(dhcpv6="1")
        self.ifstatus("wan_6", "192.0.2.20", dynamic=False)
        self.next_session(refuse=6)
        wait_for(lambda: self.ubus_calls("network.interface.wan_4", "renew"), timeout=15)
        time.sleep(3)
        self.assertEqual(self.removed("wan_6"), [])
        self.check_in_place(p)

    def test_stale_flag_does_not_keep_the_session(self):
        # a flag for another session: the teardown stops as always
        self.setup_ok(self.config())
        os.makedirs(self.rundir)
        with open(os.path.join(self.rundir, "wan.restart"), "w") as f:
            f.write("7\n")
        self.run_proto("qmi", "teardown", self.config())
        self.assertEqual(len(self.ubus_calls("uqmid.modem.wan", "down")), 1)
        self.assertFalse(os.path.exists(os.path.join(self.rundir, "wan.restart")))


class QmiErrors(Proto):
    def tearDown(self):
        self.check_no_uqmi()

    def test_no_device_option(self):
        self.assertEqual(self.run_proto("qmi", "setup", {}), 1)
        self.assertEqual(self.errors(), [["NO_DEVICE"]])
        self.assertEqual(self.calls("proto_set_available"), [["wan", "0"]])
        self.assertEqual(self.ubus_calls(), [])

    def test_device_missing(self):
        self.assertEqual(self.run_proto("qmi", "setup", self.config(device="/nonexistent/cdc-wdm9")), 1)
        self.assertEqual(self.errors(), [["NO_DEVICE"]])

    def test_no_network_interface(self):
        shutil.rmtree(self.sysfs)
        self.assertEqual(self.run_proto("qmi", "setup", self.config()), 1)
        self.assertEqual(self.errors(), [["NO_IFACE"]])
        self.assertEqual(self.ubus_calls(), [])

    def test_wrong_pin(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", state="pin_required")
        self.assertEqual(self.run_proto("qmi", "setup", self.config(pincode="0000")), 1, self.output)
        self.assertEqual(self.errors(), [["PIN_FAILED"]])
        self.assertTrue(self.blocked())
        self.assertLess(self.elapsed, 30)
        # one wrong try, and the session is not left trying
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 2)
        self.assertEqual(len(self.ubus_calls("uqmid.modem.wan", "down")), 1)

    def test_right_pin(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", state="pin_required")
        self.setup_ok(self.config(pincode="1234"))
        self.assertEqual(self.configure_args()["pin"], "1234")
        self.assertEqual(self.dev.cmd(cmd="sim")["state"], "ready")

    def test_pin_not_given(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", state="pin_required")
        self.assertEqual(self.run_proto("qmi", "setup", self.config()), 1, self.output)
        self.assertEqual(self.errors(), [["PIN_NOT_SPECIFIED"]])
        self.assertTrue(self.blocked())
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 3)

    def test_pin_tries_below_limit(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", state="pin_required")
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "wan", "device": self.dev.path})
        self.assertEqual(rc, 0)
        # two wrong tries from somewhere else leave one
        for _ in range(2):
            self.env.ubus("uqmid.modem.wan", "uim_verify_pin1", {"value": "0000"})
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 1)
        self.assertEqual(self.run_proto("qmi", "setup", self.config(pincode="1234")), 1, self.output)
        self.assertEqual(self.errors(), [["PIN_TRIES_BELOW_LIMIT"]])
        self.assertEqual(self.dev.cmd(cmd="sim")["pin_retries"], 1)

    def test_registration_timeout(self):
        # the network never takes the modem: uqmid gives up after timeout
        # (with phase3-configure), else the handler after 2 * timeout + 20 s
        self.dev.cmd(cmd="respond", service=3, message=36,
                     tlvs=[[1, "020101020108"], [17, "010b"]], replace=True)
        self.assertEqual(self.run_proto("qmi", "setup", self.config(timeout="1")), 1, self.output)
        self.assertEqual(self.errors(), [["NETWORK_REGISTRATION_FAILED"]])
        self.assertFalse(self.blocked())
        self.assertLess(self.elapsed, 40)
        self.assertEqual(len(self.ubus_calls("uqmid.modem.wan", "down")), 1)

    def test_booting_modem_does_not_use_up_the_wait(self):
        # at router boot the DW5821E's QMI does not answer for 30-60 s; the
        # handler gave up after 2 * timeout + 20 s although the session came
        # a few seconds later (M28C, 2026-12-12)
        self.dev.cmd(cmd="mute", on=True)
        unmute = threading.Timer(26, lambda: self.dev.cmd(cmd="mute", on=False))
        unmute.start()
        self.addCleanup(unmute.cancel)
        self.assertEqual(self.run_proto("qmi", "setup", self.config(timeout="1")), 0, self.output)
        self.assertGreater(self.elapsed, 22)  # longer than the limit of 22 s
        self.assertNotIn("No session after", self.output)

    def test_puk_needed(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", state="puk_required")
        self.assertEqual(self.run_proto("qmi", "setup", self.config(pincode="1234")), 1, self.output)
        self.assertEqual(self.errors(), [["PUK_NEEDED"]])
        self.assertTrue(self.blocked())


class UqmidProto(Proto):
    """proto uqmid: the same handler, with puk and roaming."""

    def test_puk_and_roaming(self):
        self.dev.cmd(cmd="sim_lock", pin="1234", puk="12345678", state="puk_required")
        self.setup_ok(self.config(pincode="4321", puk="12345678", roaming="0"), proto="uqmid",
                      interface="lte")
        args = self.configure_args("lte")
        self.assertEqual(args["puk"], "12345678")
        self.assertEqual(args["pin"], "4321")
        self.assertIs(args["roaming"], False)
        self.assertEqual(self.dev.cmd(cmd="sim")["state"], "ready")
        self.assertEqual(self.updates()[0]["data"], {"modem": "lte"})

    def test_two_modems(self):
        dev2 = self.env.fake_device(name="cdc-wdm1", fixtures=[DEFAULT_MODEM])
        self.add_netdev(dev2.path, "wwan1")
        self.setup_ok(self.config(), proto="uqmid", interface="lte")
        self.setup_ok({"device": dev2.path, "dhcp": "0"}, proto="uqmid", interface="lte2")
        self.assertEqual(self.status("lte")["state"], "live")
        self.assertEqual(self.status("lte2")["state"], "live")
        self.assertEqual(self.updates()[-1]["ifname"], "wwan1")

    def test_name_taken_by_other_device(self):
        dev2 = self.env.fake_device(name="cdc-wdm1", fixtures=[DEFAULT_MODEM])
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "lte", "device": dev2.path})
        self.assertEqual(rc, 0)
        self.setup_ok(self.config(), proto="uqmid", interface="lte")
        rc, lst = self.env.ubus("uqmid", "list")
        self.assertEqual([(m["name"], m["device"]) for m in lst["modems"]],
                         [("lte", self.dev.path)])


class NoUqmid(Proto):
    def start_uqmid(self):
        pass

    def test_uqmid_not_running(self):
        self.assertEqual(self.run_proto("qmi", "setup", self.config()), 1, self.output)
        self.assertEqual(self.errors(), [["UQMID_NOT_RUNNING"]])
        self.check_no_uqmi()

    def test_teardown_without_uqmid(self):
        self.assertEqual(self.run_proto("qmi", "teardown", self.config()), 0, self.output)
        self.assertEqual(self.calls("proto_init_update"), [["*", "0"]])


class Hotplug(unittest.TestCase):
    """uqmid.hotplug.sh marks proto uqmid and proto qmi interfaces available."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="uqmid-hotplug-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        lib = os.path.join(self.dir, "lib")
        os.makedirs(os.path.join(lib, "netifd"))
        shutil.copy(os.path.join(SHIM, "functions.sh"), lib)
        shutil.copy(os.path.join(SHIM, "netifd-proto.sh"), os.path.join(lib, "netifd"))
        with open(os.path.join(REPO, "uqmid", "uqmid.hotplug.sh")) as f:
            script = f.read()
        # the two files it sources come from the test root
        self.assertIn(". /lib/functions.sh\n", script)
        self.assertIn(". /lib/netifd/netifd-proto.sh\n", script)
        script = script.replace(" /lib/", " %s/" % lib)
        self.script = os.path.join(self.dir, "hotplug.sh")
        with open(self.script, "w") as f:
            f.write(script)
        self.dev = os.path.join(self.dir, "dev")
        os.makedirs(self.dev)
        os.symlink("/dev/null", os.path.join(self.dev, "cdc-wdm10"))
        with open(os.path.join(self.dir, "network"), "w") as f:
            f.write("""
config interface lan
	option proto static
	option device /dev/cdc-wdm0
config interface wwan
	option proto uqmid
	option device /dev/cdc-wdm0
config interface lte
	option proto qmi
	option device /dev/cdc-wdm0
config interface other
	option proto qmi
	option device /dev/cdc-wdm1
config interface byid
	option proto qmi
	option device %s/cdc-wdm10
""" % self.dev)
        self.log = os.path.join(self.dir, "netifd.log")

    def run_hotplug(self, action, devname):
        open(self.log, "w").close()
        env = dict(os.environ, ACTION=action, DEVNAME=devname, NETIFD_LOG=self.log,
                   UCI_CONFIG_DIR=self.dir)
        env.update(jshn_env())
        r = subprocess.run(shell() + [self.script], env=env, capture_output=True, text=True,
                           timeout=10)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.log) as f:
            return [line.rstrip("\n").split("\t")[1:] for line in f]

    def test_add(self):
        self.assertEqual(self.run_hotplug("add", "cdc-wdm0"), [["wwan", "1"], ["lte", "1"]])

    def test_remove(self):
        self.assertEqual(self.run_hotplug("remove", "cdc-wdm1"), [["other", "0"]])

    def test_two_digits_and_symlink(self):
        # the config names a link to the node (as /dev/serial/by-id does)
        os.unlink(os.path.join(self.dev, "cdc-wdm10"))
        os.symlink("/dev/cdc-wdm10", os.path.join(self.dev, "cdc-wdm10"))
        self.assertEqual(self.run_hotplug("add", "cdc-wdm10"), [["byid", "1"]])

    def test_other_devices_and_actions(self):
        self.assertEqual(self.run_hotplug("add", "ttyUSB0"), [])
        self.assertEqual(self.run_hotplug("change", "cdc-wdm0"), [])


class Init(unittest.TestCase):
    """uqmid.init.sh, with rc.common's procd functions recorded."""

    def test_service(self):
        stub = """
procd_open_instance() { echo open; }
procd_set_param() { echo "param $*"; }
procd_close_instance() { echo close; }
"""
        script = os.path.join(REPO, "uqmid", "uqmid.init.sh")
        r = subprocess.run(shell() + ["-c", stub + '. "$1"; echo "START=$START STOP=$STOP USE_PROCD=$USE_PROCD"; start_service', "sh", script],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        values = dict(kv.split("=") for kv in lines[0].split())
        # before netifd (START=20), stopped after it (STOP=90)
        self.assertLess(int(values["START"]), 20)
        self.assertGreater(int(values["STOP"]), 90)
        self.assertEqual(values["USE_PROCD"], "1")
        self.assertEqual(lines[1:], [
            "open", "param command /usr/sbin/uqmid", "param respawn",
            "param stdout 1", "param stderr 1", "close"])


if __name__ == "__main__":
    unittest.main()
