# SPDX-License-Identifier: GPL-2.0-or-later
"""NAS on the fake device: the system selection preference, kept between
set and get.

"Set system selection preference" (0x33) stores what the request carries;
"get system selection preference" (0x34, what uqmi's --get-plmn reads)
answers with it, as a modem does. The modem starts with every mode, any
roaming, automatic network selection and automatic GSM/WCDMA order, a band
preference, and LTE bands 1, 3, 7 and 20 in both the legacy (0x15) and the
extended LTE band TLV (set 0x24, get 0x23). Setting one LTE band TLV sets
the other too, as a modem does; "extended_lte": null makes a modem that
does not know the extended TLV (get leaves it out, set ignores it).
The NR5G SA and NSA band TLVs (set 0x2f and 0x30, get 0x2c and 0x2d, 8 x u64,
bands n1 to n512) are kept the same way; "nr5g_sa" and "nr5g_nsa" start as
null, a modem without 5G NR (get leaves them out, set ignores them).

    {"cmd": "fake", "service": 3, "selection": {...}, "enabled": false}
        -> {"selection": {...}, "enabled": bool}
        sets the given fields first; disabled, both messages go to the
        fixtures (by default: "not supported")

Every other NAS message is answered from the fixtures.
"""

import struct

SERVICE = 0x03

SET_SYSTEM_SELECTION = 0x0033
GET_SYSTEM_SELECTION = 0x0034

# field: (TLV in set and get, struct format)
FIELDS = {
    "mode_preference": (0x11, "<H"),
    "roaming_preference": (0x14, "<H"),
    "gsm_wcdma_acquisition_order": (0x19, "<I"),
    "band_preference": (0x12, "<Q"),
    "lte_band_preference": (0x15, "<Q"),
}
SET_EXTENDED_LTE = 0x24         # 4 x u64, bands 1 to 256
GET_EXTENDED_LTE = 0x23
# field: (TLV in set, TLV in get), 8 x u64, NR bands n1 to n512
NR5G = {"nr5g_sa": (0x2f, 0x2c), "nr5g_nsa": (0x30, 0x2d)}
NETWORK_SELECTION = 0x16        # set: mode u8, mcc u16, mnc u16; get: mode u8
MANUAL_NETWORK_SELECTION = 0x1b  # get: mcc u16, mnc u16, pcs digit u8

MODE_ALL = 0x7f                 # cdma 1x, 1xevdo, gsm, umts, lte, td-scdma, 5gnr
ROAMING_ANY = 0xff
BANDS_DEFAULT = 0x2000000400e80380   # made up: some GSM/WCDMA bands
LTE_DEFAULT = (1 << 0) | (1 << 2) | (1 << 6) | (1 << 19)   # bands 1, 3, 7, 20


def init(dev):
    dev.nas_sel = {
        "mode_preference": MODE_ALL,
        "roaming_preference": ROAMING_ANY,
        "gsm_wcdma_acquisition_order": 0,
        "network_selection": 0,
        "mcc": 0,
        "mnc": 0,
        "band_preference": BANDS_DEFAULT,
        "lte_band_preference": LTE_DEFAULT,
        "extended_lte": [LTE_DEFAULT, 0, 0, 0],
        "nr5g_sa": None,
        "nr5g_nsa": None,
    }
    dev.nas_enabled = True


def answer(dev):
    sel = dev.nas_sel
    tlvs = [[tlv, struct.pack(fmt, sel[name]).hex()]
            for name, (tlv, fmt) in sorted(FIELDS.items(), key=lambda f: f[1][0])]
    tlvs.append([NETWORK_SELECTION, struct.pack("<B", sel["network_selection"]).hex()])
    if sel["network_selection"] == 1:
        tlvs.append([MANUAL_NETWORK_SELECTION,
                     struct.pack("<HHB", sel["mcc"], sel["mnc"], 0).hex()])
    if sel["extended_lte"] is not None:
        tlvs.append([GET_EXTENDED_LTE, struct.pack("<4Q", *sel["extended_lte"]).hex()])
    for name, (_, tlv) in NR5G.items():
        if sel[name] is not None:
            tlvs.append([tlv, struct.pack("<8Q", *sel[name]).hex()])
    return sorted(tlvs)


def handle(dev, client, message, req, ok, fail):
    if not dev.nas_enabled:
        return False
    if message == SET_SYSTEM_SELECTION:
        for name, (tlv, fmt) in FIELDS.items():
            if tlv in req:
                dev.nas_sel[name] = struct.unpack(fmt, req[tlv])[0]
        if NETWORK_SELECTION in req:
            mode, mcc, mnc = struct.unpack("<BHH", req[NETWORK_SELECTION])
            dev.nas_sel.update(network_selection=mode, mcc=mcc, mnc=mnc)
        if 0x15 in req and dev.nas_sel["extended_lte"] is not None:
            dev.nas_sel["extended_lte"] = [dev.nas_sel["lte_band_preference"], 0, 0, 0]
        if SET_EXTENDED_LTE in req and dev.nas_sel["extended_lte"] is not None:
            masks = list(struct.unpack("<4Q", req[SET_EXTENDED_LTE]))
            dev.nas_sel["extended_lte"] = masks
            dev.nas_sel["lte_band_preference"] = masks[0]
        for name, (tlv, _) in NR5G.items():
            if tlv in req and dev.nas_sel[name] is not None:
                dev.nas_sel[name] = list(struct.unpack("<8Q", req[tlv]))
        ok([])
        return True
    if message == GET_SYSTEM_SELECTION:
        ok(answer(dev))
        return True
    return False


def control(dev, req):
    for name, value in req.get("selection", {}).items():
        if name not in dev.nas_sel:
            return {"error": "unknown field %r" % name}
        dev.nas_sel[name] = value
    if "enabled" in req:
        dev.nas_enabled = bool(req["enabled"])
    return {"selection": dict(dev.nas_sel), "enabled": dev.nas_enabled}
