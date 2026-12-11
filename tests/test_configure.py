# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 3: the configure options v6apn, auth, profile, v6profile, modes,
plmn and timeout (docs/ubus-api.md, configure).

Each option is checked by the requests uqmid sends to the fake device:
start network and modify profile TLVs, the system selection preference,
and the state the registration timeout leaves. All values are made up.

Tested against the fake device only.
"""

import struct
import unittest

from harness import wait_for
from test_session import SessionBase

UBUS_STATUS_INVALID_ARGUMENT = 2

WDS, NAS = 0x01, 0x03
WDS_START_NETWORK = 0x0020
WDS_MODIFY_PROFILE = 0x0028
WDS_GET_PROFILE_LIST = 0x002a
NAS_GET_SERVING_SYSTEM = 0x0024
NAS_SET_SELECTION = 0x0033
NAS_GET_SELECTION = 0x0034

# start network TLVs
SN_APN, SN_AUTH, SN_USER, SN_PASS, SN_FAMILY, SN_PROFILE = 0x14, 0x16, 0x17, 0x18, 0x19, 0x31
# modify profile TLVs
MP_ID, MP_APN, MP_USER, MP_PASS, MP_AUTH = 0x01, 0x14, 0x1b, 0x1c, 0x1d
# set system selection preference TLVs
SEL_MODES, SEL_NETWORK, SEL_PCS_DIGIT = 0x11, 0x16, 0x1a

FAMILY4, FAMILY6 = "04", "06"


def text(s):
    return s.encode().hex()


def u8(v):
    return "%02x" % v


class ConfigureBase(SessionBase):
    def tlvs(self, entry):
        return {t: v for t, v in entry["tlvs"]}

    def starts(self):
        """start network requests by IP family TLV ("04", "06")"""
        out = {}
        for e in self.dev.requests(WDS, WDS_START_NETWORK):
            tlvs = self.tlvs(e)
            out[tlvs.get(SN_FAMILY)] = tlvs
        return out

    def up(self, cfg, state="LIVE"):
        self.call("configure", cfg)
        self.call("up")
        self.wait_state(state, timeout=25)

    def nas(self, **req):
        return self.dev.cmd(cmd="fake", service=NAS, **req)


class Bearers(ConfigureBase):
    def test_default_uses_the_first_profile_and_the_apn(self):
        self.up({"apn": "internet.example"})
        self.assertEqual(len(self.dev.requests(WDS, WDS_GET_PROFILE_LIST)), 1)
        mp = [self.tlvs(e) for e in self.dev.requests(WDS, WDS_MODIFY_PROFILE)]
        self.assertEqual(len(mp), 1)
        self.assertEqual(mp[0][MP_ID], "0001")
        self.assertEqual(mp[0][MP_APN], text("internet.example"))
        self.assertNotIn(MP_AUTH, mp[0])
        sn = self.starts()[FAMILY4]
        self.assertEqual(sn[SN_PROFILE], u8(1))
        self.assertEqual(sn[SN_APN], text("internet.example"))
        for t in (SN_AUTH, SN_USER, SN_PASS):
            self.assertNotIn(t, sn)

    def test_first_of_several_profiles(self):
        # two 3GPP profiles: 2 and 5; uqmid takes the first
        self.dev.cmd(cmd="respond", service=WDS, message=WDS_GET_PROFILE_LIST, replace=True,
                     tlvs=[[1, "02" + "0002" + "01" + text("a") + "0005" + "01" + text("b")]])
        self.up({"apn": "internet.example"})
        mp = self.tlvs(self.dev.requests(WDS, WDS_MODIFY_PROFILE)[0])
        self.assertEqual(mp[MP_ID], "0002")
        self.assertEqual(self.starts()[FAMILY4][SN_PROFILE], u8(2))

    def test_auth_and_credentials(self):
        self.up({"apn": "internet.example", "auth": "chap", "username": "user1", "password": "secret1"})
        mp = self.tlvs(self.dev.requests(WDS, WDS_MODIFY_PROFILE)[0])
        self.assertEqual(mp[MP_AUTH], u8(2))
        self.assertEqual(mp[MP_USER], text("user1"))
        self.assertEqual(mp[MP_PASS], text("secret1"))
        sn = self.starts()[FAMILY4]
        self.assertEqual(sn[SN_AUTH], u8(2))
        self.assertEqual(sn[SN_USER], text("user1"))
        self.assertEqual(sn[SN_PASS], text("secret1"))

    def test_auth_words(self):
        for word, value in (("none", 0), ("pap", 1), ("CHAP", 2), ("both", 3)):
            self.call("configure", {"apn": "a", "auth": word})
        self.call("up")
        self.wait_state("LIVE", timeout=25)
        self.assertEqual(self.starts()[FAMILY4][SN_AUTH], u8(3))

    def test_configured_profile_is_not_modified(self):
        self.up({"profile": "3"})
        self.assertEqual(self.dev.requests(WDS, WDS_GET_PROFILE_LIST), [])
        self.assertEqual(self.dev.requests(WDS, WDS_MODIFY_PROFILE), [])
        sn = self.starts()[FAMILY4]
        self.assertEqual(sn[SN_PROFILE], u8(3))
        self.assertNotIn(SN_APN, sn)

    def test_profile_and_apn(self):
        self.up({"profile": "4", "apn": "internet.example"})
        self.assertEqual(self.dev.requests(WDS, WDS_MODIFY_PROFILE), [])
        sn = self.starts()[FAMILY4]
        self.assertEqual(sn[SN_PROFILE], u8(4))
        self.assertEqual(sn[SN_APN], text("internet.example"))

    def test_ipv4v6_per_family(self):
        self.up({"pdptype": "ipv4v6", "apn": "v4.example", "v6apn": "v6.example",
                 "profile": "2", "v6profile": "7"})
        self.assertEqual(self.dev.requests(WDS, WDS_MODIFY_PROFILE), [])
        starts = self.starts()
        self.assertEqual(starts[FAMILY4][SN_PROFILE], u8(2))
        self.assertEqual(starts[FAMILY4][SN_APN], text("v4.example"))
        self.assertEqual(starts[FAMILY6][SN_PROFILE], u8(7))
        self.assertEqual(starts[FAMILY6][SN_APN], text("v6.example"))

    def test_ipv4v6_defaults_to_the_ipv4_values(self):
        self.up({"pdptype": "ipv4v6", "apn": "v4.example", "profile": "2"})
        starts = self.starts()
        for fam in (FAMILY4, FAMILY6):
            self.assertEqual(starts[fam][SN_PROFILE], u8(2))
            self.assertEqual(starts[fam][SN_APN], text("v4.example"))

    def test_ipv4v6_only_ipv6_has_a_profile(self):
        # IPv4 uses the modem's first profile, written with apn
        self.up({"pdptype": "ipv4v6", "apn": "v4.example", "v6apn": "v6.example", "v6profile": "7"})
        mp = self.tlvs(self.dev.requests(WDS, WDS_MODIFY_PROFILE)[0])
        self.assertEqual(mp[MP_APN], text("v4.example"))
        starts = self.starts()
        self.assertEqual(starts[FAMILY4][SN_PROFILE], u8(1))
        self.assertEqual(starts[FAMILY6][SN_PROFILE], u8(7))
        self.assertEqual(starts[FAMILY6][SN_APN], text("v6.example"))

    def test_ipv6_only_writes_v6apn(self):
        self.up({"pdptype": "ipv6", "apn": "v4.example", "v6apn": "v6.example"})
        mp = self.tlvs(self.dev.requests(WDS, WDS_MODIFY_PROFILE)[0])
        self.assertEqual(mp[MP_APN], text("v6.example"))
        starts = self.starts()
        self.assertEqual(list(starts), [FAMILY6])
        self.assertEqual(starts[FAMILY6][SN_APN], text("v6.example"))

    def test_empty_string_clears(self):
        self.call("configure", {"pdptype": "ipv4v6", "apn": "v4.example", "v6apn": "v6.example",
                                "profile": "2", "auth": "pap", "username": "u", "password": "p"})
        self.call("configure", {"v6apn": "", "profile": "", "auth": "", "username": "", "password": ""})
        self.call("up")
        self.wait_state("LIVE", timeout=25)
        self.assertEqual(len(self.dev.requests(WDS, WDS_MODIFY_PROFILE)), 1)
        starts = self.starts()
        for fam in (FAMILY4, FAMILY6):
            self.assertEqual(starts[fam][SN_PROFILE], u8(1))
            self.assertEqual(starts[fam][SN_APN], text("v4.example"))
            for t in (SN_AUTH, SN_USER, SN_PASS):
                self.assertNotIn(t, starts[fam])

    def test_new_values_at_the_next_up(self):
        self.up({"apn": "first.example"})
        self.call("configure", {"apn": "second.example"})
        self.call("down")
        self.wait_state("REGISTERED")
        self.dev.cmd(cmd="clear_log")
        self.call("up")
        self.wait_state("LIVE")
        self.assertEqual(self.starts()[FAMILY4][SN_APN], text("second.example"))


class Refused(ConfigureBase):
    BAD = [
        {"auth": "md5"},
        {"profile": "0"},
        {"profile": "256"},
        {"profile": "x1"},
        {"v6profile": "-1"},
        {"modes": "lte,wimax"},
        {"modes": "lte,"},
        {"modes": ",lte"},
        {"plmn": "0010"},
        {"plmn": "0010123"},
        {"plmn": "00a01"},
        {"apn": "a" * 101},
        {"v6apn": "a" * 101},
        {"username": "u" * 256},
        {"password": "p" * 256},
        {"timeout": 86401},
    ]

    def test_bad_values_change_nothing(self):
        self.call("configure", {"apn": "kept.example", "auth": "pap"})
        for bad in self.BAD:
            args = dict(bad, apn=bad.get("apn", "changed.example"))
            self.call("configure", args, rc=UBUS_STATUS_INVALID_ARGUMENT)
        self.call("up")
        self.wait_state("LIVE", timeout=25)
        sn = self.starts()[FAMILY4]
        self.assertEqual(sn[SN_APN], text("kept.example"))
        self.assertEqual(sn[SN_AUTH], u8(1))
        self.assertEqual(self.dev.requests(NAS, NAS_SET_SELECTION), [])

    def test_longest_values(self):
        self.call("configure", {"apn": "a" * 100, "username": "u" * 255, "password": "p" * 255,
                                "profile": "255", "plmn": "999999", "timeout": 86400})


class Selection(ConfigureBase):
    def selection(self):
        return self.nas()["selection"]

    def sets(self):
        return [self.tlvs(e) for e in self.dev.requests(NAS, NAS_SET_SELECTION)]

    def test_modes(self):
        self.up({"apn": "a", "modes": "lte,umts"})
        sets = self.sets()
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0], {SEL_MODES: struct.pack("<H", 0x18).hex()})
        self.assertEqual(self.selection()["mode_preference"], 0x18)

    def test_mode_words(self):
        self.up({"apn": "a", "modes": "gsm,cdma,td-scdma,5gnr"})
        self.assertEqual(self.selection()["mode_preference"], 0x67)

    def test_modes_all(self):
        self.nas(selection={"mode_preference": 0x10})
        self.up({"apn": "a", "modes": "all"})
        self.assertEqual(self.selection()["mode_preference"], 0x7f)

    def test_modes_cleared(self):
        self.call("configure", {"apn": "a", "modes": "lte"})
        self.up({"modes": ""})
        self.assertEqual(self.sets(), [])

    def test_modes_refused_is_not_fatal(self):
        # qmi.sh goes on when --set-network-modes fails
        self.nas(enabled=False)
        self.up({"apn": "a", "modes": "lte"})
        self.assertEqual(len(self.sets()), 1)

    def test_modes_before_the_radio_goes_on(self):
        self.up({"apn": "a", "modes": "lte", "plmn": "00101"})
        log = self.dev.log()
        order = [(e["service"], e["message"]) for e in log
                 if (e["service"], e["message"]) in ((NAS, NAS_SET_SELECTION), (NAS, NAS_GET_SERVING_SYSTEM))]
        self.assertEqual(order[:2], [(NAS, NAS_SET_SELECTION), (NAS, NAS_SET_SELECTION)])

    def test_plmn_manual(self):
        self.up({"apn": "a", "plmn": "00101"})
        self.assertEqual(len(self.dev.requests(NAS, NAS_GET_SELECTION)), 1)
        self.assertEqual(self.sets(), [{SEL_NETWORK: struct.pack("<BHH", 1, 1, 1).hex()}])
        sel = self.selection()
        self.assertEqual((sel["network_selection"], sel["mcc"], sel["mnc"]), (1, 1, 1))

    def test_plmn_three_digit_mnc(self):
        self.up({"apn": "a", "plmn": "001010"})
        self.assertEqual(self.sets(), [{SEL_NETWORK: struct.pack("<BHH", 1, 1, 10).hex(),
                                        SEL_PCS_DIGIT: "01"}])

    def test_plmn_already_set(self):
        self.nas(selection={"network_selection": 1, "mcc": 1, "mnc": 1})
        self.up({"apn": "a", "plmn": "00101"})
        self.assertEqual(len(self.dev.requests(NAS, NAS_GET_SELECTION)), 1)
        self.assertEqual(self.sets(), [])

    def test_plmn_other_network_is_replaced(self):
        self.nas(selection={"network_selection": 1, "mcc": 1, "mnc": 2})
        self.up({"apn": "a", "plmn": "00101"})
        self.assertEqual(len(self.sets()), 1)
        self.assertEqual(self.selection()["mnc"], 1)

    def test_plmn_automatic(self):
        self.nas(selection={"network_selection": 1, "mcc": 1, "mnc": 1})
        self.up({"apn": "a", "plmn": ""})
        self.assertEqual(self.sets(), [{SEL_NETWORK: struct.pack("<BHH", 0, 0, 0).hex()}])
        self.assertEqual(self.selection()["network_selection"], 0)

    def test_plmn_zero_is_automatic(self):
        # qmi.sh's word for automatic
        self.nas(selection={"network_selection": 1, "mcc": 1, "mnc": 1})
        self.up({"apn": "a", "plmn": "0"})
        self.assertEqual(self.selection()["network_selection"], 0)

    def test_plmn_automatic_already(self):
        self.up({"apn": "a", "plmn": "0"})
        self.assertEqual(len(self.dev.requests(NAS, NAS_GET_SELECTION)), 1)
        self.assertEqual(self.sets(), [])

    def test_plmn_not_configured_is_left_alone(self):
        self.up({"apn": "a"})
        self.assertEqual(self.dev.requests(NAS, NAS_GET_SELECTION), [])
        self.assertEqual(self.sets(), [])

    def test_plmn_refused_fails(self):
        self.nas(enabled=False)
        self.up({"apn": "a", "plmn": "00101"}, state="FAILED")
        self.assertEqual(self.call("status")["last_error"], "Unable to set PLMN")
        self.assertEqual(self.sessions(), {})


class Timeout(ConfigureBase):
    SEARCHING = "020101020108"
    REGISTERED = "010101020108"

    def serving(self, state):
        self.dev.cmd(cmd="respond", service=NAS, message=NAS_GET_SERVING_SYSTEM, replace=True,
                     tlvs=[[1, state], [18, "01000100074578616d706c65"], [17, "010b"]])

    def test_timeout_fails_and_up_starts_over(self):
        self.serving(self.SEARCHING)
        self.call("configure", {"apn": "a", "timeout": 2})
        self.call("up")
        self.wait_state("NETSEARCH", timeout=20)
        self.wait_state("FAILED", timeout=8)
        self.assertEqual(self.call("status")["last_error"], "Network registration failed")
        wait_for(lambda: any(d.get("reason") == "Network registration failed"
                             for _, d in self.log.events("uqmid.modem.modem0.state")),
                 what="state event with the reason")

        # the network is back: a new up runs from the start
        self.serving(self.REGISTERED)
        self.call("up")
        self.wait_state("LIVE", timeout=25)
        self.assertEqual(self.call("status")["last_error"], "")

    def test_no_timeout_keeps_searching(self):
        self.serving(self.SEARCHING)
        self.call("configure", {"apn": "a", "timeout": 2})
        self.call("configure", {"timeout": 0})
        self.call("up")
        self.wait_state("NETSEARCH", timeout=20)
        with self.assertRaises(AssertionError):
            wait_for(lambda: self.state() != "NETSEARCH", timeout=4)

    def test_registered_in_time(self):
        self.call("configure", {"apn": "a", "timeout": 30})
        self.call("up")
        self.wait_state("LIVE", timeout=25)


if __name__ == "__main__":
    unittest.main()
