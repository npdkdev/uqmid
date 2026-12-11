# SPDX-License-Identifier: GPL-2.0-or-later
"""Golden tests: upstream uqmi against uqmid, on the fake device.

Every uqmi command uqmid exports must give what upstream uqmi gives. A
golden test runs the same command line twice, each time against its own
fake device loaded with the same fixtures:

  * reference: the upstream uqmi binary (tests/build-reference.sh) on
    device "ref0";
  * uqmid: uqmid with a modem on device "cdc-wdm0", called over ubus.

and checks that

  * the printed values (stdout of uqmi) equal the reply of uqmid, with
    member order, repeated names and unnamed members kept (Loose parses
    both, because blobmsg prints a table with unnamed members, which is
    not JSON),
  * the exit code of uqmi matches "ok" (or the ubus status),
  * what uqmi wrote on stderr equals the "stderr" of the reply,
  * both devices got the same QMI requests (service, message, TLVs; client
    ids and transaction ids are left out).

Usage, one file per service (tests/test_golden_<service>.py):

    class Wda(GoldenTestCase):
        fixtures = ["wda.json"]          # tests/fixtures/golden/

        def test_get_data_format(self):
            self.golden("--wda-get-data-format")
            self.golden_method("wda_get_data_format")

golden() goes through the uqmi method (what the uqmi client will use);
golden_method() goes through the per-command method and derives the uqmi
command line from the method and its arguments.
"""

import importlib.util
import json
import subprocess
import os
import time

from harness import REPO, EnvTestCase, run_uqmi, uqmi_ref_binary, wait_for

FIXTURES = os.path.join(REPO, "tests", "fixtures")
DEFAULT_FIXTURE = os.path.join(FIXTURES, "default-modem.json")

# CTL messages both sides send for their own reasons: client ids
CTL_ALLOCATE_CID = 0x22
CTL_RELEASE_CID = 0x23

MODEM = "wwan"
OBJ = "uqmid.modem." + MODEM


class Loose:
    """A parser for what uqmi prints: JSON, except that a table may hold
    members without a name (uqmi adds unnamed tables to named ones, e.g. the
    cells of "intrafrequency_lte_info"); blobmsg_format_json() prints those
    as bare values. Objects come back as ("{}", [(name or None, value)]),
    in order, with repeated names kept."""

    def __init__(self, text):
        self.s = text
        self.i = 0
        self.dec = json.JSONDecoder()

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n":
            self.i += 1

    def value(self):
        self.ws()
        c = self.s[self.i]
        if c == "{":
            return self.container("}", True)
        if c == "[":
            return ("[]", [v for _, v in self.container("]", False)[1]])
        v, self.i = self.dec.raw_decode(self.s, self.i)
        return v

    def container(self, end, named):
        self.i += 1
        members = []
        self.ws()
        if self.s[self.i] == end:
            self.i += 1
            return ("{}", members)
        while True:
            self.ws()
            name = None
            if named and self.s[self.i] == '"':
                save = self.i
                key, self.i = self.dec.raw_decode(self.s, self.i)
                self.ws()
                if self.s[self.i] == ":":
                    self.i += 1
                    name = key
                else:
                    self.i = save
            members.append((name, self.value()))
            self.ws()
            c = self.s[self.i]
            self.i += 1
            if c == end:
                return ("{}", members)
            if c != ",":
                raise ValueError("bad JSON at %d: %r" % (self.i, self.s))

    @classmethod
    def parse(cls, text):
        p = cls(text)
        v = p.value()
        p.ws()
        if p.i != len(text):
            raise ValueError("trailing data: %r" % text)
        return v


def printed_loose(text):
    """uqmi's stdout (single line mode) as a list of (name, value)"""
    out = []
    for line in text.splitlines():
        if not line:
            continue
        _, members = Loose.parse("{" + line + "}")
        out.append(members[0])
    return out


def members(obj):
    return dict(obj[1])


def plain(v):
    """a Loose value as json.loads() would give it (unnamed members under
    the key None)"""
    if isinstance(v, tuple):
        kind, items = v
        if kind == "[]":
            return [plain(x) for x in items]
        return {k: plain(x) for k, x in items}
    return v


def requests(dev):
    return [(e["service"], e["message"], [list(t) for t in e["tlvs"]])
            for e in dev.log()
            if not (e["service"] == 0 and e["message"] in (CTL_ALLOCATE_CID, CTL_RELEASE_CID))]


