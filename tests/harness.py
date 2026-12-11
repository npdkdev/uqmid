# SPDX-License-Identifier: GPL-2.0-or-later
"""Test environment: a private ubusd, fake QMI devices and uqmid.

Paths come from the environment:
  UQMID_BUILD   build directory (default: <repo>/build)
  UQMID_DEPS    prefix with ubusd and ubus (default: <repo>/.deps/install,
                falls back to the PATH)
  UQMI_REF      upstream uqmi binary used as golden reference
                (default: <build>/ref/uqmi/uqmi, see tests/build-reference.sh)
  UQMID_REQUIRE_ALL  set to 1 (CI does) to fail instead of skip when a
                binary or tool is missing
"""

import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.environ.get("UQMID_BUILD", os.path.join(REPO, "build"))
DEPS = os.environ.get("UQMID_DEPS", os.path.join(REPO, ".deps", "install"))
FAKEQMI = os.path.join(REPO, "tests", "fakeqmi.py")


def missing(what):
    if os.environ.get("UQMID_REQUIRE_ALL") == "1":
        raise AssertionError("%s not found" % what)
    raise unittest.SkipTest("%s not found" % what)


def find_tool(name, subdirs=("bin", "sbin")):
    for sub in subdirs:
        p = os.path.join(DEPS, sub, name)
        if os.path.exists(p):
            return p
    p = shutil.which(name)
    if p:
        return p
    missing(name)


def uqmid_binary():
    return os.path.join(BUILD, "uqmid", "uqmid")


def uqmi_ref_binary():
    p = os.environ.get("UQMI_REF", os.path.join(BUILD, "ref", "uqmi", "uqmi"))
    if not os.path.exists(p):
        missing("reference uqmi (%s)" % p)
    return p


def run_uqmi(binary, device, *args, single=True, timeout=10):
    """Run a uqmi binary; returns (exit code, stdout, stderr)."""
    cmd = [binary, "-d", device] + (["-s"] if single else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def wait_for(cond, timeout=5.0, interval=0.05, what="condition"):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        last = cond()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError("timed out waiting for %s (last: %r)" % (what, last))


class FakeQmi:
    def __init__(self, workdir, name="cdc-wdm0", fixtures=()):
        self.path = os.path.join(workdir, name)
        self.ctl_path = os.path.join(workdir, name + ".ctl")
        self.log_path = os.path.join(workdir, name + ".log")
        ready = os.path.join(workdir, name + ".ready")
        args = ["python3", FAKEQMI, "--path", self.path, "--control", self.ctl_path,
                "--log", self.log_path, "--ready", ready]
        for f in fixtures:
            args += ["--fixtures", f]
        if os.environ.get("FAKEQMI_VERBOSE"):
            args.append("-v")
        self.proc = subprocess.Popen(args)
        wait_for(lambda: os.path.exists(ready), what="fake device")

    def cmd(self, **req):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.ctl_path)
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        return json.loads(buf)

    def log(self):
        return self.cmd(cmd="log")["log"]

    def requests(self, service, message):
        return [e for e in self.log() if e["service"] == service and e["message"] == message]

    def stop(self):
        if self.proc.poll() is None:
            try:
                self.cmd(cmd="quit")
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
                self.proc.wait()


class EventLog:
    def __init__(self, path):
        self.path = path

    def events(self, name=None):
        """[(event name, data)], oldest first."""
        found = []
        with open(self.path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                for ev, data in json.loads(line).items():
                    if name is None or ev == name:
                        found.append((ev, data))
        return found


class Env:
    """One private ubusd plus whatever the test starts on it."""

    def __init__(self):
        self.workdir = tempfile.mkdtemp(prefix="uqmid-test-")
        self.sock = os.path.join(self.workdir, "ubus.sock")
        self.procs = []
        self.devices = []
        self.uqmid = None
        ubusd = find_tool("ubusd")
        self.ubus_bin = find_tool("ubus")
        p = subprocess.Popen([ubusd, "-s", self.sock])
        self.procs.append(p)
        wait_for(lambda: os.path.exists(self.sock), what="ubusd")

    def fake_device(self, name="cdc-wdm0", fixtures=()):
        dev = FakeQmi(self.workdir, name, fixtures)
        self.devices.append(dev)
        return dev

    def start_uqmid(self, *extra):
        binary = uqmid_binary()
        if not os.path.exists(binary):
            missing("uqmid (%s)" % binary)
        self.uqmid_log = open(os.path.join(self.workdir, "uqmid.log"), "w")
        self.uqmid = subprocess.Popen([binary, "-s", self.sock, "-T"] + list(extra),
                                      stdout=self.uqmid_log, stderr=subprocess.STDOUT)
        self.procs.append(self.uqmid)
        wait_for(lambda: "uqmid" in self.ubus_list(), what="uqmid on ubus")
        return self.uqmid

    def ubus_list(self):
        r = subprocess.run([self.ubus_bin, "-s", self.sock, "list"],
                           capture_output=True, text=True)
        return r.stdout.split()

    def ubus(self, obj, method, args=None, timeout=10):
        """Returns (exit code, reply as dict or None)."""
        cmd = [self.ubus_bin, "-s", self.sock, "-S", "-t", str(timeout), "call", obj, method]
        if args is not None:
            cmd.append(json.dumps(args))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        out = r.stdout.strip()
        data = json.loads(out) if out else None
        return r.returncode, data

    def listen(self, *patterns):
        """Start collecting ubus events; read them with events()."""
        path = os.path.join(self.workdir, "events-%d.log" % len(self.procs))
        out = open(path, "w")
        p = subprocess.Popen([self.ubus_bin, "-s", self.sock, "-S", "listen"] + list(patterns),
                             stdout=out, stderr=subprocess.DEVNULL)
        out.close()
        self.procs.append(p)
        # ubus listen gives no sign that it is registered: give it a moment
        time.sleep(0.3)
        return EventLog(path)

    def uqmid_output(self):
        if not self.uqmid:
            return ""
        self.uqmid_log.flush()
        with open(os.path.join(self.workdir, "uqmid.log")) as f:
            return f.read()

    def close(self):
        for dev in self.devices:
            dev.stop()
        for p in reversed(self.procs):
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        if self.uqmid:
            self.uqmid_log.close()
        if os.environ.get("UQMID_KEEP_TEST_DIR"):
            print("test dir kept:", self.workdir)
        else:
            shutil.rmtree(self.workdir, ignore_errors=True)


class EnvTestCase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        # a cleanup also runs when setUp fails, so no ubusd is left behind
        self.addCleanup(self.close_env)

    def close_env(self):
        if os.environ.get("UQMID_TEST_VERBOSE"):
            print(self.env.uqmid_output())
        self.env.close()
