# SPDX-License-Identifier: GPL-2.0-or-later
"""LOC on the fake device: event registration, sessions and NMEA.

Each client registers its own event mask ("Register Events", TLV 0x01,
64 bits) and starts or stops its own session ("Start" and "Stop", session
id in TLV 0x01). An NMEA indication goes only to clients that have the
NMEA bit in their mask and a started session, as a modem sends NMEA to the
client that asked for it while the engine runs.

    {"cmd": "fake", "service": 16, "nmea": "$GPGGA,...\\r\\n"}
        -> {"sent": [client ids]}
        send one NMEA indication with this string to those clients
    {"cmd": "fake", "service": 16}
        -> {"masks": {client: mask}, "sessions": {client: {...}},
            "enabled": bool}
    {"cmd": "fake", "service": 16, "enabled": false}
        a modem without LOC: the requests go to the fixtures (by default:
        "not supported")

Message ids and TLVs are the ones of docs/ubus-api.md, service note `loc`.
"""

import struct

SERVICE = 0x10

REGISTER_EVENTS = 0x0021
START = 0x0022
STOP = 0x0023
NMEA_IND = 0x0026

EVENT_NMEA = 0x4

QMI_ERR_MISSING_ARGUMENT = 0x11


def init(dev):
    dev.loc_masks = {}
    dev.loc_sessions = {}
    dev.loc_enabled = True


def live_clients(dev):
    return set(dev.cids.get(SERVICE, []))


def handle(dev, client, message, req, ok, fail):
    if not dev.loc_enabled:
        return False
    if message == REGISTER_EVENTS:
        if 0x01 not in req or len(req[0x01]) != 8:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        dev.loc_masks[client] = struct.unpack("<Q", req[0x01])[0]
        ok()
        return True
    if message == START:
        if 0x01 not in req:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        session = {"id": req[0x01][0]}
        if 0x10 in req:
            session["recurrence"] = struct.unpack("<I", req[0x10])[0]
        if 0x13 in req:
            session["interval_ms"] = struct.unpack("<I", req[0x13])[0]
        dev.loc_sessions[client] = session
        ok()
        return True
    if message == STOP:
        if 0x01 not in req:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        session = dev.loc_sessions.get(client)
        if session and session["id"] == req[0x01][0]:
            del dev.loc_sessions[client]
        ok()
        return True
    return False


def control(dev, req):
    if "enabled" in req:
        dev.loc_enabled = bool(req["enabled"])
    if "nmea" in req:
        sent = []
        tlv = req["nmea"].encode()
        for client in sorted(live_clients(dev)):
            if dev.loc_masks.get(client, 0) & EVENT_NMEA and client in dev.loc_sessions:
                dev.indicate(SERVICE, NMEA_IND, [[0x01, tlv.hex()]], client)
                sent.append(client)
        return {"sent": sent}
    live = live_clients(dev)
    return {"masks": {str(c): m for c, m in dev.loc_masks.items() if c in live},
            "sessions": {str(c): s for c, s in dev.loc_sessions.items() if c in live},
            "enabled": dev.loc_enabled}