def commands():
    """The uqmi command table (scripts/uqmi-commands.py)."""
    path = os.path.join(REPO, "scripts", "uqmi-commands.py")
    spec = importlib.util.spec_from_file_location("uqmi_commands", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.commands()


def method_args(cmd, params):
    """The uqmi command line of a per-command method call."""
    table = {c["method"]: c for c in commands() if c["method"]}
    options = {c["option"].replace("-", "_"): c for c in commands() if c["type"] == "option"}
    c = table[cmd]
    args = []
    for name, value in (params or {}).items():
        if name in ("value", "timeout_ms"):
            continue
        opt = options[name]
        if opt["arg"] == "required":
            args += ["--" + opt["option"], value]
        elif value:
            args.append("--" + opt["option"])
    if not c["option"].startswith("__"):
        args.append("--" + c["option"])
        if c["arg"] == "required":
            args.append(params["value"])
    return args


class GoldenTestCase(EnvTestCase):
    # fixture files in tests/fixtures/golden/, loaded after default-modem.json
    fixtures = []
    # states in which the modem has settled after add_modem
    settled = ("poweroff", "failed", "wait_uim")

    def setUp(self):
        super().setUp()
        self.ref = uqmi_ref_binary()
        files = [DEFAULT_FIXTURE] + [os.path.join(FIXTURES, "golden", f) for f in self.fixtures]
        self.ref_dev = self.env.fake_device("ref0", fixtures=files)
        self.dev = self.env.fake_device("cdc-wdm0", fixtures=files)
        self.env.start_uqmid()
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": MODEM, "device": self.dev.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.state() in self.settled, timeout=15, what="modem settled")
        # uqmid's own requests are done: start the comparison from here
        time.sleep(0.2)
        self.clear()

    def state(self):
        rc, data = self.env.ubus(OBJ, "status")
        return data["state"] if rc == 0 and data else None

    def clear(self):
        self.ref_dev.cmd(cmd="clear_log")
        self.dev.cmd(cmd="clear_log")

    def run_ref(self, *args, timeout=10):
        return run_uqmi(self.ref, self.ref_dev.path, *args, timeout=timeout)

    def check_requests(self):
        self.assertEqual(requests(self.dev), requests(self.ref_dev),
                         "uqmid and uqmi sent different requests")

    def ubus_raw(self, method, params, timeout=10):
        """(exit code, reply as a Loose value or None)"""
        cmd = [self.env.ubus_bin, "-s", self.env.sock, "-S", "-t", str(timeout),
               "call", OBJ, method]
        if params is not None:
            cmd.append(json.dumps(params))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        out = r.stdout.strip()
        return r.returncode, Loose.parse(out) if out else None

    def golden(self, *args, timeout=10):
        """Compare `uqmi <args>` with the uqmi method, member order,
        repeated names and unnamed members included; returns the reply
        (as plain() gives it)."""
        self.clear()
        rc, out, err = self.run_ref(*args, timeout=timeout)
        urc, raw = self.ubus_raw("uqmi", {"args": list(args)}, timeout=timeout)
        self.assertEqual(urc, 0, "uqmi method failed")

        reply = members(raw)
        got = []
        for entry in reply["output"][1]:
            e = members(entry)
            got.append((e.get("name"), e["value"]))
        self.assertEqual(got, printed_loose(out), "output differs")
        self.assertEqual(reply["ok"], rc == 0, "exit code %d, ok %s" % (rc, reply["ok"]))
        self.assertEqual(reply.get("stderr", ""), err, "stderr differs")
        self.check_requests()
        return plain(raw)

    def golden_method(self, method, params=None, timeout=10):
        """Compare a per-command method with uqmi, as golden() does;
        returns (status, reply as plain() gives it)."""
        self.clear()
        rc, out, err = self.run_ref(*method_args(method, params), timeout=timeout)
        urc, raw = self.ubus_raw(method, params, timeout=timeout)
        printed = printed_loose(out)

        if rc == 0:
            self.assertEqual(urc, 0, "method failed: %r" % (raw,))
            self.assertLessEqual(len(printed), 1, "more than one printed value")
            if not printed:
                self.assertIsNone(raw)
            else:
                name, value = printed[0]
                if name:
                    expect = ("{}", [(name, value)])
                elif isinstance(value, tuple) and value[0] == "{}":
                    expect = value
                else:
                    expect = ("{}", [("value", value)])
                self.assertEqual(raw, expect, "reply differs")
        else:
            self.assertNotEqual(urc, 0, "method succeeded, uqmi failed")
            text = printed[-1][1] if printed else err.strip()
            if text:
                self.assertEqual(raw, ("{}", [("error", text)]))
        self.check_requests()
        return urc, plain(raw)
