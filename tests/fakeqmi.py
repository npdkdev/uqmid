#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fake QMI device for testing uqmi and uqmid without a modem.

The device is a pseudo terminal in raw mode. Its slave side is published at a
path (a symlink, e.g. /tmp/test/cdc-wdm0) that stands in for /dev/cdc-wdm0.

It answers:
  * CTL: sync, get version info, allocate/release client id, set data format
  * every other service from fixture files (JSON, see tests/fixtures/README.md)

It can be steered at run time over a unix control socket with one JSON object
per line, e.g. {"cmd": "vanish"}; every command gets one JSON line back.

  {"cmd": "log"}                        -> {"log": [requests seen so far]}
  {"cmd": "clear_log"}
  {"cmd": "mute", "on": true}           stop answering anything
  {"cmd": "drop", "service": 1, "message": 33, "count": 1}
                                        drop the next <count> replies
  {"cmd": "delay", "ms": 200}           delay every reply
  {"cmd": "garbage", "hex": "00ff", "count": 1}
                                        write these bytes before the next
                                        <count> replies
  {"cmd": "split", "count": 1, "ms": 50}
                                        write the next <count> replies in two
                                        parts, <ms> apart
  {"cmd": "fail_cid", "service": 2, "count": 1, "error": 5}
                                        refuse the next <count> client id
                                        allocations for a service
  {"cmd": "respond", <fixture entry>}   add or replace a reply
  {"cmd": "indicate", "service": 1, "message": 34, "tlvs": [[1, "00"]],
   "client": 255}                       send an indication
  {"cmd": "vanish"}                     close the device and remove the path
  {"cmd": "appear"}                     publish a new device at the path
  {"cmd": "cids"}                       -> {"cids": {"<svc>": [cids]}}
  {"cmd": "modem"}                      -> {"opmode": n, "sessions": {...}}
  {"cmd": "drop_session"}               end every data session, as the network
                                        would, and send the indication
  {"cmd": "sim_lock", "pin": "1234", "puk": "12345678", "state": "pin_required"}
                                        the SIM asks for this PIN (3 tries,
                                        then the PUK, 10 tries); card status,
                                        verify PIN and unblock PIN then come
                                        from this state, not from fixtures
  {"cmd": "sim_card", "state": "absent", "after_power_cycle": "ready",
   "indicate": false}                   put the card in this state: ready,
                                        absent, error or illegal (application
                                        state); after_power_cycle is the state
                                        the next slot power on leaves; with
                                        indicate, send the card status
                                        indication to clients that registered
  {"cmd": "sim"}                        -> {"state", "pin_retries", "puk_retries",
                                        "power_cycles"}
  {"cmd": "refuse_apn", "end": ".gprs"}   start network fails for an APN with
                                        this end (unknown APN, 3GPP 27);
                                        null: refuse none
  {"cmd": "refuse_family", "family": 6} start network fails with CALL_FAILED
                                        for clients set to that family
                                        (null: refuse none)
  {"cmd": "fake", "service": 26, ...}   passed to the service module (below)
  {"cmd": "quit"}

Service modules: every tests/fake/<service>.py (not starting with "_") is
loaded at start. It defines SERVICE (the QMI service number),
init(dev) (keeps its state on dev), handle(dev, client, message, req, ok,
fail) and optionally control(dev, req). handle() is asked before the
fixtures; it returns True when it answered with ok(tlvs) or fail(error,
tlvs) (tlvs: [[type, hex]]; req: {type: bytes}). One module per service,
so that the services can be worked on apart (docs/phase2-parallel.md).

Built-in answers keep the state that changes, for requests no fixture
answers: DMS get/set operating mode (starts in low power), WDS set client
IP family, start/stop network and packet service status. A started session
sends the WDS packet service status indication to its client. A fixture
entry with "ip_family" only answers WDS clients set to that family.

