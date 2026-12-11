# SPDX-License-Identifier: GPL-2.0-or-later
"""WMS on the fake device: a message store and an outbox, kept between requests.

The store has two memories, "sim" (UIM, storage type 0) and "me" (NV,
storage type 1). Each message has an index, a tag (0 read, 1 not read,
2 sent, 3 not sent), a format (6: GSM/WCDMA point to point) and its raw
PDU. The modem starts with an empty store.

  * List Messages (0x31) answers the indexes of one memory, only those with
    the requested tag when the request carries one;
  * Raw Read (0x22) answers tag, format and PDU, and marks an unread
    message as read, as modems do; an unknown index gets INVALID_INDEX;
  * Delete (0x24) removes one index, or every message with the requested
    tag, or the whole memory; an unknown index gets INVALID_INDEX;
  * Raw Send (0x20) never sends anything: it keeps the PDU in an outbox
    and answers a message id (1, 2, ...).

Control (via {"cmd": "fake", "service": 5, ...}):

    "messages": {"sim": [{"index": 3, "tag": 1, "pdu": "<hex>",
                          "format": 6}], "me": [...]}
        replace the memories given
    "fail": {"<message>": {"error": n, "tlvs": [[t, hex]], "count": 1}}
        answer the next <count> requests of that message (default: all)
        with this error; {"<message>": null} stops it
    "enabled": false
        the requests go to the fixtures (tests/fixtures/golden/wms.json)
    -> {"messages": {...}, "sent": [{"format": 6, "pdu": "<hex>"}],
        "enabled": bool}
"""

import struct

SERVICE = 0x05

RAW_SEND = 0x0020
RAW_READ = 0x0022
DELETE = 0x0024
LIST_MESSAGES = 0x0031

STORAGES = {"sim": 0, "me": 1}
TAG_MT_NOT_READ = 1
TAG_MT_READ = 0
FORMAT_GSM_WCDMA_PP = 6

QMI_ERR_MISSING_ARGUMENT = 17
QMI_ERR_INVALID_INDEX = 49


def init(dev):
    dev.wms = {
        "store": {0: {}, 1: {}},
        "sent": [],
        "fail": {},
        "enabled": True,
    }


def handle(dev, client, message, req, ok, fail):
    wms = dev.wms
    if not wms["enabled"]:
        return False

    failure = wms["fail"].get(message)
    if failure:
        if failure.get("count") is not None:
            failure["count"] -= 1
            if failure["count"] <= 0:
                del wms["fail"][message]
        fail(failure["error"], failure.get("tlvs", []))
        return True

    if message == LIST_MESSAGES:
        if 0x01 not in req:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        store = wms["store"].get(req[0x01][0], {})
        tag = req[0x11][0] if 0x11 in req else None
        found = [(idx, m["tag"]) for idx, m in sorted(store.items())
                 if tag is None or m["tag"] == tag]
        data = struct.pack("<I", len(found))
        for idx, t in found:
            data += struct.pack("<IB", idx, t)
        ok([[0x01, data.hex()]])
        return True

    if message == RAW_READ:
        if 0x01 not in req:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        storage, idx = struct.unpack("<BI", req[0x01])
        msg = wms["store"].get(storage, {}).get(idx)
        if msg is None:
            fail(QMI_ERR_INVALID_INDEX)
            return True
        pdu = bytes.fromhex(msg["pdu"])
        data = struct.pack("<BBH", msg["tag"], msg["format"], len(pdu)) + pdu
        ok([[0x01, data.hex()]])
        if msg["tag"] == TAG_MT_NOT_READ:
            msg["tag"] = TAG_MT_READ
        return True

    if message == DELETE:
        if 0x01 not in req:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        store = wms["store"].setdefault(req[0x01][0], {})
        if 0x10 in req:
            idx = struct.unpack("<I", req[0x10])[0]
            if idx not in store:
                fail(QMI_ERR_INVALID_INDEX)
                return True
            del store[idx]
        elif 0x11 in req:
            tag = req[0x11][0]
            for idx in [i for i, m in store.items() if m["tag"] == tag]:
                del store[idx]
        else:
            store.clear()
        ok()
        return True

    if message == RAW_SEND:
        if 0x01 not in req:
            fail(QMI_ERR_MISSING_ARGUMENT)
            return True
        fmt, length = struct.unpack("<BH", req[0x01][:3])
        wms["sent"].append({"format": fmt, "pdu": req[0x01][3:3 + length].hex()})
        ok([[0x01, struct.pack("<H", len(wms["sent"])).hex()]])
        return True

    return False


def state(dev):
    names = {v: k for k, v in STORAGES.items()}
    return {
        "messages": {names[s]: [dict(m, index=i) for i, m in sorted(store.items())]
                     for s, store in dev.wms["store"].items()},
        "sent": list(dev.wms["sent"]),
        "enabled": dev.wms["enabled"],
    }


def control(dev, req):
    wms = dev.wms
    for name, messages in req.get("messages", {}).items():
        if name not in STORAGES:
            return {"error": "unknown storage %r" % name}
        store = {}
        for m in messages:
            store[int(m["index"])] = {
                "tag": int(m.get("tag", TAG_MT_NOT_READ)),
                "format": int(m.get("format", FORMAT_GSM_WCDMA_PP)),
                "pdu": m["pdu"],
            }
        wms["store"][STORAGES[name]] = store
    for message, failure in req.get("fail", {}).items():
        message = int(message, 0) if isinstance(message, str) else int(message)
        if failure is None:
            wms["fail"].pop(message, None)
        else:
            wms["fail"][message] = dict(failure)
    if "enabled" in req:
        wms["enabled"] = bool(req["enabled"])
    return state(dev)
