# SPDX-License-Identifier: GPL-2.0-or-later
"""DMS on the fake device: the PIN1 and PIN2 of the SIM, kept between requests.

Answers "UIM get PIN status", "UIM verify PIN", "UIM unblock PIN", "UIM
change PIN" and "UIM set PIN protection" as a modem does: a wrong PIN or
PUK costs a try and is answered "incorrect PIN" with the tries left, no
verify tries left blocks the PIN, no unblock tries left blocks it for
good. All PINs and PUKs are made up.

The rest of DMS (ids, capabilities, operating mode, ...) goes to the
fixtures and the built-in answers.

    {"cmd": "fake", "service": 2, "pin1": {...}, "pin2": {...},
     "enabled": false}
        -> {"pin1": {...}, "pin2": {...}, "enabled": bool}
        sets the given fields of a PIN first (pin, puk, status, verify,
        unblock; status as the QMI number); disabled, the PIN requests go
        to the fixtures
"""

import struct

SERVICE = 0x02

SET_PIN_PROTECTION = 0x0027
VERIFY_PIN = 0x0028
UNBLOCK_PIN = 0x0029
CHANGE_PIN = 0x002a
GET_PIN_STATUS = 0x002b

# QMI_DMS_UIM_PIN_STATUS_*
NOT_VERIFIED = 1
VERIFIED = 2
DISABLED = 3
BLOCKED = 4
PERMANENTLY_BLOCKED = 5

# QMI errors
INVALID_PIN_ID = 11
INCORRECT_PIN = 12
MISSING_ARGUMENT = 17
NO_EFFECT = 26
PIN_BLOCKED = 35
PIN_ALWAYS_BLOCKED = 36

VERIFY_TRIES = 3
UNBLOCK_TRIES = 10

FIELDS = ("pin", "puk", "status", "verify", "unblock")


def init(dev):
    dev.dms_enabled = True
    dev.dms_pins = {
        1: {"pin": "1234", "puk": "12345678", "status": NOT_VERIFIED,
            "verify": VERIFY_TRIES, "unblock": UNBLOCK_TRIES},
        2: {"pin": "5678", "puk": "87654321", "status": NOT_VERIFIED,
            "verify": VERIFY_TRIES, "unblock": UNBLOCK_TRIES},
    }


def parse(data, strings):
    """TLV 0x01 of a PIN request: pin id, then strings with a length byte."""
    if not data:
        return None
    out = [data[0]]
    pos = 1
    for _ in range(strings):
        if pos >= len(data):
            return None
        n = data[pos]
        pos += 1
        if pos + n > len(data):
            return None
        out.append(data[pos:pos + n].decode("latin-1"))
        pos += n
    if pos != len(data):
        return None
    return out


def retries(p):
    return [[0x10, struct.pack("<BB", p["verify"], p["unblock"]).hex()]]


def wrong_pin(p, fail):
    p["verify"] = max(p["verify"] - 1, 0)
    if p["verify"] == 0:
        p["status"] = BLOCKED
    fail(INCORRECT_PIN, retries(p))


def blocked(p, fail):
    """Answers a request on a blocked PIN; True if it did."""
    if p["status"] == PERMANENTLY_BLOCKED:
        fail(PIN_ALWAYS_BLOCKED, retries(p))
        return True
    if p["status"] == BLOCKED:
        fail(PIN_BLOCKED, retries(p))
        return True
    return False


def verified(p):
    p["status"] = VERIFIED
    p["verify"] = VERIFY_TRIES


def handle(dev, client, message, req, ok, fail):
    if not dev.dms_enabled:
        return False

    if message == GET_PIN_STATUS:
        ok([[0x10 + n, struct.pack("<BBB", p["status"], p["verify"], p["unblock"]).hex()]
            for n, p in sorted(dev.dms_pins.items())])
        return True

    strings = {VERIFY_PIN: 1, UNBLOCK_PIN: 2, CHANGE_PIN: 2}.get(message)
    if message == SET_PIN_PROTECTION:
        data = req.get(0x01, b"")
        info = parse(data[:1] + data[2:], 1) if len(data) >= 2 else None
        if info:
            info.insert(1, data[1])
    elif strings:
        info = parse(req.get(0x01, b""), strings)
    else:
        return False

    if info is None:
        fail(MISSING_ARGUMENT)
        return True
    p = dev.dms_pins.get(info[0])
    if p is None:
        fail(INVALID_PIN_ID)
        return True

    if message == UNBLOCK_PIN:
        _, puk, new = info
        if p["status"] == PERMANENTLY_BLOCKED:
            fail(PIN_ALWAYS_BLOCKED, retries(p))
        elif puk != p["puk"]:
            p["unblock"] = max(p["unblock"] - 1, 0)
            if p["unblock"] == 0:
                p["status"] = PERMANENTLY_BLOCKED
            fail(INCORRECT_PIN, retries(p))
        else:
            p["pin"] = new
            p["unblock"] = UNBLOCK_TRIES
            verified(p)
            ok()
        return True

    if blocked(p, fail):
        return True

    if message == VERIFY_PIN:
        _, pin = info
        if pin != p["pin"]:
            wrong_pin(p, fail)
        else:
            if p["status"] != DISABLED:
                verified(p)
            ok()
    elif message == CHANGE_PIN:
        _, old, new = info
        if p["status"] == DISABLED:
            fail(NO_EFFECT)
        elif old != p["pin"]:
            wrong_pin(p, fail)
        else:
            p["pin"] = new
            verified(p)
            ok()
    else:
        _, enable, pin = info
        if pin != p["pin"]:
            wrong_pin(p, fail)
        elif bool(enable) == (p["status"] != DISABLED):
            fail(NO_EFFECT, retries(p))
        else:
            if enable:
                verified(p)
            else:
                p["status"] = DISABLED
                p["verify"] = VERIFY_TRIES
            ok()
    return True


def control(dev, req):
    for n in (1, 2):
        for name, value in req.get("pin%d" % n, {}).items():
            if name not in FIELDS:
                return {"error": "unknown field %r" % name}
            dev.dms_pins[n][name] = value
    if "enabled" in req:
        dev.dms_enabled = bool(req["enabled"])
    return {"pin1": dict(dev.dms_pins[1]), "pin2": dict(dev.dms_pins[2]),
            "enabled": dev.dms_enabled}
