# SPDX-License-Identifier: GPL-2.0-or-later
"""SAR on the fake device: the RF SAR state, kept between set and get.

The modem starts in state 0 (the default state). "RF Set State" stores the
state from request TLV 0x01; "RF Get State" answers with it in TLV 0x10.
Both are 32 bit, little endian (libqmi's QmiSarRfState).

    {"cmd": "fake", "service": 17, "state": 3, "enabled": false,
     "max_state": 8}
        -> {"state": n, "enabled": bool, "max_state": n}
        sets the given fields first; a state above max_state is refused
        with "invalid argument", as a modem refuses a state its firmware
        does not define; disabled, the requests go to the fixtures (by
        default: "not supported", a modem without SAR)
"""

import struct

SERVICE = 0x11

RF_SET_STATE = 0x0001
RF_GET_STATE = 0x0002

QMI_ERR_MISSING_ARGUMENT = 0x0011
QMI_ERR_INVALID_ARGUMENT = 0x0030


def init(dev):
    dev.sar_state = 0
    dev.sar_max_state = 8
    dev.sar_enabled = True


def handle(dev, client, message, req, ok, fail):
    if not dev.sar_enabled:
        return False
    if message == RF_SET_STATE:
        if 0x01 not in req or len(req[0x01]) != 4:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        state = struct.unpack("<I", req[0x01])[0]
        if state > dev.sar_max_state:
            fail(QMI_ERR_INVALID_ARGUMENT)
            return True
        dev.sar_state = state
        ok()
        return True
    if message == RF_GET_STATE:
        ok([[0x10, struct.pack("<I", dev.sar_state).hex()]])
        return True
    return False


def control(dev, req):
    if "state" in req:
        dev.sar_state = int(req["state"])
    if "max_state" in req:
        dev.sar_max_state = int(req["max_state"])
    if "enabled" in req:
        dev.sar_enabled = bool(req["enabled"])
    return {"state": dev.sar_state, "enabled": dev.sar_enabled,
            "max_state": dev.sar_max_state}
