/*
 * uqmid -- implement a daemon based on the uqmi idea
 *
 * Copyright (C) 2014-2015 Felix Fietkau <nbd@openwrt.org>
 * Copyright (C) 2023 Alexander Couzens <lynxis@fe80.eu>
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the
 * Free Software Foundation, Inc., 51 Franklin Street, Fifth Floor,
 * Boston, MA 02110-1301 USA.
 */

#include <libubox/uloop.h>
#include <libubox/utils.h>
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <getopt.h>
#include <signal.h>

#include "logging.h"
#include "qmi-message.h"
#include "uqmid.h"
#include "ubus.h"

bool uqmid_test_mode = false;

static const struct option uqmid_getopt[] = {
	{ "ubus-socket", required_argument, NULL, 's' },
	{ "test-mode", no_argument, NULL, 'T' },
	{ "debug", no_argument, NULL, 'd' },
	{ "help", no_argument, NULL, 'h' },
	{ NULL, 0, NULL, 0 }
};

static int usage(const char *progname)
{
	fprintf(stderr, "Usage: %s [options]\n"
		"Options:\n"
		"  --ubus-socket, -s PATH:  connect to the ubus socket at PATH\n"
		"  --test-mode, -T:         test only: never touch sysfs or network\n"
		"                           interfaces (used with a fake QMI device)\n"
		"  --debug, -d:             log every QMI message and FSM event\n"
		"\n", progname);
	return 1;
}

static void handle_exit_signal(int signal)
{
	uloop_end();
}

int main(int argc, char **argv)
{
	const char *ubus_socket = NULL;
	int ch, ret;

	while ((ch = getopt_long(argc, argv, "s:Tdh", uqmid_getopt, NULL)) != -1) {
		switch(ch) {
		case 's':
			ubus_socket = optarg;
			break;
		case 'T':
			uqmid_test_mode = true;
			break;
		case 'd':
			uqmid_log_level = LOGL_DEBUG;
			break;
		default:
			return usage(argv[0]);
		}
	}

	/* procd reads stdout from a pipe: one line at a time, as stderr */
	setvbuf(stdout, NULL, _IOLBF, 0);

	/* a request or an answer that does not fit uqmi's message buffers
	 * fails instead of aborting the daemon */
	qmi_alloc_abort = false;

	uloop_init();
	signal(SIGINT, handle_exit_signal);
	signal(SIGTERM, handle_exit_signal);

	ret = uqmid_ubus_init(ubus_socket);
	if (ret) {
		fprintf(stderr, "Failed to connect to ubus\n");
		exit(1);
	}

	uloop_run();

	return ret;
}
