# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 4: the TMD (thermal mitigation device) methods.

Upstream uqmi has no TMD commands, so there is no reference to compare
with: each method is checked against the JSON the fake device's devices
should give (tests/fake/tmd.py), strictly (member order, repeated names),
and against the request TLVs it sent. The `uqmi` method must print the
same as the per-command method.
"""

import unittest

from golden import GoldenTestCase, OBJ, members, plain

TMD = 0x18
GET_DEVICE_LIST = 0x0020
GET_LEVEL = 0x0022

DEVICES = ("{}", [
    ("devices", ("[]", ["pa", "modem", "modem_skin",
                        "cpuv_restriction_cold"])),
    ("max_level", ("{}", [("pa", 3), ("modem", 3), ("modem_skin", 15),
                          ("cpuv_restriction_cold", 1)])),
])


def id_tlv(ident):
    data = ident.encode()
    return [[1, (bytes([len(data)]) + data).hex()]]


class Tmd(GoldenTestCase):
    def call(self, method, params=None):
        """(ubus status, reply as a strict Loose value)"""
        self.clear()
        return self.ubus_raw(method, params)

    def uqmi(self, *args):
        """The `uqmi` method: (ok, [(name, value)], stderr)"""
        rc, raw = self.ubus_raw("uqmi", {"args": list(args)})
        self.assertEqual(rc, 0)
        reply = members(raw)
        out = []
        for entry in reply["output"][1]:
            e = members(entry)
            out.append((e.get("name"), e["value"]))
        return reply["ok"], out, reply.get("stderr", "")

    def sent(self, message):
        return [e["tlvs"] for e in self.dev.requests(TMD, message)]

    def fake(self, **req):
        return self.dev.cmd(cmd="fake", service=TMD, **req)

    def test_get_devices(self):
        rc, reply = self.call("tmd_get_devices")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, DEVICES)
        self.assertEqual(self.sent(GET_DEVICE_LIST), [[]])

    def test_get_devices_uqmi(self):
        self.clear()
        ok, out, err = self.uqmi("--tmd-get-devices")
        self.assertTrue(ok)
        self.assertEqual(out, [(None, DEVICES)])
        self.assertEqual(err, "")
        self.assertEqual(self.sent(GET_DEVICE_LIST), [[]])

    def test_no_devices(self):
        self.fake(devices=[])
        rc, reply = self.call("tmd_get_devices")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, ("{}", [("devices", ("[]", [])), ("max_level", ("{}", []))]))

    def test_list_cut_short(self):
        # two entries announced, the second stops inside its id
        self.fake(raw_list="02" + "02" + b"pa".hex() + "03" + "05" + b"mo".hex())
        rc, reply = self.call("tmd_get_devices")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, ("{}", [("devices", ("[]", ["pa"])),
                                        ("max_level", ("{}", [("pa", 3)]))]))

    def test_list_names_a_device_twice(self):
        self.fake(devices=[{"id": "pa", "max_level": 3, "level": 0, "requested": 0},
                           {"id": "pa", "max_level": 5, "level": 0, "requested": 0}])
        rc, reply = self.call("tmd_get_devices")
        self.assertEqual(rc, 0)
        self.assertEqual(reply, ("{}", [("devices", ("[]", ["pa", "pa"])),
                                        ("max_level", ("{}", [("pa", 3), ("pa", 5)]))]))

    def test_get_level(self):
        expect = {"pa": (0, 0), "modem": (1, 2), "modem_skin": (4, 4),
                  "cpuv_restriction_cold": (1, 1)}
        for ident, (level, requested) in expect.items():
            rc, reply = self.call("tmd_get_level", {"value": ident})
            self.assertEqual(rc, 0, ident)
            self.assertEqual(reply, ("{}", [("level", level), ("mitigation", requested)]), ident)
            self.assertEqual(self.sent(GET_LEVEL), [id_tlv(ident)], ident)

    def test_get_level_uqmi(self):
        self.clear()
        ok, out, err = self.uqmi("--tmd-get-level", "modem")
        self.assertTrue(ok)
        self.assertEqual(out, [(None, ("{}", [("level", 1), ("mitigation", 2)]))])
        self.assertEqual(self.sent(GET_LEVEL), [id_tlv("modem")])

    def test_both_commands_in_one_run(self):
        self.clear()
        ok, out, _ = self.uqmi("--tmd-get-devices", "--tmd-get-level", "pa")
        self.assertTrue(ok)
        self.assertEqual(out, [(None, DEVICES), (None, ("{}", [("level", 0), ("mitigation", 0)]))])

    def test_level_fields_left_out(self):
        self.fake(devices=[
            {"id": "a", "max_level": 3, "level": 2, "requested": 3, "omit": ["requested"]},
            {"id": "b", "max_level": 3, "level": 2, "requested": 3, "omit": ["level"]},
            {"id": "c", "max_level": 3, "level": 2, "requested": 3, "omit": ["level", "requested"]},
        ])
        rc, reply = self.call("tmd_get_level", {"value": "a"})
        self.assertEqual((rc, reply), (0, ("{}", [("level", 2)])))
        rc, reply = self.call("tmd_get_level", {"value": "b"})
        self.assertEqual((rc, reply), (0, ("{}", [("mitigation", 3)])))
        rc, reply = self.call("tmd_get_level", {"value": "c"})
        self.assertEqual(rc, 0)
        self.assertIn(reply, (None, ("{}", [])))

    def test_device_id_length(self):
        for bad in ("", "x" * 33):
            rc, reply = self.env.ubus(OBJ, "tmd_get_level", {"value": bad})
            self.assertEqual(rc, 2, repr(bad))  # INVALID_ARGUMENT
            self.assertEqual(reply, {"error": "Invalid device id (1 to 32 characters)"})
        ok, out, _ = self.uqmi("--tmd-get-level", "x" * 33)
        self.assertFalse(ok)
        self.assertEqual(out, [(None, "Invalid device id (1 to 32 characters)")])
        self.assertEqual(self.sent(GET_LEVEL), [])

        # 32 bytes is the most the service takes: sent whole
        longest = "d" * 32
        self.fake(devices=[{"id": longest, "max_level": 1, "level": 1, "requested": 0}])
        rc, reply = self.call("tmd_get_level", {"value": longest})
        self.assertEqual((rc, plain(reply)), (0, {"level": 1, "mitigation": 0}))
        self.assertEqual(self.sent(GET_LEVEL), [id_tlv(longest)])

    def test_missing_value(self):
        rc, reply = self.env.ubus(OBJ, "tmd_get_level", {})
        self.assertEqual((rc, reply), (2, {"error": "Missing argument 'value'"}))
        rc, _ = self.env.ubus(OBJ, "tmd_get_devices", {"value": "pa"})
        self.assertEqual(rc, 2)  # tmd_get_devices takes no value
        self.assertEqual(self.dev.requests(TMD, GET_LEVEL) + self.dev.requests(TMD, GET_DEVICE_LIST), [])

    def test_unknown_device(self):
        rc, reply = self.call("tmd_get_level", {"value": "no_such_device"})
        self.assertNotEqual(rc, 0)
        self.assertEqual(plain(reply), {"error": "Invalid argument"})
        self.assertEqual(self.sent(GET_LEVEL), [id_tlv("no_such_device")])

    def test_not_supported(self):
        # a modem that has the service but does not answer these messages
        self.fake(enabled=False)
        for method, params in (("tmd_get_devices", None), ("tmd_get_level", {"value": "pa"})):
            rc, reply = self.call(method, params)
            self.assertEqual((rc, plain(reply)), (9, {"error": "Not supported"}), method)

    def test_no_tmd_service(self):
        # a modem without TMD refuses the client id
        self.dev.cmd(cmd="fail_cid", service=TMD, count=10, error=0x0006)
        rc, reply = self.call("tmd_get_devices")
        self.assertNotEqual(rc, 0)
        self.assertEqual(plain(reply), {"error": "Failed to connect to service"})
        self.assertEqual(self.dev.requests(TMD, GET_DEVICE_LIST), [])
        # uqmid is still there
        rc, _ = self.env.ubus(OBJ, "status")
        self.assertEqual(rc, 0)

    def test_one_client(self):
        # both methods use uqmid's main TMD client, kept between calls
        for _ in range(2):
            self.assertEqual(self.call("tmd_get_devices")[0], 0)
            self.assertEqual(self.call("tmd_get_level", {"value": "pa"})[0], 0)
        cids = self.dev.cmd(cmd="cids")["cids"].get(str(TMD))
        self.assertEqual(len(cids), 1)
        clients = {e["client"] for e in self.dev.log() if e["service"] == TMD}
        self.assertEqual(clients, set(cids))


if __name__ == "__main__":
    unittest.main()
