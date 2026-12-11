# SPDX-License-Identifier: GPL-2.0-or-later
"""Golden tests: upstream uqmi against uqmid, on the fake device.

Every uqmi command uqmid exports must give what upstream uqmi gives. A
golden test runs the same command line twice, each time against its own
fake device loaded with the same fixtures:

  * reference: the upstream uqmi binary (tests/build-reference.sh) on
    device "ref0";
  * uqmid: uqmid with a modem on device "cdc-wdm0", called over ubus.

and checks that

  * the printed values (stdout of uqmi) equal the reply of uqmid,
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


def parse_printed(text):
    """uqmi's stdout (single line mode) as a list of (name, value)."""
    out = []
    for line in text.splitlines():
        if not line:
            continue
        try:
            out.append((None, json.loads(line)))
        except ValueError:
            # a named value: "name": value
            (name, value), = json.loads("{" + line + "}").items()
            out.append((name, value))
    return out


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

    def golden(self, *args, timeout=10):
        """Compare `uqmi <args>` with the uqmi method; returns the reply."""
        self.clear()
        rc, out, err = self.run_ref(*args, timeout=timeout)
        urc, reply = self.env.ubus(OBJ, "uqmi", {"args": list(args)}, timeout=timeout)
        self.assertEqual(urc, 0, "uqmi method failed")

        printed = parse_printed(out)
        got = [(e.get("name"), e["value"]) for e in reply["output"]]
        self.assertEqual(got, printed, "output differs")
        self.assertEqual(reply["ok"], rc == 0, "exit code %d, ok %s" % (rc, reply["ok"]))
        self.assertEqual(reply.get("stderr", ""), err, "stderr differs")
        self.check_requests()
        return reply

    def golden_method(self, method, params=None, timeout=10):
        """Compare a per-command method with uqmi; returns (status, reply)."""
        self.clear()
        args = method_args(method, params)
        rc, out, err = self.run_ref(*args, timeout=timeout)
        urc, reply = self.env.ubus(OBJ, method, params, timeout=timeout)
        printed = parse_printed(out)

        if rc == 0:
            self.assertEqual(urc, 0, "method failed: %r" % (reply,))
            self.assertLessEqual(len(printed), 1, "more than one printed value")
            if not printed:
                self.assertIsNone(reply)
            else:
                name, value = printed[0]
                if name:
                    expect = {name: value}
                elif isinstance(value, dict):
                    expect = value
                else:
                    expect = {"value": value}
                self.assertEqual(reply, expect)
        else:
            self.assertNotEqual(urc, 0, "method succeeded, uqmi failed")
            text = printed[-1][1] if printed else err.strip()
            if text:
                self.assertEqual(reply, {"error": text})
        self.check_requests()
        return urc, reply
