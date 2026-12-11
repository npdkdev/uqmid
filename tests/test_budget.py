# SPDX-License-Identifier: GPL-2.0-or-later
"""Size and memory budget of uqmid (plan section 3).

- stripped uqmid binary: at most 300 KB;
- idle private memory: at most 300 KB. Measured as the anonymous pages
  (the "Anonymous:" lines of /proc/pid/smaps: heap, stack, bss and the data
  pages written after load) of the uqmid process with one modem added and
  idle, leaving out the C library and the dynamic loader: those differ per
  libc (glibc on the build host, musl on OpenWrt) and are not uqmid's to save.
  Private_Dirty is not used: it also counts page-cache pages of a binary
  that was just linked and not yet written back, which made the number
  depend on when the build ran.

UQMID_IDLE_SECONDS sets how long uqmid stays idle before the second sample
(default 3; the long resource run uses 600). Memory must not grow by more
than 16 KB between the two samples.

The numbers are printed so the test log shows them.
"""

import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

from harness import EnvTestCase, missing, uqmid_binary, wait_for

BUDGET = 300 * 1024
GROWTH = 16 * 1024
LIBC = re.compile(r"/(libc[.-]|ld-|ld64|libc\.so|ld-musl)")


def private_dirty(pid):
    """(total, without libc) anonymous memory in bytes."""
    total = own = 0
    path = ""
    with open("/proc/%d/smaps" % pid) as f:
        for line in f:
            if re.match(r"^[0-9a-f]+-[0-9a-f]+ ", line):
                parts = line.split(None, 5)
                path = parts[5].strip() if len(parts) > 5 else ""
            elif line.startswith("Anonymous:"):
                kb = int(line.split()[1]) * 1024
                total += kb
                if not LIBC.search(path):
                    own += kb
    return total, own


class Budget(EnvTestCase):
    def test_stripped_size(self):
        binary = uqmid_binary()
        if not os.path.exists(binary):
            missing("uqmid (%s)" % binary)
        strip = os.environ.get("STRIP", "strip")
        if not shutil.which(strip):
            missing(strip)
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "uqmid")
            subprocess.run([strip, "-o", out, binary], check=True)
            size = os.path.getsize(out)
        print("\nstripped uqmid: %d bytes (budget %d)" % (size, BUDGET))
        self.assertLessEqual(size, BUDGET)

    def test_idle_private_memory(self):
        dev = self.env.fake_device()
        proc = self.env.start_uqmid()
        rc, _ = self.env.ubus("uqmid", "add_modem",
                              {"name": "modem0", "device": dev.path})
        self.assertEqual(rc, 0)
        wait_for(lambda: self.env.ubus("uqmid.modem.modem0", "dump")[1]
                 .get("state_name") == "POWEROFF", timeout=10,
                 what="modem waiting for configure")
        time.sleep(1)
        total1, own1 = private_dirty(proc.pid)
        time.sleep(float(os.environ.get("UQMID_IDLE_SECONDS", "3")))
        total2, own2 = private_dirty(proc.pid)
        print("\nuqmid anonymous memory: %d KB without libc (%d KB total), "
              "after idle %d KB (%d KB total), budget %d KB"
              % (own1 // 1024, total1 // 1024, own2 // 1024,
                 total2 // 1024, BUDGET // 1024))
        self.assertLessEqual(own2, BUDGET)
        self.assertLessEqual(own2 - own1, GROWTH)


if __name__ == "__main__":
    unittest.main()
