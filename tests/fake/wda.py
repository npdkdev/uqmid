# SPDX-License-Identifier: GPL-2.0-or-later
"""WDA on the fake device: the data format, kept between set and get.

The modem starts with 802.3 and no aggregation. "Set data format" changes
what the request carries and answers with the whole format, as modems do;
"get data format" answers with it.

    {"cmd": "fake", "service": 26, "format": {...}, "enabled": false}
        -> {"format": {...}, "enabled": bool}
        sets the given fields first; disabled, the requests go to the
        fixtures (by default: "not supported", a modem without WDA)
"""

import struct

SERVICE = 0x1a

SET_DATA_FORMAT = 0x0020
GET_DATA_FORMAT = 0x0021

# field: (request TLV, answer TLV, struct format)
FIELDS = {
    "qos_format": (0x10, 0x10, "<B"),
    "link_layer_protocol": (0x11, 0x11, "<I"),
    "ul_aggregation_protocol": (0x12, 0x12, "<I"),
    "dl_aggregation_protocol": (0x13, 0x13, "<I"),
    "dl_max_datagrams": (0x15, 0x15, "<I"),
    "dl_max_size": (0x16, 0x16, "<I"),
    "ul_max_datagrams": (0x1b, 0x17, "<I"),
    "ul_max_size": (0x1c, 0x18, "<I"),
    "dl_min_padding": (0x19, 0x1a, "<I"),
    "flow_control": (0x1a, 0x1b, "<B"),
}

LINK_802_3 = 1


def init(dev):
    dev.wda = {name: 0 for name in FIELDS}
    dev.wda["link_layer_protocol"] = LINK_802_3
    dev.wda_enabled = True


def answer(dev):
    return [[out, struct.pack(fmt, dev.wda[name]).hex()]
            for name, (_, out, fmt) in sorted(FIELDS.items(), key=lambda f: f[1][1])]


def handle(dev, client, message, req, ok, fail):
    if not dev.wda_enabled:
        return False
    if message == SET_DATA_FORMAT:
        for name, (tlv, _, fmt) in FIELDS.items():
            if tlv in req:
                dev.wda[name] = struct.unpack(fmt, req[tlv])[0]
        ok(answer(dev))
        return True
    if message == GET_DATA_FORMAT:
        ok(answer(dev))
        return True
    return False


def control(dev, req):
    for name, value in req.get("format", {}).items():
        if name not in FIELDS:
            return {"error": "unknown field %r" % name}
        dev.wda[name] = value
    if "enabled" in req:
        dev.wda_enabled = bool(req["enabled"])
    return {"format": dict(dev.wda), "enabled": dev.wda_enabled}
