#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""List the uqmi command table as JSON.

Reads the __uqmi_command(...) lines of uqmi/commands.h and
uqmi/commands-*.h so tests and docs can check the ubus API against the
real command table.

Each entry: {"name": internal name, "option": long option,
             "arg": "no"|"required", "type": service or "option",
             "service": "ctl"|"wds"|..., "method": ubus method name or null}
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ["commands.h", "commands-wds.h", "commands-dms.h", "commands-nas.h",
         "commands-wms.h", "commands-wda.h", "commands-uim.h",
         # phase 4 services; read once their branch adds the file
         "commands-loc.h", "commands-sar.h", "commands-tmd.h"]
RX = re.compile(r"__uqmi_command\((\w+),\s*([\w-]+),\s*(\w+),\s*(\w+)\)")

SERVICES = {"QMI_SERVICE_CTL": "ctl", "QMI_SERVICE_WDS": "wds",
            "QMI_SERVICE_DMS": "dms", "QMI_SERVICE_NAS": "nas",
            "QMI_SERVICE_WMS": "wms", "QMI_SERVICE_WDA": "wda",
            "QMI_SERVICE_UIM": "uim", "QMI_SERVICE_LOC": "loc",
            "QMI_SERVICE_SAR": "sar", "QMI_SERVICE_TMD": "tmd"}

# Commands that touch the data session uqmid owns. They are not exported
# as ubus methods and the uqmi client refuses them (docs/ubus-api.md).
REFUSED = {"sync", "get_client_id", "set_client_id", "wds_start_network",
           "wds_stop_network", "wds_set_autoconnect_settings"}

# ubus method names that differ from the internal command name
RENAMED = {"version": "ctl_version", "nas_do_set_system_selection":
           "nas_set_system_selection"}

# options that belong to a service although their internal name does not
# carry the service prefix
OPTION_SERVICE = {"set_client_id": "ctl"}


def commands(root=ROOT):
    out = []
    for f in FILES:
        path = os.path.join(root, "uqmi", f)
        if not os.path.exists(path):
            continue
        with open(path) as fh:
            text = fh.read()
        for name, opt, arg, typ in RX.findall(text):
            if name == "_name":
                continue
            if typ == "CMD_TYPE_OPTION":
                svc = OPTION_SERVICE.get(name, name.split("_")[0])
                kind = "option"
            else:
                svc = SERVICES[typ]
                kind = svc
            method = None
            if kind != "option" and name not in REFUSED:
                method = RENAMED.get(name, name)
            out.append({"name": name, "option": opt, "arg": arg,
                        "type": kind, "service": svc, "method": method,
                        "refused": name in REFUSED})
    return out


def arg_name(option):
    return option.replace("-", "_")


def markdown(cmds):
    """Method and argument tables for docs/ubus-api.md."""
    lines = ["| ubus method | uqmi option | `value` |", "|---|---|---|"]
    for c in cmds:
        if not c["method"]:
            continue
        value = "required" if c["arg"] == "required" else "-"
        lines.append("| `%s` | `--%s` | %s |" % (c["method"], c["option"], value))
    lines += ["", "| service | argument | uqmi option | type |", "|---|---|---|---|"]
    for c in cmds:
        if c["type"] != "option" or c["refused"]:
            continue
        lines.append("| %s | `%s` | `--%s` | %s |" % (
            c["service"], arg_name(c["option"]), c["option"],
            "string" if c["arg"] == "required" else "bool"))
    lines += ["", "Not exported (refused): " + ", ".join(
        "`--%s`" % c["option"] for c in cmds if c["refused"]) + "."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    args = sys.argv[1:]
    as_md = "--markdown" in args
    args = [a for a in args if a != "--markdown"]
    cmds = commands(args[0] if args else ROOT)
    if as_md:
        sys.stdout.write(markdown(cmds))
    else:
        json.dump(cmds, sys.stdout, indent=1)
        print()
