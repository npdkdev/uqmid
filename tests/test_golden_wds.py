# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: the WDS commands of uqmi, through uqmid.

Every exported WDS command is compared with upstream uqmi on the fake
device: the normal answer, an error answer from the modem, every parameter
option and the invalid values that uqmi checks itself. The data session
commands are refused (docs/ubus-api.md, "Refused uqmi commands").

Answers that a test changes are set on both devices with answer(), after
uqmid has settled, so uqmid's own requests never use them up.
"""

import json
import subprocess
import unittest

from golden import GoldenTestCase, OBJ, requests

WDS = 0x01

RESET = 0x0000
PACKET_SERVICE_STATUS = 0x0022
CREATE_PROFILE = 0x0027
MODIFY_PROFILE = 0x0028
DELETE_PROFILE = 0x0029
GET_PROFILE_LIST = 0x002A
GET_PROFILE_SETTINGS = 0x002B
GET_CURRENT_SETTINGS = 0x002D
GET_DEFAULT_PROFILE = 0x0049
SET_DEFAULT_PROFILE = 0x004A
SET_IP_FAMILY = 0x004D
SET_LTE_ATTACH_PDN_LIST = 0x0093
BIND_MUX = 0x00A2

# QMI errors (common/qmi-errors.h)
ERR_NOT_SUPPORTED = 94
ERR_INVALID_PROFILE = 10
ERR_EXTENDED_INTERNAL = 81

REFUSED_SESSION = ("Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown "
                   "or 'ubus call uqmid.modem.<name> up|down'")


def text(s):
    return s.encode().hex()


class WdsCase(GoldenTestCase):
    fixtures = ["wds.json"]

    def answer(self, message, tlvs=(), error=None):
        """Set the answer to a WDS message on both devices."""
        entry = {"service": WDS, "message": message, "tlvs": [list(t) for t in tlvs],
                 "replace": True}
        if error is not None:
            entry.update(result=1, error=error)
        for dev in (self.dev, self.ref_dev):
            dev.cmd(cmd="respond", **entry)

    def sent(self, message):
        """The TLVs of the WDS requests uqmid sent with this message."""
        return [{t: v for t, v in e["tlvs"]} for e in self.dev.requests(WDS, message)]

    def both(self, method, value=None, params=None):
        """The same command through the uqmi method and its own method."""
        args = []
        for name, v in (params or {}).items():
            opt = "--" + name.replace("_", "-")
            args += [opt] if v is True else [opt, v]
        call = dict(params or {})
        if value is not None:
            call["value"] = value
        return args, call


class GetDataStatus(WdsCase):
    def test_default(self):
        # the fake device's own answer: no session, disconnected
        reply = self.golden("--get-data-status")
        self.assertEqual(reply["output"], [{"value": "disconnected"}])
        self.golden_method("wds_get_packet_service_status")

    def test_every_status(self):
        for status, name in ((0, "unknown"), (1, "disconnected"), (2, "connected"),
                             (3, "suspended"), (4, "authenticating"), (9, "unknown")):
            self.answer(PACKET_SERVICE_STATUS, [[1, "%02x" % status]])
            reply = self.golden("--get-data-status")
            self.assertEqual(reply["output"], [{"value": name}])
            self.golden_method("wds_get_packet_service_status")

    def test_no_status(self):
        self.answer(PACKET_SERVICE_STATUS, [])
        reply = self.golden("--get-data-status")
        self.assertEqual(reply["output"], [{"value": "unknown"}])
        self.golden_method("wds_get_packet_service_status")

    def test_error(self):
        self.answer(PACKET_SERVICE_STATUS, error=ERR_EXTENDED_INTERNAL)
        reply = self.golden("--get-data-status")
        self.assertFalse(reply["ok"])
        rc, reply = self.golden_method("wds_get_packet_service_status")
        self.assertEqual(rc, 9)


class SetIpFamily(WdsCase):
    def test_values(self):
        for value, family in (("ipv4", "04"), ("ipv6", "06"), ("unspecified", "08"),
                              ("IPv6", "06")):
            self.golden("--set-ip-family", value)
            self.assertEqual(self.sent(SET_IP_FAMILY), [{1: family}])
            self.golden_method("wds_set_ip_family", {"value": value})

    def test_invalid(self):
        for value in ("ipv5", "", "4"):
            reply = self.golden("--set-ip-family", value)
            self.assertEqual(reply["output"],
                             [{"value": "Invalid value (valid: ipv4, ipv6, unspecified)"}])
            self.golden_method("wds_set_ip_family", {"value": value})
            self.assertEqual(self.sent(SET_IP_FAMILY), [])

    def test_missing_value(self):
        rc, reply = self.env.ubus(OBJ, "wds_set_ip_family", {})
        self.assertEqual((rc, reply), (2, {"error": "Missing argument 'value'"}))

    def test_error(self):
        self.answer(SET_IP_FAMILY, error=ERR_NOT_SUPPORTED)
        self.golden("--set-ip-family", "ipv4")
        rc, reply = self.golden_method("wds_set_ip_family", {"value": "ipv4"})
        self.assertEqual(reply, {"error": "Not supported"})

    def test_family_does_not_stay(self):
        # uqmi sends --set-ip-family on a client of its own, released at
        # exit; uqmid gives such a run its own client too (docs/ubus-api.md,
        # Conventions, "Client state"), so the family holds for that run only
        reply = self.golden("--set-ip-family", "ipv6", "--get-current-settings")
        self.assertEqual(reply["output"][0]["value"]["ip-family"], "ipv6")
        reply = self.golden("--get-current-settings")
        self.assertEqual(reply["output"][0]["value"]["ip-family"], "ipv4")
        self.golden_method("wds_set_ip_family", {"value": "ipv6"})
        _, reply = self.golden_method("wds_get_current_settings")
        self.assertEqual(reply["ip-family"], "ipv4")


class ResetWds(WdsCase):
    def test_reset(self):
        reply = self.golden("--reset-wds")
        self.assertEqual(reply["output"], [])
        self.golden_method("wds_reset")
        self.assertEqual(len(self.sent(RESET)), 1)

    def test_error(self):
        self.answer(RESET, error=ERR_NOT_SUPPORTED)
        self.golden("--reset-wds")
        rc, reply = self.golden_method("wds_reset")
        self.assertEqual(reply, {"error": "Not supported"})


class ProfileSettings(WdsCase):
    def test_get(self):
        reply = self.golden("--get-profile-settings", "3gpp,1")
        self.assertEqual(reply["output"], [{"value": {
            "apn": "internet.example", "pdp-type": "ipv4v6", "username": "user",
            "password": "secret", "auth": "both", "no-roaming": True, "apn-disabled": False}}])
        self.assertEqual(self.sent(GET_PROFILE_SETTINGS), [{1: "0001"}])
        self.golden_method("wds_get_profile_settings", {"value": "3gpp,1"})

    def test_identifiers(self):
        for value, tlv in (("3gpp2,2", "0102"), ("3GPP,7", "0007"), ("3gpp,0x10", "0010"),
                           ("3gpp,", "0000"), ("3gpp,300", "002c")):
            self.golden("--get-profile-settings", value)
            self.assertEqual(self.sent(GET_PROFILE_SETTINGS), [{1: tlv}], value)
            self.golden_method("wds_get_profile_settings", {"value": value})

    def test_invalid(self):
        for value in ("3gpp", "3gpp,1x", "foo,1", "3gpp,1,2", ""):
            reply = self.golden("--get-profile-settings", value)
            self.assertEqual(reply["stderr"], "Invalid argument\n")
            rc, reply = self.golden_method("wds_get_profile_settings", {"value": value})
            self.assertEqual(reply, {"error": "Invalid argument"})
            self.assertEqual(self.sent(GET_PROFILE_SETTINGS), [])

    def test_empty_type(self):
        # upstream uqmi crashes on a profile identifier without a type
        # (strcasecmp on NULL); uqmid refuses it like any invalid identifier
        for method, value in (("wds_get_profile_settings", ",1"),
                              ("wds_set_default_profile", ",1"),
                              ("wds_modify_profile", ",1"),
                              ("wds_delete_profile", ",1")):
            rc, reply = self.env.ubus(OBJ, method, {"value": value})
            self.assertEqual((rc, reply), (2, {"error": "Invalid argument"}), method)
            rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--" + {
                "wds_get_profile_settings": "get-profile-settings",
                "wds_set_default_profile": "set-default-profile",
                "wds_modify_profile": "modify-profile",
                "wds_delete_profile": "delete-profile"}[method], value]})
            self.assertEqual(rc, 0)
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["output"], [])
            self.assertEqual(reply["stderr"], "Invalid argument\n")
        self.assertEqual([e for e in self.dev.log() if e["service"] == WDS], [])

    def test_unknown_values(self):
        # values outside uqmi's tables are left out
        self.answer(GET_PROFILE_SETTINGS, [[20, text("apn.example")], [17, "07"], [27, ""],
                                           [28, ""], [29, "09"]])
        reply = self.golden("--get-profile-settings", "3gpp,1")
        self.assertEqual(reply["output"], [{"value": {
            "apn": "apn.example", "username": "", "password": "",
            "no-roaming": False, "apn-disabled": False}}])
        self.golden_method("wds_get_profile_settings", {"value": "3gpp,1"})

    def test_every_type(self):
        for pdp, name in (("00", "ipv4"), ("01", "ppp"), ("02", "ipv6")):
            for auth, aname in (("00", "none"), ("01", "pap"), ("02", "chap")):
                self.answer(GET_PROFILE_SETTINGS, [[20, ""], [17, pdp], [27, ""], [28, ""],
                                                   [29, auth], [47, "01"]])
                reply = self.golden("--get-profile-settings", "3gpp,1")
                self.assertEqual(reply["output"][0]["value"]["pdp-type"], name)
                self.assertEqual(reply["output"][0]["value"]["auth"], aname)
                self.assertTrue(reply["output"][0]["value"]["apn-disabled"])
                self.golden_method("wds_get_profile_settings", {"value": "3gpp,1"})

    def test_missing_strings(self):
        # upstream uqmi crashes when the answer has no APN, user name or
        # password (blobmsg_add_string on NULL); uqmid leaves them out, as
        # uqmi does for a missing PDP type or authentication
        self.answer(GET_PROFILE_SETTINGS, [[17, "00"]])
        rc, reply = self.env.ubus(OBJ, "wds_get_profile_settings", {"value": "3gpp,1"})
        self.assertEqual(rc, 0)
        self.assertEqual(reply, {"pdp-type": "ipv4", "no-roaming": False,
                                 "apn-disabled": False})
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": ["--get-profile-settings", "3gpp,2"]})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["output"], [{"value": {"pdp-type": "ipv4", "no-roaming": False,
                                                      "apn-disabled": False}}])
        self.assertEqual(self.state(), "poweroff", "uqmid still runs")

    def test_error(self):
        self.answer(GET_PROFILE_SETTINGS, error=ERR_EXTENDED_INTERNAL)
        self.golden("--get-profile-settings", "3gpp,1")
        rc, reply = self.golden_method("wds_get_profile_settings", {"value": "3gpp,1"})
        self.assertEqual(rc, 9)


class DefaultProfile(WdsCase):
    def test_get(self):
        # type, then family (tethered)
        for value, tlv in (("3gpp", "0001"), ("3gpp2", "0101"), ("3GPP2", "0101")):
            reply = self.golden("--get-default-profile", value)
            self.assertEqual(reply["output"], [{"value": {"default-profile": 2}}])
            self.assertEqual(self.sent(GET_DEFAULT_PROFILE), [{1: tlv}])
            self.golden_method("wds_get_default_profile", {"value": value})

    def test_get_no_index(self):
        self.answer(GET_DEFAULT_PROFILE, [])
        reply = self.golden("--get-default-profile", "3gpp")
        self.assertEqual(reply["output"], [{"value": {"default-profile": 0}}])
        self.golden_method("wds_get_default_profile", {"value": "3gpp"})

    def test_get_invalid(self):
        for value in ("gsm", "3gpp,1", ""):
            reply = self.golden("--get-default-profile", value)
            self.assertEqual(reply["output"], [{"value": "Invalid value (valid: 3gpp or 3gpp2)"}])
            self.golden_method("wds_get_default_profile", {"value": value})

    def test_get_error(self):
        self.answer(GET_DEFAULT_PROFILE, error=ERR_NOT_SUPPORTED)
        self.golden("--get-default-profile", "3gpp")
        rc, reply = self.golden_method("wds_get_default_profile", {"value": "3gpp"})
        self.assertEqual(reply, {"error": "Not supported"})

    def test_set(self):
        # type, family (tethered), index
        for value, tlv in (("3gpp,2", "000102"), ("3gpp2,1", "010101"), ("3gpp,", "000100")):
            reply = self.golden("--set-default-profile", value)
            self.assertEqual(reply["output"], [])
            self.assertEqual(self.sent(SET_DEFAULT_PROFILE), [{1: tlv}])
            self.golden_method("wds_set_default_profile", {"value": value})

    def test_set_invalid(self):
        for value in ("3gpp", "lte,1", "3gpp,two"):
            reply = self.golden("--set-default-profile", value)
            self.assertEqual(reply["stderr"], "Invalid argument\n")
            self.golden_method("wds_set_default_profile", {"value": value})
            self.assertEqual(self.sent(SET_DEFAULT_PROFILE), [])

    def test_set_error(self):
        self.answer(SET_DEFAULT_PROFILE, error=ERR_INVALID_PROFILE)
        self.golden("--set-default-profile", "3gpp,9")
        rc, reply = self.golden_method("wds_set_default_profile", {"value": "3gpp,9"})
        self.assertEqual(rc, 9)


class ProfileList(WdsCase):
    def test_list(self):
        reply = self.golden("--get-profile-list", "3gpp")
        self.assertEqual(reply["output"], [{"value": {"profiles": [
            {"index": 1, "name": "profile1"}, {"index": 2, "name": "example.n"},
            {"index": 3, "name": ""}]}}])
        self.assertEqual(self.sent(GET_PROFILE_LIST), [{16: "00"}])
        self.golden_method("wds_get_profile_list", {"value": "3gpp"})
        self.golden("--get-profile-list", "3GPP2")
        self.assertEqual(self.sent(GET_PROFILE_LIST), [{16: "01"}])
        self.golden_method("wds_get_profile_list", {"value": "3gpp2"})

    def test_empty(self):
        for tlvs in ([[1, "00"]], []):
            self.answer(GET_PROFILE_LIST, tlvs)
            reply = self.golden("--get-profile-list", "3gpp")
            self.assertEqual(reply["output"], [{"value": {"profiles": []}}])
            self.golden_method("wds_get_profile_list", {"value": "3gpp"})

    def test_invalid(self):
        for value in ("umts", "", "3gpp,1"):
            reply = self.golden("--get-profile-list", value)
            self.assertEqual(reply["output"], [{"value": "Invalid type (valid: 3gpp or 3gpp2)"}])
            self.golden_method("wds_get_profile_list", {"value": value})

    def test_error(self):
        self.answer(GET_PROFILE_LIST, error=ERR_EXTENDED_INTERNAL)
        self.golden("--get-profile-list", "3gpp")
        rc, reply = self.golden_method("wds_get_profile_list", {"value": "3gpp"})
        self.assertEqual(rc, 9)


PROFILE_OPTIONS = [
    ("apn", "internet.example"),
    ("pdp_type", "ipv4v6"),
    ("username", "user"),
    ("password", "secret"),
    ("auth_type", "chap"),
    ("no_roaming", "true"),
]


class CreateProfile(WdsCase):
    def test_plain(self):
        for value, tlv in (("3gpp", "00"), ("3gpp2", "01"), ("3Gpp", "00")):
            reply = self.golden("--create-profile", value)
            self.assertEqual(reply["output"], [{"value": {"created-profile": 3}}])
            self.assertEqual(self.sent(CREATE_PROFILE)[0][1], tlv)
            self.golden_method("wds_create_profile", {"value": value})

    def test_options(self):
        args, params = self.both("wds_create_profile", "3gpp", dict(PROFILE_OPTIONS))
        self.golden(*args, "--create-profile", "3gpp")
        sent = self.sent(CREATE_PROFILE)[0]
        self.assertEqual(sent[0x14], text("internet.example"))
        self.golden_method("wds_create_profile", params)

    def test_each_option(self):
        values = {
            "pdp_type": ("ipv4", "ipv6", "ipv4v6", "ppp", "IPV6"),
            "auth_type": ("none", "pap", "chap", "both", "PAP"),
            "no_roaming": ("true", "false"),
            "apn": ("", "a.example"),
            "username": ("", "u"),
            "password": ("", "p"),
        }
        for name, vals in values.items():
            for v in vals:
                args, params = self.both("wds_create_profile", "3gpp", {name: v})
                self.golden(*args, "--create-profile", "3gpp")
                self.golden_method("wds_create_profile", params)

    def test_invalid_options(self):
        for name, v in (("pdp_type", "ipv5"), ("auth_type", "md5"), ("no_roaming", "yes"),
                        ("no_roaming", "TRUE")):
            args, params = self.both("wds_create_profile", "3gpp", {name: v})
            reply = self.golden(*args, "--create-profile", "3gpp")
            self.assertFalse(reply["ok"])
            self.golden_method("wds_create_profile", params)
            self.assertEqual(self.sent(CREATE_PROFILE), [])

    def test_invalid(self):
        for value in ("cdma", "", "3gpp,1"):
            reply = self.golden("--create-profile", value)
            self.assertEqual(reply["output"], [{"value": "Invalid value (valid: 3gpp or 3gpp2)"}])
            self.golden_method("wds_create_profile", {"value": value})

    def test_no_identifier(self):
        self.answer(CREATE_PROFILE, [])
        reply = self.golden("--create-profile", "3gpp")
        self.assertEqual(reply["output"], [])
        self.golden_method("wds_create_profile", {"value": "3gpp"})

    def test_error(self):
        self.answer(CREATE_PROFILE, error=ERR_EXTENDED_INTERNAL)
        self.golden("--apn", "x.example", "--create-profile", "3gpp")
        rc, reply = self.golden_method("wds_create_profile", {"value": "3gpp", "apn": "x.example"})
        self.assertEqual(rc, 9)


class ModifyProfile(WdsCase):
    def test_plain(self):
        for value in ("3gpp,1", "3gpp2,4", "3GPP,0x02", "3gpp,"):
            reply = self.golden("--modify-profile", value)
            self.assertEqual(reply["output"], [])
            self.golden_method("wds_modify_profile", {"value": value})

    def test_options(self):
        args, params = self.both("wds_modify_profile", "3gpp,2", dict(PROFILE_OPTIONS))
        self.golden(*args, "--modify-profile", "3gpp,2")
        sent = self.sent(MODIFY_PROFILE)[0]
        self.assertEqual(sent[1], "0002")
        self.assertEqual(sent[0x14], text("internet.example"))
        self.golden_method("wds_modify_profile", params)

    def test_each_option(self):
        for name, v in PROFILE_OPTIONS + [("no_roaming", "false"), ("auth_type", "none"),
                                          ("pdp_type", "ipv6")]:
            args, params = self.both("wds_modify_profile", "3gpp,1", {name: v})
            self.golden(*args, "--modify-profile", "3gpp,1")
            self.golden_method("wds_modify_profile", params)

    def test_invalid(self):
        for value in ("3gpp", "3gpp,1a", "x,1"):
            reply = self.golden("--modify-profile", value)
            self.assertEqual(reply["stderr"], "Invalid argument\n")
            self.golden_method("wds_modify_profile", {"value": value})
        args, params = self.both("wds_modify_profile", "3gpp,1", {"auth_type": "bogus"})
        self.golden(*args, "--modify-profile", "3gpp,1")
        self.golden_method("wds_modify_profile", params)
        self.assertEqual(self.sent(MODIFY_PROFILE), [])

    def test_error(self):
        self.answer(MODIFY_PROFILE, error=ERR_INVALID_PROFILE)
        self.golden("--modify-profile", "3gpp,9")
        rc, reply = self.golden_method("wds_modify_profile", {"value": "3gpp,9"})
        self.assertEqual(rc, 9)

    def test_options_do_not_leak(self):
        # option values go back to their start values between calls, as
        # in a new uqmi process
        self.golden("--apn", "a.example", "--no-roaming", "true", "--modify-profile", "3gpp2,5")
        self.golden("--modify-profile", "3gpp,1")
        self.golden_method("wds_modify_profile", {"value": "3gpp,1", "username": "u"})
        self.golden_method("wds_modify_profile", {"value": "3gpp,1"})
        self.assertEqual(self.sent(MODIFY_PROFILE), [{1: "0001", 0x2f: "00"}])
        self.golden_method("wds_create_profile", {"value": "3gpp", "password": "p"})
        self.golden_method("wds_create_profile", {"value": "3gpp"})


class DeleteProfile(WdsCase):
    def test_delete(self):
        for value, tlv in (("3gpp,3", "0003"), ("3gpp2,1", "0101"), ("3gpp,", "0000")):
            reply = self.golden("--delete-profile", value)
            self.assertEqual(reply["output"], [])
            self.assertEqual(self.sent(DELETE_PROFILE), [{1: tlv}])
            self.golden_method("wds_delete_profile", {"value": value})

    def test_invalid(self):
        for value in ("3gpp", "3gpp,-", "foo,1"):
            reply = self.golden("--delete-profile", value)
            self.assertEqual(reply["stderr"], "Invalid argument\n")
            self.golden_method("wds_delete_profile", {"value": value})
            self.assertEqual(self.sent(DELETE_PROFILE), [])

    def test_error(self):
        self.answer(DELETE_PROFILE, error=ERR_INVALID_PROFILE)
        self.golden("--delete-profile", "3gpp,9")
        rc, reply = self.golden_method("wds_delete_profile", {"value": "3gpp,9"})
        self.assertEqual(rc, 9)


class CurrentSettings(WdsCase):
    def test_ipv4(self):
        reply = self.golden("--get-current-settings")
        settings = reply["output"][0]["value"]
        self.assertEqual(settings["ip-family"], "ipv4")
        self.assertEqual(settings["ipv4"]["ip"], "192.0.2.20")
        self.golden_method("wds_get_current_settings")

    def test_full(self):
        domains = "02" + "0b00" + text("example.org") + "0c00" + text("example.test")
        self.answer(GET_CURRENT_SETTINGS, [
            [0x11, "02"], [0x15, "350200c0"], [0x16, "356433c6"], [0x1e, "140200c0"],
            [0x20, "150200c0"], [0x21, "f0ffffff"], [0x29, "dc050000"], [0x2b, "06"],
            [0x25, "20010db800010000000000000000002040"],
            [0x26, "20010db800010000000000000000000140"],
            [0x27, "20010db8000000000000000000000053"],
            [0x28, "20010db8000000000000000000000054"], [0x2a, domains]])
        # uqmi prints the domain names as a table of unnamed strings, which
        # is not JSON: compare the text (docs/ubus-api.md, Service wds)
        self.clear()
        rc, out, err = self.run_ref("--get-current-settings")
        self.assertEqual((rc, err), (0, ""))
        line = out.strip()
        self.assertIn('"domain-names":{"example.org","example.test"}', line)
        self.assertIn('"dns2":"2001:db8::54"', line)
        self.assertEqual(self.raw("uqmi", {"args": ["--get-current-settings"]}),
                         '{"output":[{"value":%s}],"ok":true}' % line)
        self.assertEqual(self.raw("wds_get_current_settings"), line)
        sent = requests(self.dev)
        self.assertEqual(sent, requests(self.ref_dev) * 2)

    def raw(self, method, args=None):
        cmd = [self.env.ubus_bin, "-s", self.env.sock, "-S", "call", OBJ, method]
        if args is not None:
            cmd.append(json.dumps(args))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0)
        return r.stdout.strip()

    def test_empty(self):
        self.answer(GET_CURRENT_SETTINGS, [])
        reply = self.golden("--get-current-settings")
        self.assertEqual(reply["output"], [{"value": {"ipv4": {}, "ipv6": {},
                                                      "domain-names": {}}}])
        self.golden_method("wds_get_current_settings")

    def test_unknown_values(self):
        self.answer(GET_CURRENT_SETTINGS, [[0x11, "09"], [0x2b, "05"]])
        self.golden("--get-current-settings")
        self.golden_method("wds_get_current_settings")

    def test_error(self):
        self.answer(GET_CURRENT_SETTINGS, error=ERR_EXTENDED_INTERNAL)
        self.golden("--get-current-settings")
        rc, reply = self.golden_method("wds_get_current_settings")
        self.assertEqual(rc, 9)


class BindMux(WdsCase):
    def test_bind(self):
        for value in ("1", "0x80", "255", "x"):
            reply = self.golden("--bind-mux", value)
            self.assertEqual(reply["output"], [])
            self.golden_method("wds_bind_mux", {"value": value})

    def test_endpoint(self):
        for ep in ("hsusb", "pcie"):
            self.golden("--endpoint-type", ep, "--endpoint-iface", "4", "--bind-mux", "1")
            self.golden_method("wds_bind_mux", {"value": "1", "endpoint_type": ep,
                                                "endpoint_iface": "4"})
        self.golden_method("wds_bind_mux", {"value": "2", "endpoint_iface": "x"})

    def test_endpoint_invalid(self):
        for ep in ("usb", "PCIE", ""):
            reply = self.golden("--endpoint-type", ep, "--bind-mux", "1")
            self.assertEqual(reply["output"], [{"value": "Invalid value (valid: hsusb, pcie)"}])
            self.golden_method("wds_bind_mux", {"value": "1", "endpoint_type": ep})
            self.assertEqual(self.sent(BIND_MUX), [])

    def test_endpoint_does_not_leak(self):
        self.golden("--endpoint-type", "pcie", "--endpoint-iface", "7", "--bind-mux", "1")
        self.golden("--bind-mux", "1")
        self.golden_method("wds_bind_mux", {"value": "3", "endpoint_type": "pcie"})
        self.golden_method("wds_bind_mux", {"value": "3"})

    def test_error(self):
        self.answer(BIND_MUX, error=ERR_NOT_SUPPORTED)
        self.golden("--bind-mux", "1")
        rc, reply = self.golden_method("wds_bind_mux", {"value": "1"})
        self.assertEqual(reply, {"error": "Not supported"})


class LteAttachPdn(WdsCase):
    # upstream uqmi refuses every list (its parser wants a ',' after each
    # number, the last one too, and then reads one more): kept as it is
    def test_lists(self):
        for value in ("1", "1,2", "1,2,", "", "a", "1,2,3,4,5,6,7,8"):
            reply = self.golden("--lte-attach-pdn", value)
            self.assertEqual(reply["stderr"], "Invalid argument\n")
            rc, reply = self.golden_method("wds_set_lte_attach_pdn", {"value": value})
            self.assertEqual((rc, reply), (2, {"error": "Invalid argument"}))
        self.assertEqual(self.sent(SET_LTE_ATTACH_PDN_LIST), [])

    def test_too_long(self):
        reply = self.golden("--lte-attach-pdn", "1,2,3,4,5,6,7,8,9")
        self.assertEqual(reply["stderr"], "Only 8 attach PDN supported\n")
        rc, reply = self.golden_method("wds_set_lte_attach_pdn", {"value": "1,2,3,4,5,6,7,8,9"})
        self.assertEqual(reply, {"error": "Only 8 attach PDN supported"})


class Options(WdsCase):
    def test_options_alone(self):
        # parameter options without a command: nothing is sent
        self.golden("--apn", "a.example", "--auth-type", "pap", "--username", "u",
                    "--password", "p", "--ip-family", "ipv6", "--profile", "2",
                    "--pdp-type", "ipv4", "--no-roaming", "false", "--autoconnect",
                    "--endpoint-type", "hsusb", "--endpoint-iface", "1")
        self.assertEqual([e for e in self.dev.log() if e["service"] == WDS], [])

    def test_invalid_options_alone(self):
        for args in (["--auth-type", "x"], ["--ip-family", "ipv5"], ["--pdp-type", "x"],
                     ["--no-roaming", "1"], ["--endpoint-type", "x"]):
            reply = self.golden(*args)
            self.assertFalse(reply["ok"])

    def test_batch(self):
        reply = self.golden("--get-profile-list", "3gpp", "--get-default-profile", "3gpp",
                            "--get-profile-settings", "3gpp,2", "--get-data-status")
        self.assertEqual(len(reply["output"]), 4)
        # stops at the first error, as uqmi does
        self.golden("--get-default-profile", "3gpp", "--get-profile-settings", "bad",
                    "--get-data-status")

    def test_argument_errors(self):
        rc, _ = self.env.ubus(OBJ, "wds_get_profile_list", {"value": "3gpp", "pin": "1234"})
        self.assertEqual(rc, 2)
        rc, _ = self.env.ubus(OBJ, "wds_modify_profile", {"value": "3gpp,1", "autoconnect": "1"})
        self.assertEqual(rc, 2)
        rc, reply = self.env.ubus(OBJ, "wds_get_profile_list", {})
        self.assertEqual((rc, reply), (2, {"error": "Missing argument 'value'"}))
        self.assertEqual([e for e in self.dev.log() if e["service"] == WDS], [])


class Refused(WdsCase):
    def refused(self, args):
        rc, reply = self.env.ubus(OBJ, "uqmi", {"args": args})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["output"], [{"value": REFUSED_SESSION}])
        self.assertEqual(self.dev.log(), [], "a refused command sends nothing")

    def test_session_commands(self):
        self.refused(["--start-network"])
        self.refused(["--apn", "a.example", "--auth-type", "both", "--username", "u",
                      "--password", "p", "--ip-family", "ipv4", "--profile", "1",
                      "--autoconnect", "--start-network"])
        self.refused(["--stop-network", "0xffffffff", "--autoconnect"])
        self.refused(["--set-autoconnect", "enabled"])
        self.refused(["--set-autoconnect", "bogus"])
        # a refused command anywhere in the line refuses the whole line
        self.refused(["--get-data-status", "--start-network"])

    def test_no_method(self):
        for method in ("wds_start_network", "wds_stop_network", "wds_set_autoconnect_settings",
                       "wds_set_apn", "wds_set_profile"):
            rc, _ = self.env.ubus(OBJ, method, {})
            self.assertEqual(rc, 3, method)  # METHOD_NOT_FOUND


if __name__ == "__main__":
    unittest.main()
