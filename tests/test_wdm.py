# SPDX-License-Identifier: GPL-2.0-or-later
"""uqmid on a device that takes writes the way cdc-wdm does.

The kernel's cdc-wdm sends every write() as one command and refuses the
next one with EAGAIN while a command is on its way. A modem answers one
QMUX frame per command: two frames in one write() got no answer from a Dell
DW5821E (2026-12-26, "Request timed out" five seconds after the session
started, whenever three requests were sent at the same moment).

The fake device is a pty, so tests/wdmshim.c is preloaded into uqmid to give
its writes that behaviour. Tested against the fake device only.
"""

import os
import shutil
import subprocess

from harness import REPO, missing
from test_events import (EventsBase, NAS_CONFIG_SIGNAL_INFO, NAS_REGISTER_INDICATIONS, SVC_NAS,
                         SVC_WMS, WMS_EVENT_REPORT)

SHIM = os.path.join(REPO, "tests", "wdmshim.c")


class Wdm(EventsBase):
    def before_add(self):
        cc = shutil.which(os.environ.get("CC", "cc"))
        if not cc:
            missing("a C compiler (cc)")
        shim = os.path.join(self.env.workdir, "wdmshim.so")
        subprocess.run([cc, "-shared", "-fPIC", "-O1", "-o", shim, SHIM, "-ldl"], check=True)
        self.shim_log = os.path.join(self.env.workdir, "wdmshim.log")
        for name, value in (("LD_PRELOAD", shim), ("WDMSHIM_LOG", self.shim_log),
                            ("WDMSHIM_BUSY_MS", "20")):
            self.addCleanup(self.restore, name, os.environ.get(name))
            os.environ[name] = value

    @staticmethod
    def restore(name, value):
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

    def writes(self):
        with open(self.shim_log) as f:
            return [line.split() for line in f]

    def test_requests_sent_at_the_same_moment_go_one_per_write(self):
        # asked for before the modem can hear it: when the network search
        # starts uqmid sends register indications, config signal info and
        # the client id request for WMS in one go
        self.subscribe({"event": "signal", "rsrp_thresholds": [-100]})
        self.subscribe({"event": "sms_new"})
        self.go_live()

        self.wait_requests(SVC_NAS, NAS_REGISTER_INDICATIONS, 1)
        self.wait_requests(SVC_NAS, NAS_CONFIG_SIGNAL_INFO, 1)
        self.wait_requests(SVC_WMS, WMS_EVENT_REPORT, 1)

        writes = self.writes()
        self.assertIn(["busy"], writes, "the device was never busy: nothing was sent at the same moment")
        self.assertEqual([w for w in writes if w[0] == "write" and w[2] != "1"], [],
                         "a write with more or less than one QMUX frame")
        self.assertNotIn("timed out", self.env.uqmid_output())
