# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the NAS commands of uqmi, through uqmid.

Every NAS command of uqmi is run twice per case: through the `uqmi` method
and through its per-command method, each compared with upstream uqmi on its
own fake device. Besides the comparison of golden.py, check_strict() also
compares the printed JSON with key order and repeated keys kept, because
some NAS replies repeat a key inside one object (uqmi adds several
"neighboring_geran" tables to "umts_info") and a dict comparison would hide
a difference there.

The fake device keeps the system selection preference between set and get
(tests/fake/nas.py), so a set followed by --get-plmn shows what was sent.
Every other reply comes from tests/fixtures/golden/nas.json or is put on
both devices by the test (respond()). All values are made up: MCC 001 is
the test network code, cell ids and channels are arbitrary.

Values of enums that uqmi prints through a lookup table but that are not in
the table make upstream uqmi read past the table or through a NULL entry
(a crash). uqmid prints "unknown" there (docs/ubus-api.md, "Service
`nas`"); those cases are checked on uqmid only.
"""

import json
import struct
import subprocess
import time
import unittest

from golden import GoldenTestCase, OBJ, method_args, parse_printed

NAS = 0x03

NETWORK_SCAN = 0x21
NETWORK_REGISTER = 0x22
SERVING_SYSTEM = 0x24
SET_SYSTEM_SELECTION = 0x33
GET_SYSTEM_SELECTION = 0x34
CELL_LOCATION_INFO = 0x43
SYSTEM_INFO = 0x4d
SIGNAL_INFO = 0x4f
TX_RX_INFO = 0x5a
LTE_CPHY_CA_INFO = 0xac

# QMI errors (qmi-errors.h)
ERR_NO_EFFECT = 26
ERR_DEVICE_NOT_READY = 52
ERR_NOT_SUPPORTED = 94

# radio interfaces
RADIO_GSM, RADIO_UMTS, RADIO_LTE, RADIO_5GNR = 4, 5, 8, 12


def h(fmt, *values):
    return struct.pack(fmt, *values).hex()


# --- replies, built field by field (layouts: data/qmi-service-nas.json) ---

def signal_lte(rssi=-67, rsrq=-9, rsrp=-95, snr=124):
    return [0x14, h("<bbhh", rssi, rsrq, rsrp, snr)]


def signal_5g(rsrp=-88, snr=105):
    return [0x17, h("<hh", rsrp, snr)]


def signal_5g_ext(rsrq=-11):
    return [0x18, h("<h", rsrq)]


def scan_networks(*nets):
    """nets: (mcc, mnc, status bits, description)"""
    data = struct.pack("<H", len(nets))
    for mcc, mnc, status, desc in nets:
        d = desc.encode()
        data += struct.pack("<HHBB", mcc, mnc, status, len(d)) + d
    return [0x10, data.hex()]


def scan_rats(*rats):
    """rats: (mcc, mnc, radio interface)"""
    data = struct.pack("<H", len(rats))
    for mcc, mnc, radio in rats:
        data += struct.pack("<HHb", mcc, mnc, radio)
    return [0x11, data.hex()]


def serving(state=1, radios=(RADIO_LTE,)):
    return [0x01, h("<BBBBB", state, 1, 1, 2, len(radios)) +
            bytes(r & 0xff for r in radios).hex()]


def serving_plmn(mcc=1, mnc=1, desc="Example"):
    d = desc.encode()
    return [0x12, h("<HHB", mcc, mnc, len(d)) + d.hex()]


def service_status(tlv, status=2, true_status=2, preferred=1):
    return [tlv, h("<BBB", status, true_status, preferred)]


def sysinfo_common(domain=2, cap=3, roaming=0, forbidden=0, lac=None,
                   cid=0x00010203, mcc=b"001", mnc=b"01\xff", valid=1):
    """the fields gsm, wcdma, lte and 5gnr system info v2 start with"""
    return struct.pack("<BBBBBBBBBHBIBBBB3s3s",
                       valid, domain, valid, cap, valid, roaming, valid, forbidden,
                       1 if lac is not None else 0, lac or 0,
                       1 if cid is not None else 0, cid or 0,
                       0, 0, 0, valid, mcc, mnc)


def sysinfo_gsm(**kw):
    return [0x17, (sysinfo_common(**kw) + struct.pack("<BBBB", 1, 1, 1, 0)).hex()]


def sysinfo_wcdma(**kw):
    return [0x18, (sysinfo_common(**kw) + struct.pack("<BBBBBH", 1, 0, 1, 2, 1, 77)).hex()]


def sysinfo_lte(tac=0x0102, **kw):
    return [0x19, (sysinfo_common(**kw) + struct.pack("<BH", tac is not None, tac or 0)).hex()]


def sysinfo_5gnr(tac=0x0304, **kw):
    return [0x4b, (sysinfo_common(**kw) + struct.pack("<BH", tac is not None, tac or 0)).hex()]


def lte_cells(*cells, rxlev=True):
    """cells: (pci, rsrq, rsrp, rssi, rx level)"""
    data = struct.pack("<B", len(cells))
    for c in cells:
        data += struct.pack("<Hhhhh", *c)
    return data


def cell_intra_lte(idle=1, earfcn=1300, cells=((101, -95, -1000, -650, 20),)):
    return [0x13, (struct.pack("<B3sHIHHBBBB", idle, b"\x00\xf1\x10", 0x0102,
                               0x00010203, earfcn, 101, 5, 6, 7, 8) +
                   lte_cells(*cells)).hex()]


def cell_inter_lte(idle=1, freqs=((6300, ((202, -110, -1100, -700, 10),)),)):
    data = struct.pack("<BB", idle, len(freqs))
    for earfcn, cells in freqs:
        data += struct.pack("<HBBB", earfcn, 2, 30, 4) + lte_cells(*cells)
    return [0x14, data.hex()]


def cell_umts(neighbors_geran=((60, 1, 2, -80), (61, 3, 4, -85))):
    data = struct.pack("<H3sHHHhhB", 0x1234, b"\x00\xf1\x10", 0x0102, 10700, 300,
                       -90, -12, 2)
    data += struct.pack("<HHhh", 10712, 301, -95, -14)
    data += struct.pack("<HHhh", 10737, 302, -99, -16)
    data += struct.pack("<B", len(neighbors_geran))
    for g in neighbors_geran:
        data += struct.pack("<HBBh", *g)
    return [0x11, data.hex()]


def cell_lte_gsm(idle=1):
    data = struct.pack("<BB", idle, 1)
    data += struct.pack("<BBBBB", 3, 20, 10, 255, 1)
    data += struct.pack("<HBBBhh", 60, 0, 1, 7, -800, 12)
    return [0x15, data.hex()]


def cell_lte_wcdma(idle=1):
    data = struct.pack("<BB", idle, 1)
    data += struct.pack("<HBHHB", 10700, 2, 30, 10, 1)
    data += struct.pack("<Hhhh", 300, -950, -120, 5)
    return [0x16, data.hex()]


def cell_umts_lte():
    data = struct.pack("<IB", 2, 1)
    data += struct.pack("<HHffhB", 1300, 101, -95.5, -10.25, 18, 0)
    return [0x18, data.hex()]


def cell_nr5g():
    return [0x2f, h("<3s3sQHhhh", b"\x00\xf1\x10", b"\x00\x00\x07",
                    0x0000000a0b0c, 303, -110, -950, 150)]


def cell_nr5g_arfcn(arfcn=627264):
    return [0x2e, h("<I", arfcn)]


def chain(tlv, tuned=1, rx_power=-650, ecio=90, rscp=850, rsrp=950, phase=0xffffffff):
    return [tlv, h("<BiiiiI", tuned, rx_power, ecio, rscp, rsrp, phase)]


def tx_info(traffic=1, power=230):
    return [0x12, h("<Bi", traffic, power)]


def ca_pcell(pci=101, channel=1300, bw=5, band=3):
    return [0x13, h("<HHIH", pci, channel, bw, band)]


def ca_scell(pci=202, channel=6300, bw=3, band=20, state=2):
    return [0x12, h("<HHIHI", pci, channel, bw, band, state)]


def ca_scell_index(index=1):
    return [0x14, h("<B", index)]


def ca_scells(*cells):
    """cells: (pci, channel, bw, band, state, index)"""
    data = struct.pack("<B", len(cells))
    for c in cells:
        data += struct.pack("<HHIHIB", *c)
    return [0x15, data.hex()]


# the normal replies, also in tests/fixtures/golden/nas.json
# (regenerate with: python3 test_golden_nas.py --fixture)
NORMAL = {
    NETWORK_REGISTER: [],
    NETWORK_SCAN: [
        scan_networks((1, 1, 0b00000101, "Example"), (1, 2, 0b00010010, "")),
        scan_rats((1, 1, RADIO_LTE), (1, 2, RADIO_UMTS)),
    ],
    SIGNAL_INFO: [signal_lte()],
    SYSTEM_INFO: [
        service_status(0x14),
        sysinfo_lte(),
        [0x1e, h("<H", 5)],             # additional LTE: geo system index
        [0x21, h("<B", 1)],             # LTE voice support
        [0x29, h("<B", 0)],             # IMS voice support
        [0x2f, h("<I", 0)],             # registration restriction
        [0x31, h("<I", 2)],             # LTE registration domain
        [0x44, h("<I", 0)],             # LTE cell access status
        service_status(0x4a, 2, 2, 0),
        sysinfo_5gnr(),
        [0x4e, h("<B", 1)],             # 5G NSA available
        [0x4f, h("<B", 0)],             # DCNR restriction
    ],
    CELL_LOCATION_INFO: [cell_intra_lte(), cell_inter_lte(), cell_nr5g(), cell_nr5g_arfcn()],
    TX_RX_INFO: [chain(0x10), chain(0x11, phase=1234), tx_info()],
    LTE_CPHY_CA_INFO: [ca_pcell(), ca_scell(), ca_scell_index()],
}


def fixture_file():
    replies = [{"service": NAS, "message": msg, "tlvs": tlvs, "replace": True}
               for msg, tlvs in sorted(NORMAL.items())]
    return {"_comment": "generated by test_golden_nas.py --fixture; all values are made up",
            "replies": replies}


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


class Nas(GoldenTestCase):
    fixtures = ["nas.json"]

    # --- helpers -------------------------------------------------------

    def respond(self, message, tlvs, result=0, error=0):
        """the same reply on both devices, replacing the fixture"""
        entry = {"service": NAS, "message": message, "tlvs": tlvs,
                 "result": result, "error": error, "replace": True}
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="respond", **entry)

    def fail(self, message, error=ERR_NOT_SUPPORTED):
        self.respond(message, [], result=1, error=error)

    def ubus_raw(self, method, params, timeout=10):
        cmd = [self.env.ubus_bin, "-s", self.env.sock, "-S", "-t", str(timeout),
               "call", OBJ, method]
        if params is not None:
            cmd.append(json.dumps(params))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        out = r.stdout.strip()
        return r.returncode, Loose.parse(out) if out else None

    def check_strict(self, *args, timeout=10):
        """golden(), with member order, repeated names and unnamed members
        kept (and so also for output that is not valid JSON)"""
        self.clear()
        rc, out, err = self.run_ref(*args, timeout=timeout)
        urc, reply = self.ubus_raw("uqmi", {"args": list(args)}, timeout=timeout)
        self.assertEqual(urc, 0, "uqmi method failed")
        reply = members(reply)
        got = []
        for entry in reply["output"][1]:
            e = members(entry)
            got.append((e.get("name"), e["value"]))
        self.assertEqual(got, printed_loose(out), "output differs")
        self.assertEqual(reply["ok"], rc == 0, "exit code %d, ok %s" % (rc, reply["ok"]))
        self.assertEqual(reply.get("stderr", ""), err, "stderr differs")
        self.check_requests()

    def strict_method(self, method, params=None, timeout=10):
        """golden_method(), compared as check_strict() does; returns
        (status, reply) with the reply as a plain dict where it is JSON"""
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

    def both(self, option, method, params=None, timeout=10):
        """the uqmi method and the per-command method, strictly compared"""
        args = method_args(method, params) if params else [option]
        self.check_strict(*args, timeout=timeout)
        return self.strict_method(method, params, timeout=timeout)

    def uqmid_only(self, method, params=None):
        rc, reply = self.env.ubus(OBJ, method, params)
        return rc, reply

    def ref_crashes(self, *args):
        rc, out, err = self.run_ref(*args)
        self.assertLess(rc, 0, "upstream uqmi did not crash: %r" % out)

    # --- network register --------------------------------------------

    def test_network_register(self):
        self.both("--network-register", "nas_initiate_network_register")
        req = self.dev.requests(NAS, NETWORK_REGISTER)[-1]
        self.assertEqual(req["tlvs"], [[1, "01"]])  # automatic

    def test_network_register_error(self):
        self.fail(NETWORK_REGISTER, ERR_NO_EFFECT)
        rc, reply = self.both("--network-register", "nas_initiate_network_register")
        self.assertEqual((rc, reply), (9, {"error": "No effect"}))

    # --- system selection: modes, preference, roaming, plmn ----------

    def test_set_network_modes(self):
        for modes in ("lte", "umts,lte", "gsm,umts,lte,5gnr", "cdma", "td-scdma", "all",
                      "lte,all"):
            self.golden("--set-network-modes", modes, "--get-plmn")
            self.strict_method("nas_set_system_selection", {"set_network_modes": modes})
        reqs = self.dev.requests(NAS, SET_SYSTEM_SELECTION)
        self.assertEqual(reqs[-1]["tlvs"], [[0x11, "7f00"]])

    def test_set_network_modes_invalid(self):
        for modes in ("bogus", "lte,bogus", "LTE", ""):
            self.golden("--set-network-modes", modes)
            self.strict_method("nas_set_system_selection", {"set_network_modes": modes})
        self.assertEqual(self.dev.requests(NAS, SET_SYSTEM_SELECTION), [])

    def test_set_network_preference(self):
        # anything but gsm and wcdma means automatic, as in uqmi
        for pref in ("gsm", "wcdma", "auto", "bogus"):
            self.golden("--set-network-preference", pref)
            self.strict_method("nas_set_system_selection", {"set_network_preference": pref})
        tlvs = [r["tlvs"] for r in self.dev.requests(NAS, SET_SYSTEM_SELECTION)]
        self.assertEqual([t[0][1] for t in tlvs][-8:],
                         ["01000000"] * 2 + ["02000000"] * 2 + ["00000000"] * 4)

    def test_set_network_roaming(self):
        for mode in ("any", "only", "off"):
            self.golden("--set-network-roaming", mode)
            self.strict_method("nas_set_system_selection", {"set_network_roaming": mode})

    def test_set_network_roaming_invalid(self):
        self.golden("--set-network-roaming", "sometimes")
        rc, reply = self.strict_method("nas_set_system_selection",
                                       {"set_network_roaming": "sometimes"})
        self.assertEqual((rc, reply), (2, {"error": "Invalid argument"}))
        self.assertEqual(self.dev.requests(NAS, SET_SYSTEM_SELECTION), [])

    def test_set_system_selection_combined(self):
        # several options make one request
        args = ["--set-network-modes", "lte,umts", "--set-network-preference", "wcdma",
                "--set-network-roaming", "off"]
        self.golden(*args, "--get-plmn")
        self.strict_method("nas_set_system_selection", {
            "set_network_modes": "lte,umts", "set_network_preference": "wcdma",
            "set_network_roaming": "off"})
        self.assertEqual(len(self.dev.requests(NAS, SET_SYSTEM_SELECTION)), 1)
        # with --set-plmn too: still one request
        self.golden(*args, "--mcc", "1", "--mnc", "2", "--set-plmn", "--get-plmn")
        self.strict_method("nas_set_plmn", {"set_network_modes": "lte", "mcc": "1",
                                            "mnc": "2"})
        req = self.dev.requests(NAS, SET_SYSTEM_SELECTION)[-1]
        self.assertEqual(req["tlvs"], [[0x11, "1000"], [0x16, "0101000200"]])

    def test_set_system_selection_missing(self):
        rc, reply = self.uqmid_only("nas_set_system_selection", {})
        self.assertEqual((rc, reply), (2, {"error": "Missing argument"}))

    def test_set_system_selection_error(self):
        self.fake_nas(enabled=False)
        self.fail(SET_SYSTEM_SELECTION, ERR_DEVICE_NOT_READY)
        self.golden("--set-network-modes", "lte")
        rc, reply = self.strict_method("nas_set_system_selection", {"set_network_modes": "lte"})
        self.assertEqual((rc, reply), (9, {"error": "Device not ready"}))

    def fake_nas(self, **req):
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="fake", service=NAS, **req)

    def test_set_plmn(self):
        cases = [
            {},                                 # automatic
            {"mcc": "1", "mnc": "1"},           # manual
            {"mcc": "001", "mnc": "02"},
            {"mcc": "0"},                       # 0: automatic
            {"mcc": "0", "mnc": "5"},
            {"mcc": "", "mnc": ""},             # empty is 0
            {"mcc": "70000", "mnc": "1"},       # truncated to 16 bits, as in uqmi
        ]
        for params in cases:
            args = method_args("nas_set_plmn", params)
            self.golden(*args, "--get-plmn")
            self.strict_method("nas_set_plmn", params)
            self.both("--get-plmn", "nas_get_plmn")

    def test_set_plmn_invalid(self):
        cases = [
            ({"mnc": "1"}, "No MCC value"),
            ({"mcc": "1"}, "No MNC value"),
            ({"mcc": "x01", "mnc": "1"}, "Invalid MCC value"),
            ({"mcc": "1", "mnc": "1a"}, "Invalid MNC value"),
        ]
        for params, text in cases:
            self.golden(*method_args("nas_set_plmn", params))
            rc, reply = self.strict_method("nas_set_plmn", params)
            self.assertEqual((rc, reply), (2, {"error": text}))
        self.assertEqual(self.dev.requests(NAS, SET_SYSTEM_SELECTION), [])

    def test_mcc_mnc_without_set_plmn(self):
        # --mcc/--mnc only matter for --set-plmn
        self.golden("--mcc", "1", "--mnc", "1", "--set-network-modes", "lte")
        self.strict_method("nas_set_system_selection",
                           {"set_network_modes": "lte", "mcc": "1", "mnc": "1"})

    def test_options_do_not_leak(self):
        # option values are reset between calls, as in a new uqmi process
        self.golden("--mcc", "1", "--mnc", "1", "--set-plmn")
        self.golden("--set-plmn")
        self.strict_method("nas_set_plmn", {"mcc": "1"})
        self.strict_method("nas_set_plmn", {"mnc": "1"})
        self.golden("--set-network-modes", "lte")
        self.golden("--set-network-roaming", "off")
        tlvs = [r["tlvs"] for r in self.dev.requests(NAS, SET_SYSTEM_SELECTION)]
        self.assertEqual(tlvs[-1], [[0x14, "0100"]])  # no mode preference left over

    def test_get_plmn(self):
        self.both("--get-plmn", "nas_get_plmn")
        self.fake_nas(selection={"network_selection": 1, "mcc": 1, "mnc": 7})
        _, reply = self.both("--get-plmn", "nas_get_plmn")
        self.assertEqual(reply, {"mode": "manual", "mcc": 1, "mnc": 7})

    def test_get_plmn_error(self):
        self.fake_nas(enabled=False)
        rc, reply = self.both("--get-plmn", "nas_get_plmn")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    def test_get_plmn_empty(self):
        self.fake_nas(enabled=False)
        self.respond(GET_SYSTEM_SELECTION, [])
        _, reply = self.both("--get-plmn", "nas_get_plmn")
        self.assertEqual(reply, {})

    def test_get_plmn_unknown_mode(self):
        # mode 2..255: upstream reads past its table
        self.fake_nas(selection={"network_selection": 2})
        rc, reply = self.uqmid_only("nas_get_plmn")
        self.assertEqual((rc, reply), (0, {"mode": "unknown"}))

    # --- network scan ------------------------------------------------

    def test_network_scan(self):
        _, reply = self.both("--network-scan", "nas_network_scan")
        self.assertEqual(reply["network_info"][0]["status"], ["current_serving", "home"])
        self.assertEqual(reply["radio_access_technology"][1]["radio"], "umts")

    def test_network_scan_request(self):
        self.golden("--network-scan")
        req, = self.dev.requests(NAS, NETWORK_SCAN)
        self.assertEqual(req["tlvs"], [[0x10, "0f"]])  # gsm, umts, lte, td-scdma

    def test_network_scan_variants(self):
        all_bits = (1, 2, 0xff, "Every status")
        self.respond(NETWORK_SCAN, [scan_networks(all_bits)])  # no RAT TLV
        self.both("--network-scan", "nas_network_scan")
        self.respond(NETWORK_SCAN, [scan_networks(), scan_rats((1, 1, 3), (1, 1, 7),
                                                              (1, 1, -1), (1, 1, 12))])
        _, reply = self.both("--network-scan", "nas_network_scan")
        self.assertEqual([r["radio"] for r in reply["radio_access_technology"]],
                         ["amps", "unknown", "unknown", "5gnr"])
        self.respond(NETWORK_SCAN, [])
        _, reply = self.both("--network-scan", "nas_network_scan")
        self.assertEqual(reply, {"network_info": [], "radio_access_technology": []})

    def test_network_scan_error(self):
        self.fail(NETWORK_SCAN, ERR_DEVICE_NOT_READY)
        rc, reply = self.both("--network-scan", "nas_network_scan")
        self.assertEqual((rc, reply), (9, {"error": "Device not ready"}))

    def test_network_scan_slow(self):
        # a scan takes long: 30 s by default, not the 5 s of other requests
        # (a first call allocates the NAS client, which the delay would slow)
        self.golden("--get-serving-system")
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="delay", ms=6000)
        self.golden("--network-scan", timeout=20)
        rc, reply = self.env.ubus(OBJ, "nas_network_scan", timeout=20)
        self.assertEqual(rc, 0)
        self.assertIn("network_info", reply)

    def test_network_scan_timeout_ms(self):
        self.golden("--get-serving-system")
        self.dev.cmd(cmd="delay", ms=3000)
        start = time.monotonic()
        rc, reply = self.env.ubus(OBJ, "nas_network_scan", {"timeout_ms": 1000})
        self.assertEqual((rc, reply), (7, {"error": "Request timed out"}))
        self.assertLess(time.monotonic() - start, 2.5)

    # --- signal info -------------------------------------------------

    def test_get_signal_info(self):
        _, reply = self.both("--get-signal-info", "nas_get_signal_info")
        self.assertEqual(reply["type"], "lte")

    def test_get_signal_info_types(self):
        cases = [
            [[0x10, h("<bh", -70, -5)]],                        # cdma
            [[0x11, h("<bhBI", -71, -6, 3, 1000)]],             # hdr
            [[0x12, h("<b", -72)]],                             # gsm
            [[0x13, h("<bh", -73, -7)]],                        # wcdma
            [[0x15, h("<b", -74)]],                             # tdma
            [signal_5g(), signal_5g_ext()],                     # 5G SA
            [signal_5g(rsrp=-32768, snr=-32768), signal_5g_ext()],
            [signal_5g(snr=-32768)],
            [signal_lte(), signal_5g(), signal_5g_ext()],       # EN-DC: an array
            [signal_lte(), signal_5g(-32768, -32768)],          # 5G not connected
            [signal_lte(), signal_5g_ext(-32768)],
            [signal_lte(), signal_5g_ext()],                    # EN-DC by rsrq only
            [[0x12, h("<b", -72)], signal_lte()],               # two, one object
            [],
        ]
        for tlvs in cases:
            self.respond(SIGNAL_INFO, tlvs)
            self.both("--get-signal-info", "nas_get_signal_info")

    def test_get_signal_info_endc(self):
        self.respond(SIGNAL_INFO, [signal_lte(), signal_5g(), signal_5g_ext()])
        _, reply = self.both("--get-signal-info", "nas_get_signal_info")
        self.assertEqual([e["type"] for e in reply["value"]], ["lte", "5gnr"])

    def test_get_signal_info_short_tlv(self):
        # a TLV shorter than its layout: uqmi prints what it parsed so far
        self.respond(SIGNAL_INFO, [[0x14, h("<bb", -67, -9)]])
        self.both("--get-signal-info", "nas_get_signal_info")

    def test_get_signal_info_error(self):
        self.fail(SIGNAL_INFO)
        rc, reply = self.both("--get-signal-info", "nas_get_signal_info")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    # --- serving system ------------------------------------------------

    def test_get_serving_system(self):
        self.both("--get-serving-system", "nas_get_serving_system")

    def test_get_serving_system_variants(self):
        cases = [
            [serving(0, ()), [0x10, h("<B", 1)]],
            [serving(2, (RADIO_GSM, RADIO_UMTS)), serving_plmn(1, 2, ""),
             [0x10, h("<B", 0)]],
            [serving(3, (-1, 99)), serving_plmn()],
            [serving(4), serving_plmn(999, 999, "Long name of a made-up network")],
            [serving(200, (RADIO_5GNR,))],      # clamped to unknown by uqmi
            [serving_plmn()],
            [],
        ]
        for tlvs in cases:
            self.respond(SERVING_SYSTEM, tlvs)
            self.both("--get-serving-system", "nas_get_serving_system")

    def test_get_serving_system_error(self):
        self.fail(SERVING_SYSTEM)
        rc, reply = self.both("--get-serving-system", "nas_get_serving_system")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    # --- system info ---------------------------------------------------

    def test_get_system_info(self):
        _, reply = self.both("--get-system-info", "nas_get_system_info")
        self.assertEqual(sorted(reply), ["5gnr", "lte"])

    def test_get_system_info_gsm_wcdma(self):
        self.respond(SYSTEM_INFO, [
            service_status(0x12, 1, 2, 0), sysinfo_gsm(lac=0x0a0b, roaming=1),
            [0x1c, h("<HI", 3, 0)],
            service_status(0x13, 2, 2, 1), sysinfo_wcdma(lac=0x0c0d, cid=0x00030004),
            [0x1d, h("<HI", 0xffff, 0)],
        ])
        _, reply = self.both("--get-system-info", "nas_get_system_info")
        self.assertEqual(reply["wcdma"]["rnc_id"], 3)

    def test_get_system_info_variants(self):
        cases = [
            # status only, no system info
            [service_status(0x14, 0, 0, 0)],
            [service_status(0x12, 4, 3, 1)],
            # every field invalid
            [service_status(0x14), sysinfo_lte(valid=0, cid=None, tac=None)],
            # MNC with three digits
            [service_status(0x14), sysinfo_lte(mnc=b"123")],
            # every value in the tables
            [service_status(0x14, 3, 1, 0), sysinfo_lte(domain=4, cap=0, roaming=12)],
            [service_status(0x14, 1, 4, 0), sysinfo_lte(domain=1, cap=2, roaming=9),
             [0x44, h("<I", 0xff)]],
            [service_status(0x14), sysinfo_lte(), [0x44, h("<I", 3)]],
            # system info without status: not printed
            [sysinfo_lte()],
            [],
        ]
        for tlvs in cases:
            self.respond(SYSTEM_INFO, tlvs)
            self.both("--get-system-info", "nas_get_system_info")

    def test_get_system_info_unknown_values(self):
        # values outside uqmi's tables: upstream reads a NULL entry or past
        # the table; uqmid prints "unknown"
        self.respond(SYSTEM_INFO, [service_status(0x14), sysinfo_lte(),
                                   [0x44, h("<I", 4)]])
        self.ref_crashes("--get-system-info")
        rc, reply = self.uqmid_only("nas_get_system_info")
        self.assertEqual(rc, 0)
        self.assertEqual(reply["lte"]["cell_access_status"], "unknown")

        self.respond(SYSTEM_INFO, [service_status(0x14, 5, 200, 1),
                                   sysinfo_lte(domain=5, cap=255, roaming=13)])
        rc, reply = self.uqmid_only("nas_get_system_info")
        self.assertEqual(rc, 0)
        lte = reply["lte"]
        self.assertEqual([lte[k] for k in ("service_status", "true_service_status",
                                           "domain", "service", "roaming_status")],
                         ["unknown"] * 5)
        # the same through the uqmi method
        rc, reply = self.uqmid_only("uqmi", {"args": ["--get-system-info"]})
        self.assertEqual(reply["output"][0]["value"]["lte"]["domain"], "unknown")

    def test_get_system_info_error(self):
        self.fail(SYSTEM_INFO)
        rc, reply = self.both("--get-system-info", "nas_get_system_info")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    # --- LTE carrier aggregation ---------------------------------------

    def test_get_lte_cphy_ca_info(self):
        _, reply = self.both("--get-lte-cphy-ca-info", "nas_get_lte_cphy_ca_info")
        self.assertEqual(reply["primary"]["band"], 3)
        self.assertEqual(reply["secondary_1"]["state"], "activated")

    def test_get_lte_cphy_ca_info_variants(self):
        cases = [
            [ca_pcell()],
            [ca_pcell(), ca_scell()],                       # no index: "secondary"
            [ca_pcell(), ca_scell(channel=0), ca_scell_index()],  # not shown
            [ca_pcell(bw=6), ca_scell(bw=0xff, state=0)],
            [ca_pcell(channel=40000), ca_scells((202, 6300, 3, 20, 2, 1),
                                               (203, 3000, 2, 7, 1, 2),
                                               (204, 0, 1, 1, 0, 3),
                                               (205, 100, 1, 1, 0, 4))],
            [ca_pcell(channel=10000)],                      # no band for this channel
            [ca_scells()],
            [],
        ]
        for tlvs in cases:
            self.respond(LTE_CPHY_CA_INFO, tlvs)
            self.both("--get-lte-cphy-ca-info", "nas_get_lte_cphy_ca_info")

    def test_get_lte_cphy_ca_info_unknown_values(self):
        self.respond(LTE_CPHY_CA_INFO, [ca_pcell(bw=7)])
        self.ref_crashes("--get-lte-cphy-ca-info")
        rc, reply = self.uqmid_only("nas_get_lte_cphy_ca_info")
        self.assertEqual(rc, 0)
        self.assertEqual(reply["primary"]["bandwidth"], "unknown")

        self.respond(LTE_CPHY_CA_INFO, [ca_pcell(bw=1000), ca_scell(state=3),
                                        ca_scell_index()])
        rc, reply = self.uqmid_only("nas_get_lte_cphy_ca_info")
        self.assertEqual(rc, 0)
        self.assertEqual(reply["primary"]["bandwidth"], "unknown")
        self.assertEqual(reply["secondary_1"]["state"], "unknown")

    def test_get_lte_cphy_ca_info_error(self):
        self.fail(LTE_CPHY_CA_INFO)
        rc, reply = self.both("--get-lte-cphy-ca-info", "nas_get_lte_cphy_ca_info")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    # --- cell location -------------------------------------------------

    def test_get_cell_location_info(self):
        _, reply = self.both("--get-cell-location-info", "nas_get_cell_location_info")
        self.assertEqual(reply["intrafrequency_lte_info"]["band"], 3)

    def test_get_cell_location_info_variants(self):
        cases = [
            [cell_umts()],                      # repeated "neighboring_geran"
            [cell_umts(())],
            [cell_intra_lte(idle=0)],
            [cell_intra_lte(cells=())],
            [cell_inter_lte(idle=0)],
            [cell_inter_lte(freqs=())],         # empty: no table
            [cell_lte_gsm(), cell_lte_wcdma()],
            [cell_lte_gsm(idle=0), cell_lte_wcdma(idle=0)],
            [cell_umts_lte()],
            [cell_nr5g()],
            [cell_nr5g_arfcn()],
            [cell_umts(), cell_intra_lte(), cell_inter_lte(), cell_lte_gsm(),
             cell_lte_wcdma(), cell_umts_lte(), cell_nr5g(), cell_nr5g_arfcn()],
            [[0x10, h("<I3sHHBIHB", 7, b"\x00\xf1\x10", 1, 60, 3, 1, 40, 0)]],  # GERAN: not printed
            [],
        ]
        for tlvs in cases:
            self.respond(CELL_LOCATION_INFO, tlvs)
            self.both("--get-cell-location-info", "nas_get_cell_location_info")

    def test_get_cell_location_info_error(self):
        self.fail(CELL_LOCATION_INFO, ERR_DEVICE_NOT_READY)
        rc, reply = self.both("--get-cell-location-info", "nas_get_cell_location_info")
        self.assertEqual((rc, reply), (9, {"error": "Device not ready"}))

    # --- TX/RX info ----------------------------------------------------

    def test_get_tx_rx_info(self):
        for radio in ("lte", "5gnr", "umts", "gsm"):
            self.both(None, "nas_get_tx_rx_info", {"value": radio})
            self.golden("--get-tx-rx-info", radio)
        sent = {r["tlvs"][0][1] for r in self.dev.requests(NAS, TX_RX_INFO)}
        self.assertEqual(sent, {"08", "0c", "05", "04"})

    def test_get_tx_rx_info_variants(self):
        cases = [
            [chain(0x10, tuned=0), tx_info(traffic=0)],
            [chain(0x10), chain(0x11), chain(0x15, phase=0), chain(0x16, rx_power=0)],
            [tx_info()],
            [],
        ]
        for tlvs in cases:
            self.respond(TX_RX_INFO, tlvs)
            for radio in ("lte", "umts"):
                self.both(None, "nas_get_tx_rx_info", {"value": radio})

    def test_get_tx_rx_info_invalid(self):
        for radio in ("wcdma", "LTE", ""):
            self.golden("--get-tx-rx-info", radio)
            rc, reply = self.strict_method("nas_get_tx_rx_info", {"value": radio})
            self.assertEqual((rc, reply), (2, {"error": "Invalid argument"}))
        self.assertEqual(self.dev.requests(NAS, TX_RX_INFO), [])
        rc, reply = self.uqmid_only("nas_get_tx_rx_info", {})
        self.assertEqual((rc, reply), (2, {"error": "Missing argument 'value'"}))

    def test_get_tx_rx_info_error(self):
        self.fail(TX_RX_INFO)
        rc, reply = self.both(None, "nas_get_tx_rx_info", {"value": "lte"})
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    # --- several commands in one uqmi call ---------------------------

    def test_several_commands(self):
        self.check_strict("--get-serving-system", "--get-signal-info", "--get-plmn",
                          "--get-system-info")
        self.fail(SIGNAL_INFO)
        # stops at the first error, as uqmi does
        self.check_strict("--get-serving-system", "--get-signal-info", "--get-plmn")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--fixture"]:
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "fixtures", "golden", "nas.json")
        with open(path, "w") as f:
            json.dump(fixture_file(), f, indent=1)
            f.write("\n")
    else:
        unittest.main()
