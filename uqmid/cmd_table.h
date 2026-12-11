/*
 * uqmid -- tiny QMI support implementation
 *
 * The uqmi command handlers, as seen by uqmid.
 *
 * uqmi's commands (uqmi/commands*.c) are built into uqmid unchanged. They use
 * uqmi's own struct qmi_dev and struct qmi_request, which clash with uqmid's,
 * so they live in their own files (uqmi/commands.c, uqmid/cmd_table.c) and
 * this header is the only way between the two sides. It uses no type of
 * either side.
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

#ifndef __UQMID_CMD_TABLE_H
#define __UQMID_CMD_TABLE_H

#include <stdbool.h>
#include <stdio.h>
#include <libubox/blob.h>

/* the message buffer a step writes its request into (as uqmi's) */
/* room for a request: the arguments of a run are limited (uqmid/cmd.c,
 * CMD_MAX_ARGS) so that what the handlers encode always fits */
#define UQMI_CMD_MSG_LEN 4096

/* what a step's prepare asks for (uqmi's enum qmi_cmd_result) */
enum uqmi_step {
	UQMI_STEP_DONE,
	UQMI_STEP_REQUEST,
	UQMI_STEP_EXIT,
};

/* type of an option step (uqmi's CMD_TYPE_OPTION); commands have the QMI
 * service number instead */
#define UQMI_CMD_OPTION -1

struct uqmi_cmd_info {
	/* long option without "--", e.g. "get-imei" */
	const char *option;
	/* ubus method, NULL for options and refused commands */
	const char *method;
	/* "ctl", "wds", ...: the service the command or option belongs to */
	const char *service;
	/* UQMI_CMD_OPTION or the QMI service number */
	int type;
	bool has_arg;
	/* not exported, refused by the uqmi method: the error text */
	const char *refused;
	/* reached only through options (--__set-system-selection) */
	bool hidden;
	/* changes the state of the QMI client it is sent on: a run with it
	 * gets a client of its own for that service (docs/ubus-api.md) */
	bool own_client;
};

int uqmi_cmd_count(void);
const struct uqmi_cmd_info *uqmi_cmd_get(int idx);

/* Put every variable of the handlers back to its start value. The first
 * call (at start-up, before any step ran) takes the copy. */
void uqmi_cmd_state_reset(void);

/* run a step's prepare / its answer callback; the result goes into the
 * status buffer, see uqmi_cmd_status() */
enum uqmi_step uqmi_cmd_prepare(int idx, void *msg, char *arg);
void uqmi_cmd_answer(int idx, void *msg);

/* the status buffer: cleared before each step; uqmi prints its first
 * attribute, which uqmi_cmd_status() returns (NULL: nothing to print) */
void uqmi_cmd_status_init(void);
struct blob_attr *uqmi_cmd_status(void);
void uqmi_cmd_add_error(const char *msg);

/*
 * Parse a uqmi command line (argv[0] is the program name) with uqmi's own
 * getopt table. add() is called for every command and option, in order.
 * -d, -s, -t, -m, --keep-client-id and --release-client-id are accepted
 * and skipped. Returns 0, or -1 with the getopt error text in err.
 */
int uqmi_cmd_parse(int argc, char **argv, void (*add)(void *ctx, int idx, char *arg),
		   void *ctx, char *err, int err_len);

/* provided by the runner (uqmid/cmd.c): */
/* a handler queues one more step (uqmi_add_command) */
void uqmid_cmd_queue(int idx, char *arg);
/* a handler wrote to stderr */
void uqmid_cmd_stderr(const char *text);

/* fprintf() of the handlers (cmd_compat.h) */
int uqmid_cmd_fprintf(FILE *f, const char *fmt, ...) __attribute__((format(printf, 2, 3)));

#endif /* __UQMID_CMD_TABLE_H */
