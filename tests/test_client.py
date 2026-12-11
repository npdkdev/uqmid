# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 3: the uqmi client (docs/ubus-api.md, "The `uqmi` client").

The client is built as build/uqmi/uqmi. It keeps uqmi's command line, never
opens the device and sends the command line to the uqmi method of uqmid.

Two parts:

  * every golden test file (tests/test_golden_*.py) runs again here with a
    second pair of fake devices: each golden() and golden_method() call
    also runs its command line through the client (device "cdc-wdm1",
    modem "wwan2") and through upstream uqmi (device "ref1"), and the
    client's stdout, stderr and exit code must equal upstream's, byte for
    byte; both devices of the pair must get the same requests. The first
    pair runs as in the golden test itself, so the tests' own checks hold.
    What a test does to a device (dev.cmd) is done to both pairs.
  * the client's own behaviour: -d by path, symlink and name, unknown
    devices, uqmid not running, refused commands, getopt errors and usage
    text, -t and the ubus timeout, indented output, the device never
    opened, the binary's size and what it links.
"""

import glob
import importlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from harness import BUILD, REPO, EnvTestCase, missing, uqmi_ref_binary, wait_for
from golden import (DEFAULT_FIXTURE, FIXTURES, GoldenTestCase, MODEM, OBJ,
                    method_args, requests)

MODEM2 = "wwan2"
OBJ2 = "uqmid.modem." + MODEM2
# the client binary is at most this big, stripped (docs/phase3-parallel.md)
CLIENT_BUDGET = 40 * 1024

USAGE_FIRST = "Usage: uqmi <options|actions>\n"
REFUSED_SESSION = ("Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown "
                   "or 'ubus call uqmid.modem.<name> up|down'")
REFUSED_CID = "Refused by uqmid: client ids are managed by uqmid"
REFUSED_SYNC = "Refused by uqmid: --sync would release the client ids of uqmid"


def client_binary():
    p = os.path.join(BUILD, "uqmi", "uqmi")
    if not os.path.exists(p):
        missing("uqmi client (%s)" % p)
    return p


def run(binary, args, sock=None, timeout=15):
    """Run uqmi as "uqmi" (argv[0] shows in its messages); returns
    (exit code, stdout, stderr)."""
    env = dict(os.environ)
    if sock:
        env["UQMI_UBUS_SOCKET"] = sock
    r = subprocess.run(["uqmi"] + list(args), executable=binary, env=env,
                       capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


class Twin:
    """A fake device of the first pair whose commands also go to the same
    device of the second pair; everything else reads the first."""

    def __init__(self, first, second):
        self.first = first
        self.second = second

    def cmd(self, **req):
        ret = self.first.cmd(**req)
        self.second.cmd(**req)
        return ret

    def __getattr__(self, name):
        return getattr(self.first, name)


class ClientMixin:
    """Runs every golden command line through the client as well."""

    def setUp(self):
        super().setUp()
        self.client = client_binary()
        files = [DEFAULT_FIXTURE] + [os.path.join(FIXTURES, "golden", f) for f in self.fixtures]
        self.ref_dev2 = self.env.fake_device("ref1", fixtures=files)
        self.dev2 = self.env.fake_device("cdc-wdm1", fixtures=files)
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": MODEM2, "device": self.dev2.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.state2() in self.settled, timeout=15, what="second modem settled")
        wait_for(lambda: self.state() in self.settled, timeout=15, what="modem settled")
        time.sleep(0.2)
        self.ref_dev = Twin(self.ref_dev, self.ref_dev2)
        self.dev = Twin(self.dev, self.dev2)
        self.clear()

    def state2(self):
        rc, data = self.env.ubus(OBJ2, "status")
        return data["state"] if rc == 0 and data else None

    def client_compare(self, args, timeout):
        ref = run(self.ref, ["-d", self.ref_dev2.path, "-s"] + list(args), timeout=timeout + 5)
        got = run(self.client, ["-d", self.dev2.path, "-s"] + list(args), sock=self.env.sock,
                  timeout=timeout + 5)
        self.assertEqual(got, ref, "client differs from uqmi for %r" % (args,))
        self.assertEqual(requests(self.dev2), requests(self.ref_dev2),
                         "client and uqmi sent different requests for %r" % (args,))

    def golden(self, *args, timeout=10):
        reply = super().golden(*args, timeout=timeout)
        self.client_compare(args, timeout)
        return reply

    def golden_method(self, method, params=None, timeout=10):
        ret = super().golden_method(method, params, timeout=timeout)
        self.client_compare(method_args(method, params), timeout)
        return ret


def _client_classes():
    """Client<Name>: every golden test class with ClientMixin."""
    found = {}
    tests = os.path.dirname(os.path.abspath(__file__))
    for path in sorted(glob.glob(os.path.join(tests, "test_golden_*.py"))):
        mod = importlib.import_module(os.path.basename(path)[:-3])
        for name, cls in vars(mod).items():
            if (isinstance(cls, type) and issubclass(cls, GoldenTestCase)
                    and cls is not GoldenTestCase and cls.__module__ == mod.__name__):
                svc = mod.__name__[len("test_golden_"):].capitalize()
                cname = "Client%s%s" % (svc, name)
                found[cname] = type(cname, (ClientMixin, cls), {"__module__": __name__})
    return found


globals().update(_client_classes())


class ClientTestCase(EnvTestCase):
    """uqmid with one modem ("wwan" on cdc-wdm0) and a reference device."""

    fixtures = ["dms.json", "nas.json"]

    def setUp(self):
        super().setUp()
        self.client = client_binary()
        self.ref = uqmi_ref_binary()
        files = [DEFAULT_FIXTURE] + [os.path.join(FIXTURES, "golden", f) for f in self.fixtures]
        self.ref_dev = self.env.fake_device("ref0", fixtures=files)
        self.dev = self.env.fake_device("cdc-wdm0", fixtures=files)
        self.env.start_uqmid()
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": MODEM, "device": self.dev.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.state() in GoldenTestCase.settled, timeout=15, what="modem settled")
        time.sleep(0.2)
        self.clear()

    def state(self):
        rc, data = self.env.ubus(OBJ, "status")
        return data["state"] if rc == 0 and data else None

    def clear(self):
        self.ref_dev.cmd(cmd="clear_log")
        self.dev.cmd(cmd="clear_log")

    def uqmi(self, *args, timeout=15):
        return run(self.client, args, sock=self.env.sock, timeout=timeout)

    def ref_run(self, *args, timeout=15):
        return run(self.ref, args, timeout=timeout)

    def compare(self, *args, timeout=15):
        """client with -d cdc-wdm0 against uqmi with -d ref0, same args"""
        self.clear()
        ref = self.ref_run("-d", self.ref_dev.path, *args, timeout=timeout)
        got = self.uqmi("-d", self.dev.path, *args, timeout=timeout)
        self.assertEqual(got, ref)
        self.assertEqual(requests(self.dev), requests(self.ref_dev))
        return got


class Client(ClientTestCase):
    def test_get_versions(self):
        rc, out, err = self.compare("-s", "--get-versions")
        self.assertEqual(rc, 0, err)
        self.assertIn('"service_0":"1,5"', out)

    def test_indented_output(self):
        # without -s uqmi prints indented JSON, tables with unnamed
        # members included
        for args in (["--get-versions"], ["--get-capabilities"], ["--get-imei"],
                     ["--get-serving-system"], ["--get-cell-location-info"],
                     ["--get-signal-info"], ["--get-versions", "--get-capabilities"]):
            self.compare(*args)
            self.compare("-s", *args)

    def test_long_option_forms(self):
        # an abbreviation and --opt=value, as getopt takes them
        self.compare("-s", "--get-vers")
        self.compare("--single", "--set-data-format=raw-ip", "--get-versions")
        self.compare("-s", "--get-versions", "extra", "words")

    def test_qmi_error(self):
        # an error answer of the modem: its text on stdout, exit -1
        self.dev.cmd(cmd="respond", service=2, message=0x24, result=1, error=0x10, replace=True)
        self.ref_dev.cmd(cmd="respond", service=2, message=0x24, result=1, error=0x10, replace=True)
        rc, out, err = self.compare("-s", "--get-msisdn")
        self.assertEqual(rc, 255)

    def test_stops_at_first_error(self):
        self.compare("-s", "--get-imei", "--get-msisdn", "--get-versions")

    def test_handler_stderr(self):
        # what the handlers print on stderr goes to stderr
        rc, out, err = self.compare("-s", "--set-network-modes", "bogus", "--get-versions")
        self.assertEqual(rc, 255)

    def test_device_by_name_and_symlink(self):
        rc, out, err = self.uqmi("-d", MODEM, "-s", "--get-versions")
        self.assertEqual((rc, err), (0, ""))
        link = os.path.join(self.env.workdir, "link-to-modem")
        os.symlink(self.dev.path, link)
        self.assertEqual(self.uqmi("-d", link, "-s", "--get-versions"), (rc, out, err))
        rel = os.path.relpath(self.dev.path)
        self.assertEqual(self.uqmi("-d", rel, "-s", "--get-versions"), (rc, out, err))

    def test_unknown_device(self):
        for dev in ("/dev/does-not-exist", os.path.join(self.env.workdir, "ref0"), "wwan9"):
            ref = self.ref_run("-d", "/dev/does-not-exist", "--get-versions")
            self.assertEqual(ref, (2, "", "Failed to open device\n"))
            self.assertEqual(self.uqmi("-d", dev, "--get-versions"), ref)
        self.assertEqual(self.dev.log(), [])

    def assertUsage(self, got, ref, msg=None):
        """The client's usage is upstream's, with the help of commands
        added beyond upstream uqmi (phase 4) in between: every upstream
        line in order, every other line an option or its continuation."""
        self.assertEqual(got[:2], ref[:2], msg)
        lines = got[2].split("\n")
        pos = 0
        for want in ref[2].split("\n"):
            amb = "is ambiguous; possibilities:"
            if amb in want and pos < len(lines) and amb in lines[pos]:
                # getopt names every match, the added commands too
                head, opts = want.split(amb)
                ghead, gopts = lines[pos].split(amb)
                self.assertEqual(ghead, head, msg)
                self.assertLessEqual(set(opts.split()), set(gopts.split()), msg)
                pos += 1
                continue
            while pos < len(lines) and lines[pos] != want:
                extra = lines[pos]
                self.assertTrue(extra.startswith("  --") or extra.startswith("    "),
                                (msg, extra))
                pos += 1
            self.assertLess(pos, len(lines), (msg, want))
            pos += 1
        self.assertEqual(pos, len(lines), msg)

    def test_no_device(self):
        ref = self.ref_run("--get-versions")
        self.assertEqual(ref[0], 1)
        self.assertTrue(ref[2].startswith("No device given\n" + USAGE_FIRST), ref[2])
        self.assertUsage(self.uqmi("--get-versions"), ref)
        self.assertUsage(self.uqmi(), self.ref_run())

    def test_getopt_errors(self):
        # getopt's message, then the usage text, exit 1, nothing sent;
        # the device does not matter
        for args in (["--foo"], ["--get-versions", "--foo"], ["-x"], ["--set-data-format"],
                     ["--get-versions", "--set-data-format"], ["-d"], ["-t"],
                     ["--get-"], ["--help"]):
            ref = self.ref_run("-d", self.ref_dev.path, *args)
            self.assertEqual(ref[0], 1, args)
            self.assertIn(USAGE_FIRST, ref[2])
            self.assertUsage(self.uqmi("-d", self.dev.path, *args), ref, args)
        self.assertEqual(requests(self.dev), [])

    def test_keep_and_release_client_id(self):
        # accepted and ignored; a bad service name is refused as uqmi did
        self.compare("-s", "--keep-client-id", "wds", "--get-versions")
        self.compare("-s", "--release-client-id", "DMS", "--get-imei")
        for opt in ("--keep-client-id", "--release-client-id", "-k"):
            ref = self.ref_run("-d", self.ref_dev.path, opt, "foo", "--get-versions")
            self.assertEqual(ref, (1, "", "Invalid service foo\n"))
            self.assertEqual(self.uqmi("-d", self.dev.path, opt, "foo", "--get-versions"), ref)

    def test_mbim_ignored(self):
        plain = self.uqmi("-d", self.dev.path, "-s", "--get-versions")
        self.assertEqual(self.uqmi("-m", "-d", self.dev.path, "-s", "--get-versions"), plain)
        self.assertEqual(self.uqmi("-msd", self.dev.path, "--get-versions"), plain)

    def test_refused(self):
        cases = [
            (["--start-network", "internet"], REFUSED_SESSION),
            (["--stop-network", "0xffffffff"], REFUSED_SESSION),
            (["--set-autoconnect", "enabled"], REFUSED_SESSION),
            (["--get-client-id", "wds"], REFUSED_CID),
            (["--set-client-id", "wds,1"], REFUSED_CID),
            (["--sync"], REFUSED_SYNC),
            # a refused command anywhere refuses the whole line
            (["--get-versions", "--sync"], REFUSED_SYNC),
        ]
        for args, text in cases:
            for single in (["-s"], []):
                rc, out, err = self.uqmi("-d", self.dev.path, *single, *args)
                self.assertEqual((rc, out, err), (255, '"%s"\n' % text, ""), args)
        self.assertEqual(requests(self.dev), [])

    def test_uqmid_not_running(self):
        self.env.uqmid.send_signal(signal.SIGTERM)
        self.env.uqmid.wait(timeout=5)
        wait_for(lambda: "uqmid" not in self.env.ubus_list(), what="uqmid gone from ubus")
        expect = (2, "", "Failed to connect to uqmid\n")
        self.assertEqual(self.uqmi("-d", self.dev.path, "--get-versions"), expect)
        self.assertEqual(self.uqmi("-d", MODEM, "--get-versions"), expect)
        # and without ubusd
        env_sock = self.env.sock
        self.env.sock = os.path.join(self.env.workdir, "no-ubusd.sock")
        try:
            self.assertEqual(self.uqmi("-d", self.dev.path, "--get-versions"), expect)
        finally:
            self.env.sock = env_sock
        self.assertEqual(self.dev.log(), [])

    def test_modem_gone(self):
        self.dev.cmd(cmd="vanish")
        wait_for(lambda: self.state() == "gone", timeout=10, what="modem gone")
        self.assertEqual(self.uqmi("-d", MODEM, "--get-versions"),
                         (2, "", "Failed to open device\n"))

    def test_request_timeout(self):
        # -t: the same "Request timed out" and "Unknown error" as uqmi
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="drop", service=2, message=0x25, count=1)
        start = time.monotonic()
        rc, out, err = self.compare("-s", "-t", "1000", "--get-imei")
        self.assertLess(time.monotonic() - start, 8)
        self.assertEqual((rc, out, err), (255, '"Unknown error"\n', "Request timed out\n"))

    def test_uqmid_hangs(self):
        # uqmid does not answer: the client gives up after timeout_ms plus
        # 2 seconds and never waits for ever
        self.env.uqmid.send_signal(signal.SIGSTOP)
        try:
            start = time.monotonic()
            rc, out, err = self.uqmi("-d", MODEM, "-t", "500", "--get-versions")
            took = time.monotonic() - start
        finally:
            self.env.uqmid.send_signal(signal.SIGCONT)
        self.assertEqual((rc, out, err), (2, "", "Failed to connect to uqmid\n"))
        self.assertGreaterEqual(took, 2.4)
        self.assertLess(took, 5)

    def test_ubus_timeout(self):
        # the run waits behind another one longer than -t plus 2 seconds:
        # the client gives up with uqmi's timeout text
        self.dev.cmd(cmd="drop", service=3, message=0x21, count=1)
        env = dict(os.environ, UQMI_UBUS_SOCKET=self.env.sock)
        first = subprocess.Popen(["uqmi", "-d", MODEM, "-t", "6000", "--network-scan"],
                                 executable=self.client, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.5)
            start = time.monotonic()
            rc, out, err = self.uqmi("-d", MODEM, "-t", "500", "--get-versions")
            took = time.monotonic() - start
        finally:
            out1, err1 = first.communicate(timeout=15)
        self.assertEqual((rc, out, err), (255, "", "Request timed out\n"))
        self.assertGreaterEqual(took, 2.4)
        self.assertLess(took, 5)
        self.assertEqual((first.returncode, out1, err1), (255, '"Unknown error"\n', "Request timed out\n"))

    def test_timeout_values(self):
        # out of uqmid's range: clamped to 1 .. 120000 ms
        rc, out, err = self.uqmi("-d", self.dev.path, "-s", "-t", "300000", "--get-versions")
        self.assertEqual((rc, err), (0, ""))
        rc, out, err = self.uqmi("-d", self.dev.path, "-s", "-t", "0", "--get-versions")
        self.assertEqual(rc in (0, 255), True)

    def test_never_opens_device(self):
        strace = shutil.which("strace")
        if strace:
            with tempfile.TemporaryDirectory() as d:
                log = os.path.join(d, "trace")
                env = dict(os.environ, UQMI_UBUS_SOCKET=self.env.sock)
                for args in (["-d", self.dev.path, "--get-versions"],
                             ["-d", "/dev/does-not-exist", "--get-versions"],
                             ["-d", self.dev.path, "--sync"]):
                    r = subprocess.run([strace, "-f", "-o", log, "-e", "trace=open,openat,openat2,creat",
                                        self.client] + args, env=env, capture_output=True,
                                       text=True, timeout=20)
                    self.assertIn(r.returncode, (0, 2, 255), r.stderr)
                    with open(log) as f:
                        trace = f.read()
                    self.assertTrue("openat(" in trace or "open(" in trace, "strace saw nothing")
                    self.assertNotIn(self.dev.path, trace)
                    self.assertNotIn("does-not-exist", trace)
                    self.assertNotIn("/dev/cdc-wdm", trace)
        else:
            before = os.stat(self.dev.path).st_atime_ns
            self.uqmi("-d", self.dev.path, "--get-versions")
            self.assertEqual(os.stat(self.dev.path).st_atime_ns, before)

    def test_no_device_code_linked(self):
        nm = shutil.which("nm")
        if not nm:
            missing("nm")
        r = subprocess.run([nm, self.client], capture_output=True, text=True)
        syms = set(line.split()[-1] for line in r.stdout.splitlines() if line.strip())
        if not syms:
            self.skipTest("client binary has no symbols")
        for sym in ("qmi_device_open", "qmi_request_start", "mbim_open", "mbim_send_command_msg",
                    "uqmi_cmd_handler", "uqmi_run_commands", "qmi_complete_request_parse"):
            self.assertNotIn(sym, syms)
        r = subprocess.run([nm, "-D", "--undefined-only", self.client], capture_output=True, text=True)
        self.assertIn("ubus_invoke", r.stdout)

    def test_stripped_size(self):
        strip = os.environ.get("STRIP", "strip")
        if not shutil.which(strip):
            missing(strip)
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "uqmi")
            subprocess.run([strip, "-o", out, self.client], check=True)
            size = os.path.getsize(out)
        print("\nstripped uqmi client: %d bytes (budget %d)" % (size, CLIENT_BUDGET))
        self.assertLessEqual(size, CLIENT_BUDGET)


class ClientTwoModems(ClientTestCase):
    def test_picks_the_modem_of_the_device(self):
        dev2 = self.env.fake_device("cdc-wdm1", fixtures=[DEFAULT_FIXTURE])
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": MODEM2, "device": dev2.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.env.ubus(OBJ2, "status")[1].get("state") in GoldenTestCase.settled,
                 timeout=15, what="second modem")
        dev2.cmd(cmd="clear_log")
        self.clear()
        for device, used, unused in ((dev2.path, dev2, self.dev), (MODEM2, dev2, self.dev),
                                     (self.dev.path, self.dev, dev2), (MODEM, self.dev, dev2)):
            rc, out, err = self.uqmi("-d", device, "-s", "--get-imei")
            self.assertEqual((rc, err), (0, ""))
            self.assertEqual([e["message"] for e in used.log() if e["service"] == 2], [0x25])
            self.assertEqual([e for e in unused.log() if e["service"] == 2], [])
            dev2.cmd(cmd="clear_log")
            self.clear()

    def test_device_before_name(self):
        # a modem named like the device of another modem: the device wins.
        # (uqmid takes no "/" in a modem name, so the device is given
        # relative to the current directory.)
        dev2 = self.env.fake_device("cdc-wdm1", fixtures=[DEFAULT_FIXTURE])
        rc, _ = self.env.ubus("uqmid", "add_modem", {"name": "cdc-wdm0", "device": dev2.path})
        self.assertEqual(rc, 0)
        time.sleep(0.5)
        dev2.cmd(cmd="clear_log")
        self.clear()
        env = dict(os.environ, UQMI_UBUS_SOCKET=self.env.sock)
        r = subprocess.run(["uqmi", "-d", "cdc-wdm0", "-s", "--get-imei"], executable=self.client,
                           env=env, cwd=self.env.workdir, capture_output=True, text=True, timeout=15)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual([e["message"] for e in self.dev.log() if e["service"] == 2], [0x25])
        self.assertEqual([e for e in dev2.log() if e["service"] == 2], [])
        # elsewhere the name is all that matches
        rc, out, err = self.uqmi("-d", "cdc-wdm0", "-s", "--get-imei")
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual([e["message"] for e in dev2.log() if e["service"] == 2], [0x25])


if __name__ == "__main__":
    unittest.main()
