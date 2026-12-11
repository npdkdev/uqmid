# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/ubus-api.md must list exactly the uqmi command table."""

import importlib.util
import os
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_commands_module():
    path = os.path.join(REPO, "scripts", "uqmi-commands.py")
    spec = importlib.util.spec_from_file_location("uqmi_commands", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ApiDoc(unittest.TestCase):
    def test_command_table_is_current(self):
        mod = load_commands_module()
        with open(os.path.join(REPO, "docs", "ubus-api.md")) as f:
            doc = f.read()
        begin = "<!-- BEGIN uqmi-commands -->\n"
        end = "<!-- END uqmi-commands -->"
        table = doc[doc.index(begin) + len(begin):doc.index(end)]
        self.assertEqual(table, mod.markdown(mod.commands()),
                         "regenerate with scripts/uqmi-commands.py --markdown")

    def test_every_command_is_exported_or_refused(self):
        mod = load_commands_module()
        for c in mod.commands():
            if c["type"] == "option":
                continue
            self.assertTrue(c["method"] or c["refused"], c["name"])


if __name__ == "__main__":
    unittest.main()
