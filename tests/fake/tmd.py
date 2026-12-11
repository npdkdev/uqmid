# SPDX-License-Identifier: GPL-2.0-or-later
"""TMD (thermal mitigation devices) on the fake device.

The modem has a few made-up mitigation devices, each with a maximum level,
a current level and a requested level. "Get mitigation device list"
answers with every id and maximum level (TLV 0x10: a one byte count, then
per device a one byte id length, the id and the maximum level); "get
mitigation level" looks the device id of TLV 0x01 (a one byte length and
the id) up and answers with the current level (TLV 0x10) and the requested
level (TLV 0x11). An unknown id is refused with "invalid argument", a
request without TLV 0x01 with "missing argument". The layout is the one
data/qmi-service-tmd.json defines (docs/plan.md, section 5).

    {"cmd": "fake", "service": 24, "devices": [{"id": "pa", "max_level": 3,
     "level": 1, "requested": 2, "omit": ["requested"]}, ...],
     "raw_list": "<hex>", "enabled": false}
        -> {"devices": [...], "enabled": bool}
        devices replaces the list ("omit" leaves TLV 0x10 or 0x11 out of
        that device's level answer: "level", "requested"); raw_list, when
        set, is sent as TLV 0x10 of the list answer as it is (null: built
        from devices); disabled, the requests go to the fixtures (by
        default: "not supported", a modem without TMD)
"""

import struct

SERVICE = 0x18

GET_DEVICE_LIST = 0x0020
GET_LEVEL = 0x0022

QMI_ERR_MISSING_ARGUMENT = 0x0011
QMI_ERR_INVALID_ARGUMENT = 0x0030

DEFAULT = [
    {"id": "pa", "max_level": 3, "level": 0, "requested": 0},
    {"id": "modem", "max_level": 3, "level": 1, "requested": 2},
    {"id": "modem_skin", "max_level": 15, "level": 4, "requested": 4},
    {"id": "cpuv_restriction_cold", "max_level": 1, "level": 1, "requested": 1},
]


def init(dev):
    dev.tmd = [dict(d) for d in DEFAULT]
    dev.tmd_raw_list = None
    dev.tmd_enabled = True


def device_list(dev):
    if dev.tmd_raw_list is not None:
        return bytes.fromhex(dev.tmd_raw_list)
    body = struct.pack("<B", len(dev.tmd))
    for d in dev.tmd:
        ident = d["id"].encode()
        body += struct.pack("<B", len(ident)) + ident + struct.pack("<B", d["max_level"])
    return body


def handle(dev, client, message, req, ok, fail):
    if not dev.tmd_enabled:
        return False
    if message == GET_DEVICE_LIST:
        ok([[0x10, device_list(dev).hex()]])
        return True
    if message == GET_LEVEL:
        data = req.get(0x01)
        if not data:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        ident = data[1:1 + data[0]].decode(errors="replace")
        for d in dev.tmd:
            if d["id"] == ident and len(data) == 1 + data[0]:
                out = []
                if "level" not in d.get("omit", ()):
                    out.append([0x10, struct.pack("<B", d["level"]).hex()])
                if "requested" not in d.get("omit", ()):
                    out.append([0x11, struct.pack("<B", d["requested"]).hex()])
                ok(out)
                return True
        fail(QMI_ERR_INVALID_ARGUMENT)
        return True
    return False


def control(dev, req):
    if "devices" in req:
        dev.tmd = [dict(d) for d in req["devices"]]
    if "raw_list" in req:
        dev.tmd_raw_list = req["raw_list"]
    if "enabled" in req:
        dev.tmd_enabled = bool(req["enabled"])
    return {"devices": dev.tmd, "enabled": dev.tmd_enabled}
