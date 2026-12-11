#!/bin/sh /etc/rc.common
# SPDX-License-Identifier: GPL-2.0-or-later
#
# uqmid runs before netifd (START=20), so that proto uqmid and proto qmi
# interfaces find it at boot, and stops after netifd (STOP=90), so that
# their teardown still reaches it.

START=19
STOP=91
USE_PROCD=1

start_service() {
	procd_open_instance
	procd_set_param command /usr/sbin/uqmid
	procd_set_param respawn
	procd_set_param stdout 1
	procd_set_param stderr 1
	procd_close_instance
}
