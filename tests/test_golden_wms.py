# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the WMS (SMS) commands of uqmi, through uqmid.

The fake device keeps a message store and an outbox (tests/fake/wms.py).
The tests load made-up messages into both fake devices, run each command
through upstream uqmi and through uqmid, and compare. Nothing is ever sent:
"send message" only reaches the fake device's outbox.

All numbers here are made up (555-01xx and short codes), and so are the
texts.
"""

import subprocess
import unittest

from golden import GoldenTestCase, OBJ

WMS = 0x05
RAW_SEND = 0x20
RAW_READ = 0x22
DELETE = 0x24
LIST_MESSAGES = 0x31

TAG_READ, TAG_NOT_READ, TAG_SENT, TAG_NOT_SENT = 0, 1, 2, 3

QMI_ERR_INVALID_INDEX = 49
QMI_ERR_DEVICE_STORAGE_FULL = 51
QMI_ERR_WMS_CAUSE_CODE = 54

# made-up numbers
SMSC = "+15550100"
SENDER = "+15550123"
LOCAL = "5550142"

# --- building PDUs (3GPP TS 23.040, 23.038) --------------------------------

# GSM 7-bit default alphabet: the characters the tests use
GSM_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
GSM_EXT = {"\f": 0x0a, "^": 0x14, "{": 0x28, "}": 0x29, "\\": 0x2f, "[": 0x3c,
           "~": 0x3d, "]": 0x3e, "|": 0x40, "€": 0x65}


def septets(text):
    out = []
    for ch in text:
        if ch in GSM_EXT:
            out += [0x1b, GSM_EXT[ch]]
        else:
            out.append(GSM_BASIC.index(ch))
    return out


def pack_bits(prefix, sept):
    """UDH octets, fill bits up to a septet boundary, then the septets."""
    bits = []
    for b in prefix:
        bits += [(b >> i) & 1 for i in range(8)]
    while len(bits) % 7:
        bits.append(0)
    for s in sept:
        bits += [(s >> i) & 1 for i in range(7)]
    while len(bits) % 8:
        bits.append(0)
    return bytes(sum(bits[i + j] << j for j in range(8)) for i in range(0, len(bits), 8))


def semi_octets(digits):
    if len(digits) % 2:
        digits += "F"
    return bytes(int(digits[i + 1] + digits[i], 16) for i in range(0, len(digits), 2))


def address(number):
    """TP-OA / TP-DA: digit count, type of address, semi-octets."""
    if number.startswith("+"):
        return bytes([len(number) - 1, 0x91]) + semi_octets(number[1:])
    if number.isdigit():
        return bytes([len(number), 0x81]) + semi_octets(number)
    # alphanumeric: the length counts the semi-octets of the packed text
    data = pack_bits(b"", septets(number))
    return bytes([len(data) * 2, 0xd0]) + data


def smsc_field(number):
    if not number:
        return b"\x00"
    toa = 0x91 if number.startswith("+") else 0x81
    data = bytes([toa]) + semi_octets(number.lstrip("+"))
    return bytes([len(data)]) + data


def udh_concat(ref, part, parts, ref16=False):
    if ref16:
        ie = bytes([0x08, 4, ref >> 8, ref & 0xff, parts, part])
    else:
        ie = bytes([0x00, 3, ref, parts, part])
    return bytes([len(ie)]) + ie


def user_data(dcs, text=None, data=None, udh=b""):
    """(TP-UDL, TP-UD) for the alphabet in the DCS."""
    alphabet = dcs & 0x0c
    if alphabet == 0x00:
        sept = septets(text)
        ud = pack_bits(udh, sept)
        udl = (len(udh) * 8 + 6) // 7 + len(sept)
        return udl, ud
    if data is None:
        data = text.encode("utf-16-be" if alphabet == 0x08 else "latin-1")
    return len(udh) + len(data), udh + data


def deliver(text=None, data=None, dcs=0x00, sender=SENDER, smsc=SMSC,
            udh=b"", stamp="25061512304500", udl=None):
    """An SMS-DELIVER as stored on the SIM, with the SMSC address first."""
    n, ud = user_data(dcs, text, data, udh)
    first = 0x04 | (0x40 if udh else 0)
    return (smsc_field(smsc) + bytes([first]) + address(sender) + bytes([0x00, dcs])
            + semi_octets(stamp) + bytes([n if udl is None else udl]) + ud)


def submit(text, dest=LOCAL, smsc=None, dcs=0x00):
    """An SMS-SUBMIT as stored (sent or not yet sent), relative validity."""
    n, ud = user_data(dcs, text)
    return (smsc_field(smsc) + bytes([0x11, 0x00]) + address(dest)
            + bytes([0x00, dcs, 0xa7, n]) + ud)


def text_7bit(text):
    """What uqmi prints for a 7-bit text: it decodes every octet of the user
    data and ignores the septet count, so when the spare bits of the last
    octet hold a whole septet (count % 8 == 7) the padding shows as "@"."""
    return text + "@" if len(septets(text)) % 8 == 7 else text


def header(dcs=0x00, sender=SENDER, udhi=False):
    """An SMS-DELIVER up to and including the timestamp."""
    return (smsc_field(SMSC) + (b"\x44" if udhi else b"\x04") + address(sender) + bytes([0x00, dcs])
            + semi_octets("25061512304500"))


def msg(index, pdu, tag=TAG_NOT_READ):
    return {"index": index, "tag": tag, "pdu": pdu.hex()}


class Wms(GoldenTestCase):
    fixtures = ["wms.json"]

    def load(self, sim=(), me=()):
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="fake", service=WMS, messages={"sim": list(sim), "me": list(me)})

    def last_request(self, message):
        """TLVs of the last request uqmid sent for a WMS message."""
        return {t: v for t, v in self.dev.requests(WMS, message)[-1]["tlvs"]}

    def fake(self, **req):
        """The same control request on both devices; returns uqmid's side."""
        self.ref_dev.cmd(cmd="fake", service=WMS, **req)
        return self.dev.cmd(cmd="fake", service=WMS, **req)

    def uqmid_get_message(self, pdu):
        """--get-message on uqmid alone, for the PDUs where upstream uqmi's
        output is not defined; checks the request is the same as uqmi's."""
        self.load(sim=[msg(7, pdu)])
        self.clear()
        # uqmi's output is not used (it may not even be UTF-8)
        subprocess.run([self.ref, "-d", self.ref_dev.path, "-s", "--get-message", "7"],
                       capture_output=True, timeout=10)
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--get-message", "7"]})
        self.assertEqual(rc, 0)
        self.check_requests()
        self.load(sim=[msg(7, pdu)])
        rc, method = self.env.ubus(OBJ, "wms_get_message", {"value": "7"})
        return reply, rc, method

    def get_message(self, pdu, storage=None):
        """Load one message at index 7, compare --get-message, reload, compare
        the method; returns the method's reply."""
        self.load(sim=[msg(7, pdu)], me=[msg(7, pdu)])
        args = ["--storage", storage] if storage else []
        self.golden(*args, "--get-message", "7")
        self.load(sim=[msg(7, pdu)], me=[msg(7, pdu)])
        params = {"value": "7"}
        if storage:
            params["storage"] = storage
        _, reply = self.golden_method("wms_get_message", params)
        return reply

    # --- list messages ------------------------------------------------------

    def test_list_messages_empty(self):
        reply = self.golden("--list-messages")
        self.assertEqual(reply["output"], [{"value": []}])
        _, reply = self.golden_method("wms_list_messages")
        self.assertEqual(reply, {"value": []})

    def test_list_messages(self):
        pdu = deliver("Hello")
        self.load(sim=[msg(0, pdu), msg(3, pdu), msg(4, pdu, TAG_READ),
                       msg(5, submit("Out"), TAG_SENT), msg(9, pdu)],
                  me=[msg(1, pdu)])
        reply = self.golden("--list-messages")
        # uqmi asks for unread messages only
        self.assertEqual(reply["output"], [{"value": [0, 3, 9]}])
        _, reply = self.golden_method("wms_list_messages")
        self.assertEqual(reply, {"value": [0, 3, 9]})
        self.assertEqual(self.last_request(LIST_MESSAGES), {1: "00", 0x11: "01"})

    def test_list_messages_storage(self):
        pdu = deliver("Hello")
        self.load(sim=[msg(2, pdu)], me=[msg(1, pdu), msg(6, pdu)])
        for storage, expect in (("sim", [2]), ("me", [1, 6])):
            reply = self.golden("--storage", storage, "--list-messages")
            self.assertEqual(reply["output"], [{"value": expect}])
            _, reply = self.golden_method("wms_list_messages", {"storage": storage})
            self.assertEqual(reply, {"value": expect})

    def test_storage_does_not_leak(self):
        # option values are reset between calls, as in a new uqmi process
        pdu = deliver("Hello")
        self.load(sim=[msg(2, pdu)], me=[msg(1, pdu)])
        self.golden("--storage", "me", "--list-messages")
        reply = self.golden("--list-messages")
        self.assertEqual(reply["output"], [{"value": [2]}])
        self.golden_method("wms_list_messages", {"storage": "me"})
        _, reply = self.golden_method("wms_list_messages")
        self.assertEqual(reply, {"value": [2]})

    def test_invalid_storage(self):
        for value in ("bogus", "SIM", ""):
            reply = self.golden("--storage", value, "--list-messages")
            self.assertFalse(reply["ok"])
            rc, reply = self.golden_method("wms_list_messages", {"storage": value})
            self.assertEqual(reply, {"error": "Invalid value (sim or me)"})
        for cmd in ("--get-message", "--get-raw-message", "--delete-message"):
            self.golden("--storage", "bogus", cmd, "1")

    def test_list_messages_error(self):
        self.fake(fail={str(LIST_MESSAGES): {"error": QMI_ERR_DEVICE_STORAGE_FULL}})
        reply = self.golden("--list-messages")
        self.assertFalse(reply["ok"])
        rc, reply = self.golden_method("wms_list_messages")
        self.assertNotEqual(rc, 0)

    def test_not_supported(self):
        # a modem without WMS: no fixture answers, NOT_SUPPORTED
        self.fake(enabled=False)
        for args in (["--list-messages"], ["--get-message", "1"],
                     ["--get-raw-message", "1"], ["--delete-message", "1"]):
            reply = self.golden(*args)
            self.assertEqual(reply["output"], [{"value": "Not supported"}])
        rc, reply = self.golden_method("wms_list_messages")
        self.assertEqual((rc, reply), (9, {"error": "Not supported"}))

    # --- get message: decoding ----------------------------------------------

    def test_get_message_7bit(self):
        reply = self.get_message(deliver("Hello world 123"))
        self.assertEqual(reply, {
            "smsc": SMSC,
            "sender": SENDER,
            "timestamp": "2025-06-15 12:30:45",
            "text": "Hello world 123@",
        })
        # 16 septets: one spare septet in the last octet
        reply = self.get_message(deliver("Hello world 1234"))
        self.assertEqual(reply["text"], "Hello world 1234")

    def test_get_message_7bit_lengths(self):
        # every length modulo 8, around the septet packing boundaries
        for n in range(1, 18):
            text = "abcdefghijklmnopq"[:n]
            reply = self.get_message(deliver(text))
            self.assertEqual(reply["text"], text_7bit(text), "length %d" % n)

    def test_get_message_7bit_full(self):
        text = ("Test message 0123456789 " * 7)[:160]
        reply = self.get_message(deliver(text))
        self.assertEqual(reply["text"], text_7bit(text))

    def test_get_message_7bit_alphabet(self):
        # the default alphabet outside ASCII, and the escape table
        text = "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ¤¡ÄÖÑÜ§¿äöñüà"
        self.get_message(deliver(text))
        self.get_message(deliver("x{y}z[a]b~c|d\\e^f€g\f"))
        # an escape as the last character
        reply = self.get_message(header() + bytes([2]) + pack_bits(b"", [0x41, 0x1b]))
        self.assertEqual(reply["text"], "A")

    def test_get_message_invalid_escape(self):
        # an escape followed by a character without an extension shows as
        # U+00A0 and the character. Fixed: uqmi wrote a lone 0xa0 byte,
        # which is not UTF-8 (not valid JSON); uqmid writes U+00A0.
        pdu = header() + bytes([3]) + pack_bits(b"", [0x1b, 0x41, 0x42])
        self.load(sim=[msg(7, pdu)])
        ref = subprocess.run([self.ref, "-d", self.ref_dev.path, "-s", "--get-message", "7"],
                             capture_output=True, timeout=10)
        self.assertIn(b'"text":"\xa0AB"', ref.stdout)
        reply, rc, method = self.uqmid_get_message(pdu)
        self.assertEqual(rc, 0)
        self.assertEqual(method["text"], "\u00a0AB")
        self.assertEqual(reply["output"][0]["value"]["text"], "\u00a0AB")
        self.assertEqual(reply["stderr"], ref.stderr.decode())

    def test_get_message_8bit(self):
        data = bytes(range(0, 256, 17))
        reply = self.get_message(deliver(data=data, dcs=0x04))
        self.assertEqual(reply["data"], data.hex())
        self.get_message(deliver(data=b"", dcs=0x04))

    def test_get_message_ucs2(self):
        text = "Grüße, 你好 €"
        reply = self.get_message(deliver(text, dcs=0x08))
        self.assertEqual(reply["ucs-2"], text.encode("utf-16-be").hex())

    def test_get_message_class(self):
        # message class in the DCS (bit 4): flash SMS is class 0
        for dcs in (0x10, 0x11, 0x12, 0x13):
            reply = self.get_message(deliver("Flash", dcs=dcs))
            self.assertEqual(reply["class"], dcs & 3)
            self.assertEqual(reply["text"], "Flash")
        reply = self.get_message(deliver(data=b"\x01\x02", dcs=0x14))
        self.assertEqual(reply["class"], 0)
        reply = self.get_message(deliver("Hi", dcs=0x18))
        self.assertEqual(reply["class"], 0)

    def test_get_message_concat(self):
        for ref16 in (False, True):
            udh = udh_concat(0x2a if not ref16 else 0x1234, 2, 3, ref16)
            reply = self.get_message(deliver("Second part", udh=udh))
            self.assertEqual(reply["concat_ref"], 0x2a if not ref16 else 0x1234)
            self.assertEqual(reply["concat_part"], 2)
            self.assertEqual(reply["concat_parts"], 3)
            reply = self.get_message(deliver(data=b"\xde\xad", dcs=0x04, udh=udh))
            self.assertEqual(reply["data"], "dead")
            reply = self.get_message(deliver("Part", dcs=0x08, udh=udh))
            self.assertEqual(reply["ucs-2"], "Part".encode("utf-16-be").hex())

    def test_get_message_udh_other(self):
        # an information element uqmi does not know, then a concat one
        udh = bytes([10, 0x24, 1, 0x00]) + udh_concat(7, 1, 2)[1:] + bytes([0x25, 0])
        self.get_message(deliver("Other", udh=udh))
        # an element that runs past the header
        self.get_message(deliver("Broken", udh=bytes([3, 0x00, 5, 1, 2])))

    def test_get_message_addresses(self):
        # national number, odd and even digit counts, no SMSC, alphanumeric
        reply = self.get_message(deliver("A", sender=LOCAL))
        self.assertEqual(reply["sender"], LOCAL)
        reply = self.get_message(deliver("A", sender="+155501234"))
        self.assertEqual(reply["sender"], "+155501234")
        reply = self.get_message(deliver("A", smsc=""))
        self.assertNotIn("smsc", reply)
        reply = self.get_message(deliver("A", sender="Info"))
        self.get_message(deliver("A", sender="ExampleCo"))
        reply = self.get_message(deliver("A", smsc="5550100"))
        self.assertEqual(reply["smsc"], "5550100")

    def test_get_message_sent(self):
        # a stored SMS-SUBMIT: receiver, no timestamp
        reply = self.get_message(submit("Outgoing", dest=LOCAL))
        self.assertEqual(reply["receiver"], LOCAL)
        self.assertEqual(reply["text"], "Outgoing")
        self.assertNotIn("timestamp", reply)
        self.get_message(submit("Out", dest="+15550199", smsc=SMSC))
        self.get_message(submit("Out", dcs=0x08))

    def test_get_message_storage(self):
        self.get_message(deliver("In memory"), storage="me")
        self.get_message(deliver("On the SIM"), storage="sim")

    def test_get_message_marks_read(self):
        self.load(sim=[msg(4, deliver("Unread"))])
        self.golden("--get-message", "4")
        reply = self.golden("--list-messages")
        self.assertEqual(reply["output"], [{"value": []}])

    def test_get_message_malformed(self):
        good = deliver("Hello world")
        cases = [
            b"",                       # nothing at all
            b"\x00",                   # only the SMSC length
            good[:5],                  # cut inside the SMSC
            good[:7],                  # cut before the sender
            good[:10],                 # cut inside the sender
            good[:15],                 # cut before the timestamp
            good[:19],                 # cut inside the timestamp
            good[:22],                 # cut after the timestamp
            good[:23],                 # no user data
            good[:len(good) - len(pack_bits(b"", septets("Hello world")))],
        ]
        # protocol id other than 0, an unknown alphabet
        cases.append(good[:15] + b"\x41" + good[16:])
        cases.append(deliver("Hi", dcs=0x0c))
        # user data length larger than the data, 8 bit and UCS-2, and
        # 7 bit where the data ends on a septet
        cases.append(deliver("abcdefgh", udl=200))
        cases.append(deliver(data=b"\x01", dcs=0x04, udl=200))
        cases.append(deliver("Hi", dcs=0x08, udl=200))
        # a header longer than the user data length, 8 bit and UCS-2
        cases.append(deliver(data=b"\x01\x02", dcs=0x04, udh=udh_concat(1, 1, 2), udl=3))
        cases.append(deliver("Hi", dcs=0x08, udh=udh_concat(1, 1, 2), udl=2))
        for pdu in cases:
            with self.subTest(pdu=pdu.hex()):
                self.get_message(pdu)

    def test_get_message_past_the_end(self):
        # Fixed: upstream uqmi reads past the end of the message for these,
        # so its output depends on memory after it; uqmid stops at the end
        # (docs/ubus-api.md, "Service wms").
        # 7-bit user data shorter than its length, not ending on a septet
        for text, expect in (("Hello world", "Hello worl"), ("Hi", "H")):
            pdu = deliver(text)[:-1]
            reply, rc, method = self.uqmid_get_message(pdu)
            self.assertEqual(method["text"], expect)
            self.assertEqual(reply["output"][0]["value"], method)
        reply, rc, method = self.uqmid_get_message(deliver("Hi", udl=200))
        self.assertEqual(method["text"], "Hi")

        # a header longer than the 7-bit user data length: no text (uqmi
        # printed broken JSON)
        reply, rc, method = self.uqmid_get_message(
            deliver("Hello", udh=udh_concat(1, 1, 2), udl=3))
        self.assertEqual(method["text"], "")
        self.assertEqual(method["concat_part"], 1)

        # a header running past the end of the message: an error, after the
        # elements that are complete
        pdu = header(udhi=True) + b"\x05\x20\x08\x00"
        reply, rc, method = self.uqmid_get_message(pdu)
        self.assertEqual(reply["stderr"], "There was an error reading message.\n")
        self.assertNotIn("concat_ref", method)
        pdu = header(udhi=True) + b"\x05\x09" + udh_concat(9, 1, 3)[1:] + bytes([0x08, 4, 1])
        reply, rc, method = self.uqmid_get_message(pdu)
        self.assertEqual(method["concat_ref"], 9)
        self.assertEqual(reply["stderr"], "There was an error reading message.\n")

        # a long alphanumeric sender: uqmi wrote past its buffer
        name = "\u0394" * 144
        pdu = (smsc_field(SMSC) + b"\x04" + address(name) + b"\x00\x00"
               + semi_octets("25061512304500") + b"\x01A" + bytes(300))
        reply, rc, method = self.uqmid_get_message(pdu)
        self.assertEqual(method["sender"], name)
        self.assertEqual(method["text"], "A")

    def test_get_message_invalid_id(self):
        for value in ("abc", "1x", "-", "0x10"):
            reply = self.golden("--get-message", value)
            self.assertFalse(reply["ok"])
            rc, reply = self.golden_method("wms_get_message", {"value": value})
            self.assertEqual(reply, {"error": "Invalid message ID"})
        self.assertEqual(self.dev.requests(WMS, RAW_READ), [])

    def test_get_message_unknown_index(self):
        self.load(sim=[msg(1, deliver("Hello"))])
        reply = self.golden("--get-message", "5")
        self.assertFalse(reply["ok"])
        rc, reply = self.golden_method("wms_get_message", {"value": "5"})
        self.assertNotEqual(rc, 0)

    def test_get_message_ids(self):
        pdu = deliver("Hi")
        self.load(sim=[msg(0, pdu), msg(4294967295, pdu)])
        self.golden("--get-message", "0")
        self.golden("--get-message", "4294967295")
        self.golden("--get-message", "")
        self.golden("--get-message", "4294967296")
        # strtoul: leading space and a sign pass, as in uqmi
        self.golden("--get-message", " 0")
        self.golden_method("wms_get_message", {"value": "-1"})
        self.golden_method("wms_get_message", {"value": "+0"})

    # --- get raw message ------------------------------------------------------

    def test_get_raw_message(self):
        pdu = deliver("Hello")
        self.load(sim=[msg(3, pdu)], me=[msg(3, pdu)])
        reply = self.golden("--get-raw-message", "3")
        self.assertEqual(reply["output"],
                         [{"value": " ".join("%02x" % b for b in pdu)}])
        _, reply = self.golden_method("wms_get_raw_message", {"value": "3"})
        self.assertEqual(reply, {"value": " ".join("%02x" % b for b in pdu)})
        self.golden_method("wms_get_raw_message", {"value": "3", "storage": "me"})

    def test_get_raw_message_sizes(self):
        for pdu in (b"", b"\x00", bytes(range(176))):
            self.load(sim=[msg(1, pdu)])
            self.golden("--get-raw-message", "1")
            self.golden_method("wms_get_raw_message", {"value": "1"})

    def test_get_raw_message_errors(self):
        self.golden("--get-raw-message", "x")
        self.golden_method("wms_get_raw_message", {"value": "x"})
        self.golden("--get-raw-message", "2")
        self.golden_method("wms_get_raw_message", {"value": "2"})

    # --- delete message -------------------------------------------------------

    def test_delete_message(self):
        pdu = deliver("Hello")
        self.load(sim=[msg(1, pdu), msg(2, pdu)], me=[msg(1, pdu)])
        reply = self.golden("--delete-message", "1")
        self.assertEqual(reply["output"], [])
        reply = self.golden("--list-messages")
        self.assertEqual(reply["output"], [{"value": [2]}])
        rc, reply = self.golden_method("wms_delete_message", {"value": "2"})
        self.assertEqual((rc, reply), (0, None))
        self.golden("--storage", "me", "--delete-message", "1")
        self.assertEqual(self.last_request(DELETE), {1: "01", 0x10: "01000000", 0x12: "01"})
        reply = self.golden("--storage", "me", "--list-messages")
        self.assertEqual(reply["output"], [{"value": []}])

    def test_delete_message_errors(self):
        self.golden("--delete-message", "nope")
        rc, reply = self.golden_method("wms_delete_message", {"value": "nope"})
        self.assertEqual(reply, {"error": "Invalid message ID"})
        # unknown index
        reply = self.golden("--delete-message", "8")
        self.assertFalse(reply["ok"])
        self.golden_method("wms_delete_message", {"value": "8"})

    # --- send message -----------------------------------------------------------

    def sent(self):
        ref = self.ref_dev.cmd(cmd="fake", service=WMS)["sent"]
        got = self.dev.cmd(cmd="fake", service=WMS)["sent"]
        self.assertEqual(got, ref)
        return got

    def test_send_message(self):
        reply = self.golden("--send-message-target", LOCAL, "--send-message", "Hello")
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["output"], [])
        rc, reply = self.golden_method("wms_send_message",
                                       {"value": "Hello", "send_message_target": LOCAL})
        self.assertEqual((rc, reply), (0, None))
        sent = self.sent()
        self.assertEqual(len(sent), 2)
        # no SMSC, SMS-SUBMIT, reference 0, the target, 7-bit, no validity
        self.assertEqual(sent[0], {"format": 6, "pdu": (
            b"\x00\x11\x00" + address(LOCAL) + b"\x00\x00\xff\x05"
            + pack_bits(b"", septets("Hello"))).hex()})

    def test_send_message_options(self):
        cases = [
            {"send_message_target": SENDER},
            {"send_message_target": LOCAL, "send_message_smsc": SMSC},
            {"send_message_target": LOCAL, "send_message_smsc": "5550100"},
            {"send_message_target": LOCAL, "send_message_flash": True},
            {"send_message_target": SENDER, "send_message_smsc": SMSC,
             "send_message_flash": True},
            {"send_message_target": LOCAL, "send_message_smsc": ""},
            {"send_message_target": LOCAL, "send_message_flash": False},
            # alphanumeric numbers are packed as 7-bit text
            {"send_message_target": "Info"},
            {"send_message_target": LOCAL, "send_message_smsc": "abc"},
        ]
        for params in cases:
            with self.subTest(params=params):
                args = []
                for name, value in params.items():
                    opt = "--" + name.replace("_", "-")
                    if isinstance(value, bool):
                        args += [opt] if value else []
                    else:
                        args += [opt, value]
                self.golden(*args, "--send-message", "Hi there")
                self.golden_method("wms_send_message", dict(params, value="Hi there"))
        self.sent()

    def test_send_message_text(self):
        # lengths around the 7-bit packing, the limit, characters above 0x7f
        for text in ("", "a", "abcdefg", "abcdefgh", "abcdefghi", "x" * 159,
                     "y" * 160, "@{}[]~", "Grüße"):
            with self.subTest(text=text):
                self.golden("--send-message-target", LOCAL, "--send-message", text)
                self.golden_method("wms_send_message",
                                   {"value": text, "send_message_target": LOCAL})
        self.sent()

    def test_send_message_options_do_not_leak(self):
        self.golden("--send-message-flash", "--send-message-smsc", SMSC,
                    "--send-message-target", LOCAL, "--send-message", "One")
        self.golden("--send-message-target", LOCAL, "--send-message", "Two")
        self.golden_method("wms_send_message", {"value": "Three", "send_message_target": LOCAL,
                                                "send_message_flash": True})
        self.golden_method("wms_send_message", {"value": "Four", "send_message_target": LOCAL})
        # the target is not kept either
        reply = self.golden("--send-message", "Five")
        self.assertFalse(reply["ok"])
        sent = self.sent()
        self.assertEqual(len(sent), 4)

    def test_send_message_invalid(self):
        cases = [
            ([], {}),                                             # no target
            (["--send-message-target", ""], {"send_message_target": ""}),
            (["--send-message-target", "1" * 17], {"send_message_target": "1" * 17}),
            (["--send-message-target", LOCAL, "--send-message-smsc", "2" * 17],
             {"send_message_target": LOCAL, "send_message_smsc": "2" * 17}),
        ]
        for args, params in cases:
            with self.subTest(args=args):
                reply = self.golden(*args, "--send-message", "Hi")
                self.assertFalse(reply["ok"])
                rc, reply = self.golden_method("wms_send_message", dict(params, value="Hi"))
                self.assertNotEqual(rc, 0)
        self.golden("--send-message-target", LOCAL, "--send-message", "z" * 161)
        rc, reply = self.golden_method("wms_send_message",
                                       {"value": "z" * 161, "send_message_target": LOCAL})
        self.assertEqual(reply, {"error": "Argument too long"})
        # longest accepted numbers
        self.golden("--send-message-target", "1" * 16, "--send-message-smsc", "2" * 16,
                    "--send-message", "Hi")
        self.assertEqual(len(self.sent()), 1)

    def test_send_message_error(self):
        # the network refused it: WMS cause code with RP/TP cause
        self.fake(fail={str(RAW_SEND): {"error": QMI_ERR_WMS_CAUSE_CODE,
                                        "tlvs": [[0x12, "2a00c0"]]}})
        reply = self.golden("--send-message-target", LOCAL, "--send-message", "Hi")
        self.assertFalse(reply["ok"])
        rc, reply = self.golden_method("wms_send_message",
                                       {"value": "Hi", "send_message_target": LOCAL})
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.sent(), [])

    def test_send_message_error_fixture(self):
        # the same through the fixtures, with the module off
        self.fake(enabled=False)
        reply = self.golden("--send-message-target", LOCAL, "--send-message", "Hi")
        self.assertFalse(reply["ok"])
        self.golden_method("wms_send_message", {"value": "Hi", "send_message_target": LOCAL})

    def test_send_message_option_alone(self):
        # option commands without --send-message do nothing
        for args in (["--send-message-target", LOCAL], ["--send-message-flash"],
                     ["--send-message-smsc", SMSC], ["--storage", "me"]):
            reply = self.golden(*args)
            self.assertEqual(reply["output"], [])
        self.assertEqual(self.sent(), [])


if __name__ == "__main__":
    unittest.main()
