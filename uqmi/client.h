/*
 * uqmi -- tiny QMI support implementation
 *
 * The uqmi client's side of ubus (client.c): finds the modem of a device
 * in uqmid and runs a command line through its uqmi method.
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
 */

#ifndef __UQMI_CLIENT_H
#define __UQMI_CLIENT_H

#include <stdbool.h>
#include <libubox/blob.h>

/* how long the client waits for uqmid, in ms (docs/ubus-api.md) */
#define UQMI_CLIENT_CMD_WAIT	10000	/* per command, without -t */
#define UQMI_CLIENT_SCAN_WAIT	30000	/* for --network-scan, without -t */
#define UQMI_CLIENT_EXTRA_WAIT	2000	/* on top of either, or of -t */
#define UQMI_CLIENT_MAX_TIMEOUT	120000	/* the largest timeout_ms of uqmid */

enum uqmi_client_result {
	UQMI_CLIENT_OK,
	UQMI_CLIENT_FAILED,	/* printed; uqmi exits with -1 */
	UQMI_CLIENT_NO_DEVICE,	/* "Failed to open device", exit 2 */
	UQMI_CLIENT_NO_UQMID,	/* "Failed to connect to uqmid", exit 2 */
	UQMI_CLIENT_USAGE,	/* message printed; the usage text follows */
};

struct uqmi_client {
	const char *device;	/* -d: a device path or a modem name */
	struct blob_attr *call;	/* the arguments of the uqmi method */
	unsigned int wait_ms;	/* the longest wait for ubus, in all */
	bool single;		/* -s */
};

enum uqmi_client_result uqmi_client_run(struct uqmi_client *c);

#endif
