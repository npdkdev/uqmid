/*
 * uqmi -- tiny QMI support implementation
 *
 * Copyright (C) 2014-2015 Felix Fietkau <nbd@openwrt.org>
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

/*
 * The uqmi command line, as a client of uqmid: the options are parsed here
 * as uqmi did, -d, -s, -t and -m are handled here and the rest goes to the
 * uqmi method of uqmid (client.c, docs/ubus-api.md "The uqmi client").
 * This program never opens the device.
 */

#include <libubox/blobmsg.h>
#include <libubox/utils.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <getopt.h>

#include "uqmi.h"
#include "commands.h"
#include "client.h"

#define CMD_OPT(_arg) (-2 - _arg)

#define __uqmi_command(_name, _optname, _arg, _option) { #_optname, _arg##_argument, NULL, CMD_OPT(__UQMI_COMMAND_##_name) }
static const struct option uqmi_getopt[] = {
	__uqmi_commands,
	{ "single", no_argument, NULL, 's' },
	{ "device", required_argument, NULL, 'd' },
	{ "keep-client-id", required_argument, NULL, 'k' },
	{ "release-client-id", required_argument, NULL, 'r' },
	{ "mbim",  no_argument, NULL, 'm' },
	{ "timeout", required_argument, NULL, 't' },
	{ NULL, 0, NULL, 0 }
};
#undef __uqmi_command

/* commands that send a request (not parameter options) */
#define __uqmi_command(_name, _optname, _arg, _option) [__UQMI_COMMAND_##_name] = (int)(_option) != (int)CMD_TYPE_OPTION
static const bool cmd_request[__UQMI_COMMAND_LAST] = {
	__uqmi_commands
};
#undef __uqmi_command

/* the help of the phase 4 services, once their branch is merged: a
 * service is built when its data file exists (QMI_HAVE_<SVC>) and its
 * commands-<svc>.h, included from commands.h, defines <svc>_helptext */
#if defined(QMI_HAVE_LOC) && defined(loc_helptext)
#define uqmi_loc_help loc_helptext
#else
#define uqmi_loc_help ""
#endif
#if defined(QMI_HAVE_SAR) && defined(sar_helptext)
#define uqmi_sar_help sar_helptext
#else
#define uqmi_sar_help ""
#endif
#if defined(QMI_HAVE_TMD) && defined(tmd_helptext)
#define uqmi_tmd_help tmd_helptext
#else
#define uqmi_tmd_help ""
#endif

static int usage(const char *progname)
{
	fprintf(stderr, "Usage: %s <options|actions>\n"
		"Options:\n"
		"  --single, -s:                     Print output as a single line (for scripts)\n"
		"  --device=NAME, -d NAME:           Set device name to NAME (required)\n"
		"  --keep-client-id <name>:          Keep Client ID for service <name>\n"
		"  --release-client-id <name>:       Release Client ID after exiting\n"
		"  --mbim, -m                        NAME is an MBIM device with EXT_QMUX support\n"
		"  --timeout, -t                     response timeout in msecs\n"
		"\n"
		"Services:                           dms, nas, pds, wds, wms\n"
		"\n"
		"Actions:\n"
		"  --get-versions:                   Get service versions\n"
		"  --set-client-id <name>,<id>:      Set Client ID for service <name> to <id>\n"
		"                                    (implies --keep-client-id)\n"
		"  --get-client-id <name>:           Connect and get Client ID for service <name>\n"
		"                                    (implies --keep-client-id)\n"
		"  --sync:                           Release all Client IDs\n"
		wds_helptext
		dms_helptext
		uim_helptext
		nas_helptext
		wms_helptext
		wda_helptext
		uqmi_loc_help
		uqmi_sar_help
		uqmi_tmd_help
		"\n", progname);
	return 1;
}

/* uqmi checked the service name of --keep-client-id and
 * --release-client-id before it opened the device; uqmid keeps its own
 * clients, so the options do nothing else */
static void check_service(const char *name)
{
	static const char * const services[] = { "dms", "nas", "pds", "wds", "wms", "wda", "uim" };
	int i;

	for (i = 0; i < ARRAY_SIZE(services); i++)
		if (!strcasecmp(name, services[i]))
			return;

	fprintf(stderr, "Invalid service %s\n", name);
	exit(1);
}

static void add_arg(struct blob_buf *b, const char *option, const char *arg)
{
	char buf[64];

	snprintf(buf, sizeof(buf), "--%s", option);
	blobmsg_add_string(b, NULL, buf);
	if (arg)
		blobmsg_add_string(b, NULL, arg);
}

int main(int argc, char **argv)
{
	static struct blob_buf b;
	struct uqmi_client c = {};
	const char *device = NULL;
	long timeout = -1;
	void *args;
	int ch;

	blob_buf_init(&b, 0);
	args = blobmsg_open_array(&b, "args");

	while ((ch = getopt_long(argc, argv, "d:k:smt:", uqmi_getopt, NULL)) != -1) {
		int cmd_opt = CMD_OPT(ch);

		if (ch < 0 && cmd_opt >= 0 && cmd_opt < __UQMI_COMMAND_LAST) {
			add_arg(&b, uqmi_getopt[cmd_opt].name, optarg);
			if (cmd_request[cmd_opt])
				c.wait_ms += cmd_opt == __UQMI_COMMAND_nas_network_scan ?
					UQMI_CLIENT_SCAN_WAIT : UQMI_CLIENT_CMD_WAIT;
			continue;
		}

		switch(ch) {
		case 'r':
			check_service(optarg);
			add_arg(&b, "release-client-id", optarg);
			break;
		case 'k':
			check_service(optarg);
			add_arg(&b, "keep-client-id", optarg);
			break;
		case 'd':
			device = optarg;
			break;
		case 's':
			c.single = true;
			break;
		case 'm':
			/* the driver is chosen when the modem is added to uqmid */
			break;
		case 't':
			timeout = atol(optarg);
			break;
		default:
			return usage(argv[0]);
		}
	}

	if (!device) {
		fprintf(stderr, "No device given\n");
		return usage(argv[0]);
	}

	blobmsg_close_array(&b, args);

	if (timeout >= 0) {
		/* uqmid takes 1 .. 120000 ms for the whole run */
		if (timeout < 1)
			timeout = 1;
		if (timeout > UQMI_CLIENT_MAX_TIMEOUT)
			timeout = UQMI_CLIENT_MAX_TIMEOUT;
		blobmsg_add_u32(&b, "timeout_ms", timeout);
		c.wait_ms = timeout;
	} else if (!c.wait_ms) {
		c.wait_ms = UQMI_CLIENT_CMD_WAIT;
	}
	c.wait_ms += UQMI_CLIENT_EXTRA_WAIT;

	c.device = device;
	c.call = b.head;

	switch (uqmi_client_run(&c)) {
	case UQMI_CLIENT_OK:
		return 0;
	case UQMI_CLIENT_NO_DEVICE:
		fprintf(stderr, "Failed to open device\n");
		return 2;
	case UQMI_CLIENT_NO_UQMID:
		fprintf(stderr, "Failed to connect to uqmid\n");
		return 2;
	case UQMI_CLIENT_USAGE:
		return usage(argv[0]);
	default:
		return -1;
	}
}
