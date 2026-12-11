# SPDX-License-Identifier: GPL-2.0-or-later
"""Phase 2: every mutable static of the uqmi handlers is reset per run.

uqmid runs the uqmi command handlers (uqmi/commands*.c) again and again in
one process. uqmi keeps option values in statics, which a new uqmi process
starts with fresh; uqmid restores them before every run from a copy of the
"uqmi_cmd_state" section. A static that is written and not tagged
UQMI_CMD_STATE would carry a value from one call into the next.
"""

import os
import shutil
import subprocess
import unittest

from harness import BUILD, missing

OBJECT = os.path.join(BUILD, "uqmid", "CMakeFiles", "uqmid.dir", "__", "uqmi", "commands.c.o")
STATE = "uqmi_cmd_state"
# written, but reset by the engine itself (uqmi_cmd_status_init)
ALLOWED = {"status"}
READ_ONLY = (".rodata", ".data.rel.ro")


class CmdState(unittest.TestCase):
    def test_mutable_statics_are_tagged(self):
        objdump = shutil.which("objdump")
        if not objdump:
            missing("objdump")
        if not os.path.exists(OBJECT):
            missing("uqmi/commands.c object (%s)" % OBJECT)
        out = subprocess.run([objdump, "-t", OBJECT], capture_output=True, text=True,
                             check=True).stdout
        untagged = []
        tagged = 0
        for line in out.splitlines():
            parts = line.split()
            # value flags... "O" section size name
            if "O" not in parts[1:-3]:
                continue
            section, name = parts[-3], parts[-1]
            if section == STATE:
                tagged += 1
            elif section.startswith(READ_ONLY):
                continue
            elif name.split(".")[0] not in ALLOWED and not is_lookup_table(name):
                untagged.append("%s (%s)" % (name, section))
        self.assertGreater(tagged, 0, "no %s section: built without UQMI_CMD_STATE?" % STATE)
        self.assertEqual(untagged, [],
                         "mutable statics without UQMI_CMD_STATE in uqmi/commands*.c")


def is_lookup_table(name):
    # tables that are never written but are not declared const upstream
    return name in ("oper_modes",)


if __name__ == "__main__":
    unittest.main()