Only the Python standard library is used.
"""

import argparse
import importlib.util
import json
import os
import pty
import select
import socket
import struct
import sys
import termios
import time
import tty

SVC_CTL = 0

CTL_SET_INSTANCE_ID = 0x0020
CTL_GET_VERSION_INFO = 0x0021
CTL_ALLOCATE_CID = 0x0022
CTL_RELEASE_CID = 0x0023
CTL_SET_DATA_FORMAT = 0x0026
CTL_SYNC = 0x0027

# CTL SDU flags
CTL_FLAG_RESPONSE = 0x01
CTL_FLAG_INDICATION = 0x02
# service SDU flags
SVC_FLAG_RESPONSE = 0x02
SVC_FLAG_INDICATION = 0x04

QMI_ERR_INVALID_CLIENT_ID = 0x0004
QMI_ERR_INVALID_HANDLE = 0x0009
QMI_ERR_CALL_FAILED = 0x000e
QMI_ERR_NO_EFFECT = 0x001a

SVC_WDS = 0x01
SVC_DMS = 0x02
DMS_GET_OPERATING_MODE = 0x002d
DMS_SET_OPERATING_MODE = 0x002e
DMS_OPMODE_ONLINE = 0
DMS_OPMODE_LOW_POWER = 1
WDS_START_NETWORK = 0x0020
SVC_NAS = 3
NAS_ATTACH_DETACH = 0x0023
NAS_SERVING_SYSTEM = 0x0024
WDS_STOP_NETWORK = 0x0021
WDS_GET_PACKET_SERVICE_STATUS = 0x0022
WDS_SET_IP_FAMILY = 0x004d
# verbose call end reason: call manager, no service
NO_SERVICE = (3, 2001)
WDS_PACKET_CONNECTED = 2
WDS_PACKET_DISCONNECTED = 1
QMI_ERR_NOT_SUPPORTED = 0x005e
QMI_ERR_INCORRECT_PIN = 0x000c
QMI_ERR_PIN_BLOCKED = 0x0023
SVC_UIM = 0x0b
UIM_VERIFY_PIN = 0x0026
UIM_UNBLOCK_PIN = 0x0027
UIM_GET_CARD_STATUS = 0x002f
UIM_REGISTER_EVENTS = 0x002e
UIM_POWER_OFF = 0x0030
UIM_POWER_ON = 0x0031
UIM_CARD_STATUS_IND = 0x0032
CARD_ABSENT = 0
CARD_PRESENT = 1
CARD_ERROR = 2
CARD_ERROR_POWER_DOWN = 1
CARD_ERROR_POSSIBLY_REMOVED = 6
APP_ILLEGAL = 6
# UIM PIN states and application states
PIN_ENABLED_NOT_VERIFIED = 1
PIN_ENABLED_VERIFIED = 2
PIN_BLOCKED = 4
APP_PIN_REQUIRED = 2
APP_PUK_REQUIRED = 3
APP_READY = 7

# service, major, minor reported by CTL get version info by default
DEFAULT_VERSIONS = [
    (0x00, 1, 5),   # ctl
    (0x01, 1, 67),  # wds
    (0x02, 1, 14),  # dms
    (0x03, 1, 25),  # nas
    (0x05, 1, 10),  # wms
    (0x0b, 1, 58),  # uim
    (0x1a, 1, 18),  # wda
]


def tlv_bytes(tlvs):
    out = b""
    for t, value in tlvs:
        data = bytes.fromhex(value) if isinstance(value, str) else bytes(value)
        out += struct.pack("<BH", int(t), len(data)) + data
    return out


def result_tlv(result, error):
    return struct.pack("<BHHH", 0x02, 4, result, error)


def parse_tlvs(buf):
    tlvs = []
    off = 0
    while off + 3 <= len(buf):
        t, length = struct.unpack_from("<BH", buf, off)
        off += 3
        tlvs.append([t, buf[off:off + length].hex()])
        off += length
    return tlvs


def to_int(v):
    if isinstance(v, str):
        return int(v, 0)
    return int(v)


class Fixtures:
    """Replies keyed by (service, message). A list of replies for the same key
    is consumed in order; the last one stays. Replies with "ip_family" are a
    sequence of their own for that family."""

    def __init__(self):
        self.replies = {}
        self.versions = list(DEFAULT_VERSIONS)

    def add(self, entry):
        key = (to_int(entry["service"]), to_int(entry["message"]))
        reply = {
            "result": to_int(entry.get("result", 0)),
            "error": to_int(entry.get("error", 0)),
            "tlvs": [[to_int(t), v] for t, v in entry.get("tlvs", [])],
            "match": entry.get("match"),
            "ip_family": entry.get("ip_family"),
        }
        if entry.get("replace", False):
            self.replies[key] = [reply]
        else:
            self.replies.setdefault(key, []).append(reply)

    def load(self, path):
        with open(path) as f:
            data = json.load(f)
        if "versions" in data:
            self.versions = [tuple(to_int(x) for x in v) for v in data["versions"]]
        for entry in data.get("replies", []):
            self.add(entry)

    def lookup(self, service, message, req_tlvs, ip_family=None):
        replies = self.replies.get((service, message))
        if not replies:
            return None
        candidates = [r for r in replies if self._matches(r, req_tlvs)
                      and r.get("ip_family") in (None, ip_family)]
        # an entry for this family wins over one for any family
        candidates.sort(key=lambda r: r.get("ip_family") is None)
        if not candidates:
            return None
        reply = candidates[0]
        # consume sequenced replies, keep the last; a sequence is per IP
        # family, so an IPv6 sequence does not use up the IPv4 reply
        later = replies[replies.index(reply) + 1:]
        if any(r.get("ip_family") == reply.get("ip_family") for r in later):
            replies.remove(reply)
        return reply

    @staticmethod
    def _matches(reply, req_tlvs):
        match = reply.get("match")
        if not match:
            return True
        have = {t: v for t, v in req_tlvs}
        for t, v in match.items():
            if have.get(to_int(t)) != v.lower():
                return False
        return True


def load_services():
    """The service modules in tests/fake/, by service number."""
    out = {}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake")
    if not os.path.isdir(path):
        return out
    for name in sorted(os.listdir(path)):
        if not name.endswith(".py") or name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location("fake_" + name[:-3], os.path.join(path, name))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out[mod.SERVICE] = mod
    return out


class FakeDevice:
    def __init__(self, path, fixtures, logfile=None, verbose=False):
        self.path = path
        self.fixtures = fixtures
        self.verbose = verbose
        self.master = None
        self.slave = None
        self.rxbuf = b""
        self.log = []
        self.logfile = open(logfile, "a") if logfile else None
        self.muted = False
        self.drops = {}
        self.delay = 0.0
        self.garbage = b""
        self.garbage_count = 0
        self.split_count = 0
        self.split_delay = 0.05
        self.fail_cid = {}  # service -> [count, error]
        self.pending = []  # (due, bytes)
        self.cids = {}
        self.sim_listeners = set()
        self.next_cid = {}
        # built-in modem state
        self.opmode = DMS_OPMODE_LOW_POWER
        self.families = {}   # wds client -> ip family
        self.sessions = {}   # packet data handle -> wds client
        self.next_handle = 0x10000001
        self.refused_apn = None     # start network refuses APNs with this end
        self.refused_family = None
        self.refused_verbose = None  # its verbose call end reason
        self.refused_count = 0       # refusals left, 0: no limit
        self.held_family = None      # start network of this family waits
        self.held = []               # the answers that wait
        self.attached = True         # packet switched attach (NAS)
        self.detach_answer_first = False
        self.attach_auto = True      # an attach request attaches at once
        self.sim = None      # set by sim_lock or sim_card
        self.sim_listeners = set()  # UIM clients registered for card status
        self.services = load_services()
        for mod in self.services.values():
            mod.init(self)
        self.appear()

    # --- device node -----------------------------------------------------
    def appear(self):
        if self.master is not None:
            return
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave, termios.TCSANOW)
        tty.setraw(self.master, termios.TCSANOW)
        os.set_blocking(self.master, False)
        slave_name = os.ttyname(self.slave)
        tmp = self.path + ".tmp"
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        os.symlink(slave_name, tmp)
        os.replace(tmp, self.path)
        self.rxbuf = b""
        self.pending = []
        self.cids = {}
        self.sim_listeners = set()
        # a device that appears again is a modem that started over
        self.opmode = DMS_OPMODE_LOW_POWER
        self.families = {}
        self.sessions = {}
        self.debug("appeared at %s -> %s" % (self.path, slave_name))

    def vanish(self):
        if self.master is None:
            return
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        # Closing the master makes reads on the slave return EIO/EOF, like a
        # cdc-wdm node whose USB device went away.
        os.close(self.master)
        os.close(self.slave)
        self.master = None
        self.slave = None
        self.pending = []
        self.debug("vanished")

    def debug(self, msg):
        if self.verbose:
            sys.stderr.write("fakeqmi: %s\n" % msg)
            sys.stderr.flush()

    # --- framing ---------------------------------------------------------
    def on_readable(self):
        try:
            data = os.read(self.master, 65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            return
        if not data:
            return
        self.rxbuf += data
        while len(self.rxbuf) >= 3:
            if self.rxbuf[0] != 0x01:
                # resync on garbage
                self.rxbuf = self.rxbuf[1:]
                continue
            length = struct.unpack_from("<H", self.rxbuf, 1)[0]
            total = length + 1
            if len(self.rxbuf) < total:
                break
            frame = self.rxbuf[:total]
            self.rxbuf = self.rxbuf[total:]
            self.handle_frame(frame)

    def send(self, frame):
        if self.master is None:
            return
        due = time.monotonic() + self.delay
        if self.garbage_count > 0:
            self.garbage_count -= 1
            frame = self.garbage + frame
        if self.split_count > 0:
            self.split_count -= 1
            half = len(frame) // 2
            self.pending.append((due, frame[:half]))
            self.pending.append((due + self.split_delay, frame[half:]))
            return
        self.pending.append((due, frame))

    def flush_due(self):
        if self.master is None:
            return
        # bytes go out in the order they were queued: a reply split in two
        # parts must not let a later reply in between
        now = time.monotonic()
        while self.pending and self.pending[0][0] <= now:
            _, frame = self.pending.pop(0)
            try:
                os.write(self.master, frame)
            except OSError:
                pass

    def next_timeout(self):
        if not self.pending:
            return None
        return max(0.0, self.pending[0][0] - time.monotonic())

    @staticmethod
    def build(service, client, sdu_flags, tid, message, payload, ctl):
        if ctl:
            sdu = struct.pack("<BBHH", sdu_flags, tid & 0xff, message, len(payload)) + payload
        else:
            sdu = struct.pack("<BHHH", sdu_flags, tid & 0xffff, message, len(payload)) + payload
        qmux_len = 5 + len(sdu)
        return struct.pack("<BHBBB", 0x01, qmux_len, 0x80, service, client) + sdu

    # --- request handling ------------------------------------------------
    def handle_frame(self, frame):
        _, _, _, service, client = struct.unpack_from("<BHBBB", frame, 0)
        ctl = service == SVC_CTL
        if ctl:
            _, tid, message, tlv_len = struct.unpack_from("<BBHH", frame, 6)
            tlvs = parse_tlvs(frame[12:12 + tlv_len])
        else:
            _, tid, message, tlv_len = struct.unpack_from("<BHHH", frame, 6)
            tlvs = parse_tlvs(frame[13:13 + tlv_len])

        entry = {"t": round(time.monotonic(), 3), "service": service, "client": client,
                 "tid": tid, "message": message, "tlvs": tlvs}
        self.log.append(entry)
        if self.logfile:
            self.logfile.write(json.dumps(entry) + "\n")
            self.logfile.flush()
        self.debug("rx svc %d cid %d tid %d msg 0x%04x" % (service, client, tid, message))

        if self.muted:
            return
        key = (service, message)
        if self.drops.get(key, 0) > 0:
            self.drops[key] -= 1
            return

        if ctl:
            self.handle_ctl(client, tid, message, tlvs)
        else:
            self.handle_service(service, client, tid, message, tlvs)

    def reply(self, service, client, tid, message, result, error, tlvs, ctl=False):
        payload = result_tlv(result, error) + tlv_bytes(tlvs)
        flags = CTL_FLAG_RESPONSE if ctl else SVC_FLAG_RESPONSE
        self.send(self.build(service, client, flags, tid, message, payload, ctl))

    def handle_ctl(self, client, tid, message, tlvs):
        req = {t: bytes.fromhex(v) for t, v in tlvs}
        if message == CTL_SYNC:
            # every client is released, and with it its data session
            self.cids = {}
            self.sim_listeners = set()
            self.families = {}
            self.sessions = {}
            self.reply(0, client, tid, message, 0, 0, [], ctl=True)
        elif message == CTL_GET_VERSION_INFO:
            body = struct.pack("<B", len(self.fixtures.versions))
            for svc, major, minor in self.fixtures.versions:
                body += struct.pack("<BHH", svc, major, minor)
            self.reply(0, client, tid, message, 0, 0, [[0x01, body.hex()]], ctl=True)
        elif message == CTL_ALLOCATE_CID:
            svc = req.get(0x01, b"\x00")[0]
            fail = self.fail_cid.get(svc)
            if fail and fail[0] > 0:
                fail[0] -= 1
                self.reply(0, client, tid, message, 1, fail[1], [], ctl=True)
                return
            cid = self.next_cid.get(svc, 1)
            self.next_cid[svc] = cid % 254 + 1
            self.cids.setdefault(svc, []).append(cid)
            self.reply(0, client, tid, message, 0, 0, [[0x01, bytes([svc, cid]).hex()]], ctl=True)
        elif message == CTL_RELEASE_CID:
            data = req.get(0x01, b"\x00\x00")
            svc, cid = data[0], data[1]
            if cid in self.cids.get(svc, []):
                self.cids[svc].remove(cid)
                if svc == SVC_UIM:
                    self.sim_listeners.discard(cid)
                if svc == SVC_WDS:
                    self.families.pop(cid, None)
                    for h in [h for h, c in self.sessions.items() if c == cid]:
                        del self.sessions[h]
                self.reply(0, client, tid, message, 0, 0, [[0x01, data.hex()]], ctl=True)
            else:
                self.reply(0, client, tid, message, 1, QMI_ERR_INVALID_CLIENT_ID,
                           [[0x01, data.hex()]], ctl=True)
        elif message == CTL_SET_DATA_FORMAT:
            self.reply(0, client, tid, message, 0, 0, [], ctl=True)
        else:
            fixture = self.fixtures.lookup(0, message, tlvs)
            if fixture:
                self.reply(0, client, tid, message, fixture["result"], fixture["error"],
                           fixture["tlvs"], ctl=True)
            else:
                self.reply(0, client, tid, message, 1, QMI_ERR_NOT_SUPPORTED, [], ctl=True)

    def handle_service(self, service, client, tid, message, tlvs):
        if client not in self.cids.get(service, []):
            self.reply(service, client, tid, message, 1, QMI_ERR_INVALID_CLIENT_ID, [])
            return
        if service == SVC_UIM and self.sim and self.builtin_sim(client, tid, message, tlvs):
            return
        mod = self.services.get(service)
        if mod:
            req = {t: bytes.fromhex(v) for t, v in tlvs}
            ok = lambda out=(): self.reply(service, client, tid, message, 0, 0, list(out))
            fail = lambda err, out=(): self.reply(service, client, tid, message, 1, err, list(out))
            if mod.handle(self, client, message, req, ok, fail):
                return
        if service == SVC_NAS and message == NAS_SERVING_SYSTEM and not self.attached:
            # not the recorded answer, which is attached
            self.reply(service, client, tid, message, 0, 0, [[0x01, "010102020108"]])
            return
        family = self.families.get(client, 4) if service == SVC_WDS else None
        fixture = self.fixtures.lookup(service, message, tlvs, family)
        if fixture is None:
            if not self.builtin(service, client, tid, message, tlvs):
                self.reply(service, client, tid, message, 1, QMI_ERR_NOT_SUPPORTED, [])
            return
        self.reply(service, client, tid, message, fixture["result"], fixture["error"],
                   fixture["tlvs"])

    # --- built-in answers ------------------------------------------------
    def builtin(self, service, client, tid, message, tlvs):
        req = {t: bytes.fromhex(v) for t, v in tlvs}
        ok = lambda out=(): self.reply(service, client, tid, message, 0, 0, list(out))
        fail = lambda err, out=(): self.reply(service, client, tid, message, 1, err, list(out))

        if service == SVC_DMS and message == DMS_GET_OPERATING_MODE:
            ok([[0x01, bytes([self.opmode]).hex()]])
        elif service == SVC_DMS and message == DMS_SET_OPERATING_MODE:
            mode = req.get(0x01, b"\x01")[0]
            if mode == self.opmode:
                fail(QMI_ERR_NO_EFFECT)
                return True
            self.opmode = mode
            if mode != DMS_OPMODE_ONLINE:
                self.end_sessions()
            ok()
        elif service == SVC_WDS and message == WDS_SET_IP_FAMILY:
            self.families[client] = req.get(0x01, b"\x04")[0]
            ok()
        elif service == SVC_NAS and message == NAS_ATTACH_DETACH:
            action = req.get(0x10, b"\0")[0]
            # the DW5821E does both: the sessions end before the answer, or after
            if action == 2 and not self.detach_answer_first:
                self.set_attached(False)
            ok()
            if action == 2:
                if self.detach_answer_first:
                    self.set_attached(False)
            elif action == 1 and self.attach_auto:
                self.set_attached(True)
        elif service == SVC_WDS and message == WDS_START_NETWORK:
            family = self.families.get(client, 4)
            if family == self.held_family:
                self.held.append((service, client, tid, message, tlvs))
            elif self.opmode == DMS_OPMODE_ONLINE and not self.attached:
                fail(QMI_ERR_CALL_FAILED, [[0x10, struct.pack("<H", 3).hex()],
                                           [0x11, struct.pack("<HH", *NO_SERVICE).hex()]])
            elif self.refused_apn and req.get(0x14, b"").decode().endswith(self.refused_apn):
                fail(QMI_ERR_CALL_FAILED, [[0x10, struct.pack("<H", 1013).hex()],
                                           [0x11, struct.pack("<HH", 6, 27).hex()]])
            elif self.opmode != DMS_OPMODE_ONLINE or family == self.refused_family:
                out = [[0x10, struct.pack("<H", 1).hex()]]
                if family == self.refused_family:
                    if self.refused_verbose:
                        out.append([0x11, struct.pack("<HH", *self.refused_verbose).hex()])
                    if self.refused_count:
                        self.refused_count -= 1
                        if not self.refused_count:
                            self.refused_family = None
                fail(QMI_ERR_CALL_FAILED, out)
            elif client in self.sessions.values():
                fail(QMI_ERR_NO_EFFECT)
            else:
                handle = self.next_handle
                self.next_handle += 1
                self.sessions[handle] = client
                ok([[0x01, struct.pack("<I", handle).hex()]])
                self.packet_status(client, WDS_PACKET_CONNECTED)
        elif service == SVC_WDS and message == WDS_STOP_NETWORK:
            handle = struct.unpack("<I", req.get(0x01, b"\0\0\0\0"))[0]
            if handle == 0xffffffff:
                # "disable autoconnect": stops what this client started
                handle = next((h for h, c in self.sessions.items() if c == client), None)
                if handle is None:
                    fail(QMI_ERR_NO_EFFECT)
                    return True
            if handle not in self.sessions:
                fail(QMI_ERR_INVALID_HANDLE)
                return True
            del self.sessions[handle]
            ok()
            self.packet_status(client, WDS_PACKET_DISCONNECTED)
        elif service == SVC_WDS and message == WDS_GET_PACKET_SERVICE_STATUS:
            up = client in self.sessions.values()
            ok([[0x01, bytes([WDS_PACKET_CONNECTED if up else WDS_PACKET_DISCONNECTED]).hex()]])
        else:
            return False
        return True

    def card_status(self):
        """UIM card status TLV 0x10 for the SIM: one card, one USIM."""
        sim = self.sim
        head = struct.pack("<HHHHB", 0, 0xffff, 0xffff, 0xffff, 1)
        if not sim["powered"]:
            return head + struct.pack("<BBBBBB", CARD_ERROR, 0, 0, 0, CARD_ERROR_POWER_DOWN, 0)
        if sim["state"] == "absent":
            return head + struct.pack("<BBBBBB", CARD_ABSENT, 0, 0, 0, 0, 0)
        if sim["state"] == "error":
            return head + struct.pack("<BBBBBB", CARD_ERROR, 0, 0, 0, CARD_ERROR_POSSIBLY_REMOVED, 0)
        pin1, app_state = {
            "pin_required": (PIN_ENABLED_NOT_VERIFIED, APP_PIN_REQUIRED),
            "puk_required": (PIN_BLOCKED, APP_PUK_REQUIRED),
            "ready": (PIN_ENABLED_VERIFIED, APP_READY),
            "illegal": (PIN_ENABLED_VERIFIED, APP_ILLEGAL),
        }[sim["state"]]
        app = struct.pack("<BBBBBB", 2, app_state, 2, 0, 0, 0)
        aid = bytes.fromhex("a0000000871002ff86ff0389ffffffff")
        app += bytes([len(aid)]) + aid
        app += struct.pack("<BBBBBBB", 0, pin1, sim["pin_retries"], sim["puk_retries"], 2, 3, 10)
        card = struct.pack("<BBBBBB", CARD_PRESENT, 0, 3, 10, 0, 1) + app
        return head + card

    def sim_card_changed(self):
        """Send the card status indication to the UIM clients that asked."""
        for client in sorted(self.sim_listeners):
            self.indicate(SVC_UIM, UIM_CARD_STATUS_IND, [[0x10, self.card_status().hex()]], client)

    def builtin_sim(self, client, tid, message, tlvs):
        sim = self.sim
        req = {t: bytes.fromhex(v) for t, v in tlvs}
        retries = lambda: [[0x10, bytes([sim["pin_retries"], sim["puk_retries"]]).hex()]]
        answer = lambda err=0: self.reply(SVC_UIM, client, tid, message, 1 if err else 0, err, retries())

        if message == UIM_GET_CARD_STATUS:
            self.reply(SVC_UIM, client, tid, message, 0, 0, [[0x10, self.card_status().hex()]])
        elif message == UIM_REGISTER_EVENTS:
            mask = struct.unpack("<I", req.get(0x01, b"\0\0\0\0")[:4])[0]
            if mask & 1:
                self.sim_listeners.add(client)
            self.reply(SVC_UIM, client, tid, message, 0, 0, [[0x10, struct.pack("<I", mask & 1).hex()]])
        elif message == UIM_POWER_OFF:
            sim["powered"] = False
            self.reply(SVC_UIM, client, tid, message, 0, 0, [])
        elif message == UIM_POWER_ON:
            sim["powered"] = True
            sim["power_cycles"] += 1
            if sim.get("after_power_cycle"):
                sim["state"] = sim.pop("after_power_cycle")
            self.reply(SVC_UIM, client, tid, message, 0, 0, [])
        elif message == UIM_VERIFY_PIN:
            info = req.get(0x02, b"\0\0")   # 0x01 is the session
            pin = info[2:2 + info[1]].decode(errors="replace")
            if sim["state"] == "puk_required":
                answer(QMI_ERR_PIN_BLOCKED)
            elif pin == sim["pin"]:
                sim["state"] = "ready"
                sim["pin_retries"] = 3
                answer()
            else:
                sim["pin_retries"] -= 1
                if sim["pin_retries"] == 0:
                    sim["state"] = "puk_required"
                answer(QMI_ERR_INCORRECT_PIN)
        elif message == UIM_UNBLOCK_PIN:
            info = req.get(0x02, b"\0\0\0")   # 0x01 is the session
            puk = info[2:2 + info[1]].decode(errors="replace")
            rest = info[2 + info[1]:]
            new_pin = rest[1:1 + rest[0]].decode(errors="replace") if rest else ""
            if puk == sim["puk"] and new_pin:
                sim.update(state="ready", pin=new_pin, pin_retries=3, puk_retries=10)
                answer()
            else:
                sim["puk_retries"] = max(sim["puk_retries"] - 1, 0)
                answer(QMI_ERR_INCORRECT_PIN)
        else:
            return False
        return True

    def packet_status(self, client, status, end_reason=None, verbose=None):
        tlvs = [[0x01, bytes([status, 0]).hex()],
                [0x12, bytes([self.families.get(client, 4)]).hex()]]
        if end_reason is not None:
            tlvs.append([0x10, struct.pack("<H", end_reason).hex()])
        if verbose is not None:
            tlvs.append([0x11, struct.pack("<HH", *verbose).hex()])
        self.indicate(SVC_WDS, WDS_GET_PACKET_SERVICE_STATUS, tlvs, client)

    def set_attached(self, on):
        """The modem attaches or detaches (packet switched); it stays
        registered, as the DW5821E says it does. A detach ends the sessions."""
        self.attached = on
        if not on:
            self.end_sessions(1, (3, 1028))
        self.indicate(SVC_NAS, NAS_SERVING_SYSTEM, [[0x01, "0101%s020108" % ("01" if on else "02")]])

    def end_sessions(self, end_reason=None, verbose=None):
        for handle, client in list(self.sessions.items()):
            del self.sessions[handle]
            self.packet_status(client, WDS_PACKET_DISCONNECTED, end_reason, verbose)

    def indicate(self, service, message, tlvs, client=0xff):
        payload = tlv_bytes(tlvs)
        ctl = service == SVC_CTL
        flags = CTL_FLAG_INDICATION if ctl else SVC_FLAG_INDICATION
        self.send(self.build(service, client, flags, 0, message, payload, ctl))

    # --- control socket --------------------------------------------------
    def control(self, req):
        cmd = req.get("cmd")
        if cmd == "log":
            return {"log": self.log}
        if cmd == "clear_log":
            self.log = []
        elif cmd == "mute":
            self.muted = bool(req.get("on", True))
        elif cmd == "drop":
            key = (to_int(req["service"]), to_int(req["message"]))
            self.drops[key] = self.drops.get(key, 0) + to_int(req.get("count", 1))
        elif cmd == "delay":
            self.delay = to_int(req.get("ms", 0)) / 1000.0
        elif cmd == "garbage":
            self.garbage = bytes.fromhex(req.get("hex", "00"))
            self.garbage_count = to_int(req.get("count", 1))
        elif cmd == "split":
            self.split_count = to_int(req.get("count", 1))
            self.split_delay = to_int(req.get("ms", 50)) / 1000.0
        elif cmd == "fail_cid":
            self.fail_cid[to_int(req["service"])] = [to_int(req.get("count", 1)),
                                                    to_int(req.get("error", 5))]
        elif cmd == "respond":
            entry = dict(req)
            entry.pop("cmd")
            self.fixtures.add(entry)
        elif cmd == "indicate":
            self.indicate(to_int(req["service"]), to_int(req["message"]),
                          [[to_int(t), v] for t, v in req.get("tlvs", [])],
                          to_int(req.get("client", 0xff)))
        elif cmd == "vanish":
            self.vanish()
        elif cmd == "appear":
            self.appear()
        elif cmd == "modem":
            return {"opmode": self.opmode,
                    "sessions": {str(h): c for h, c in self.sessions.items()},
                    "families": {str(c): f for c, f in self.families.items()}}
        elif cmd == "drop_session":
            verbose = req.get("verbose")
            self.end_sessions(end_reason=to_int(req.get("reason", 2)),
                              verbose=None if verbose is None else (to_int(verbose[0]), to_int(verbose[1])))
        elif cmd == "sim_lock":
            blocked = req.get("state") == "puk_required"
            self.sim = {"state": "puk_required" if blocked else "pin_required",
                        "pin": str(req.get("pin", "1234")), "puk": str(req.get("puk", "12345678")),
                        "pin_retries": 0 if blocked else 3, "puk_retries": 10,
                        "powered": True, "power_cycles": 0}
        elif cmd == "sim_card":
            if not self.sim:
                self.sim = {"pin": "1234", "puk": "12345678", "pin_retries": 3, "puk_retries": 10,
                            "powered": True, "power_cycles": 0}
            self.sim["state"] = req.get("state", "ready")
            if req.get("after_power_cycle"):
                self.sim["after_power_cycle"] = req["after_power_cycle"]
            if req.get("indicate"):
                self.sim_card_changed()
        elif cmd == "sim":
            return {k: v for k, v in (self.sim or {}).items() if k not in ("pin", "puk")}
        elif cmd == "refuse_apn":
            self.refused_apn = req.get("end")
        elif cmd == "refuse_family":
            self.refused_family = req.get("family")
            self.refused_verbose = req.get("verbose")
            self.refused_count = to_int(req.get("count", 0))
        elif cmd == "hold_family":
            # start network of this family is not answered until family None
            self.held_family = req.get("family")
            if self.held_family is None:
                held, self.held = self.held, []
                for args in held:
                    self.builtin(*args)
        elif cmd == "answer_held":
            # refuse the first count starts that wait
            for _ in range(to_int(req.get("count", 1))):
                service, client, tid, message, _tlvs = self.held.pop(0)
                self.reply(service, client, tid, message, 1, to_int(req["error"]), [])
        elif cmd == "detach_answer_first":
            self.detach_answer_first = bool(req.get("on", True))
        elif cmd == "attach_auto":
            self.attach_auto = bool(req.get("on", True))
        elif cmd == "attach":
            self.set_attached(bool(req.get("on", True)))
        elif cmd == "cids":
            return {"cids": {str(k): v for k, v in self.cids.items()}}
        elif cmd == "fake":
            mod = self.services.get(to_int(req.get("service", -1)))
            if not mod or not hasattr(mod, "control"):
                return {"error": "no service module for %r" % req.get("service")}
            return mod.control(self, req)
        elif cmd == "quit":
            return {"quit": True}
        else:
            return {"error": "unknown command %r" % cmd}
        return {"ok": True}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--path", required=True, help="path of the fake device node")
    ap.add_argument("--control", help="unix socket for run-time control")
    ap.add_argument("--fixtures", action="append", default=[], help="fixture file(s)")
    ap.add_argument("--log", help="append every request as JSON line to this file")
    ap.add_argument("--ready", help="create this file once the device exists")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    fixtures = Fixtures()
    for f in args.fixtures:
        fixtures.load(f)

    dev = FakeDevice(args.path, fixtures, args.log, args.verbose)

    ctrl = None
    clients = {}
    if args.control:
        try:
            os.unlink(args.control)
        except FileNotFoundError:
            pass
        ctrl = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ctrl.bind(args.control)
        ctrl.listen(4)

    if args.ready:
        open(args.ready, "w").close()

    running = True
    while running:
        rlist = []
        if dev.master is not None:
            rlist.append(dev.master)
        if ctrl:
            rlist.append(ctrl)
        rlist.extend(clients.keys())
        timeout = dev.next_timeout()
        if timeout is None:
            timeout = 1.0
        try:
            readable, _, _ = select.select(rlist, [], [], timeout)
        except InterruptedError:
            continue
        for r in readable:
            if r is dev.master:
                dev.on_readable()
            elif r is ctrl:
                conn, _ = ctrl.accept()
                clients[conn] = b""
            else:
                try:
                    data = r.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    clients.pop(r, None)
                    r.close()
                    continue
                clients[r] += data
                while b"\n" in clients[r]:
                    line, clients[r] = clients[r].split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        resp = dev.control(json.loads(line))
                    except Exception as e:  # report, keep serving
                        resp = {"error": str(e)}
                    r.sendall((json.dumps(resp) + "\n").encode())
                    if resp.get("quit"):
                        running = False
        dev.flush_due()

    dev.vanish()


if __name__ == "__main__":
    main()
