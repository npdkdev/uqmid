# SPDX-License-Identifier: GPL-2.0-or-later
"""NAS on the fake device: the system selection preference, kept between
set and get.

"Set system selection preference" (0x33) stores what the request carries;
"get system selection preference" (0x34, what uqmi's --get-plmn reads)
answers with it, as a modem does. The modem starts with every mode, any
roaming, automatic network selection and automatic GSM/WCDMA order.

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
}
NETWORK_SELECTION = 0x16        # set: mode u8, mcc u16, mnc u16; get: mode u8
MANUAL_NETWORK_SELECTION = 0x1b  # get: mcc u16, mnc u16, pcs digit u8

MODE_ALL = 0x7f                 # cdma 1x, 1xevdo, gsm, umts, lte, td-scdma, 5gnr
ROAMING_ANY = 0xff


def init(dev):
    dev.nas_sel = {
        "mode_preference": MODE_ALL,
        "roaming_preference": ROAMING_ANY,
        "gsm_wcdma_acquisition_order": 0,
        "network_selection": 0,
        "mcc": 0,
        "mnc": 0,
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
