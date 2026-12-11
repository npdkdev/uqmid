# SPDX-License-Identifier: GPL-2.0-or-later
"""UIM on the fake device: the elementary files of the SIM, for "read
transparent".

A file is found by the session it is read on (the QMI session type: 0
primary GSM/UMTS provisioning, 6 card slot 1, 7 card slot 2), its path
from the MF and its file id. Found, the answer carries the card result
and the file (from the offset of the request; length 0 is the rest of the
file). Not found, the request goes on to the fixtures, unless the module
is strict: then it is answered "SIM file not found" with status words
6a82, as a card does. All file contents are made up.

The rest of UIM (card status, PIN, power, channels, APDU) goes to the
built-in SIM and the fixtures.

    {"cmd": "fake", "service": 11,
     "files": [{"session": 0, "path": "3f007fff", "file_id": "6f07",
                "data": "<hex>", "sw": "9000"}],
     "strict": true}
        -> {"files": <count>, "strict": bool}
        "files" replaces the files ("sw" defaults to 9000); without it the
        files stay
"""

import struct

SERVICE = 0x0b

READ_TRANSPARENT = 0x0020

# QMI errors
SIM_FILE_NOT_FOUND = 80


def init(dev):
    dev.uim_files = {}
    dev.uim_strict = False


def key(session, path, file_id):
    return (int(session), path.lower(), int(str(file_id), 16))


def handle(dev, client, message, req, ok, fail):
    if message != READ_TRANSPARENT:
        return False

    session = req.get(0x01, b"")
    f = req.get(0x02, b"")
    if len(session) < 1 or len(f) < 3 or len(f) < 3 + f[2]:
        return False
    file_id = struct.unpack("<H", f[:2])[0]
    raw = f[3:3 + f[2]]
    # each id of the path is little endian on the wire
    path = "".join("%04x" % struct.unpack("<H", raw[i:i + 2])[0]
                   for i in range(0, len(raw) - 1, 2))
    entry = dev.uim_files.get((session[0], path, file_id))
    if entry is None:
        if dev.uim_strict:
            fail(SIM_FILE_NOT_FOUND, [[0x10, "6a82"]])
            return True
        return False

    data = bytes.fromhex(entry["data"])
    offset, length = struct.unpack("<HH", req.get(0x03, b"\0\0\0\0")[:4])
    data = data[offset:offset + length] if length else data[offset:]
    ok([[0x10, entry.get("sw", "9000")],
        [0x11, (struct.pack("<H", len(data)) + data).hex()]])
    return True


def control(dev, req):
    if "files" in req:
        dev.uim_files = {}
        for e in req["files"]:
            dev.uim_files[key(e.get("session", 0), e["path"], e["file_id"])] = e
    if "strict" in req:
        dev.uim_strict = bool(req["strict"])
    return {"files": len(dev.uim_files), "strict": dev.uim_strict}
