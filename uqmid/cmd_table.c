/*
 * uqmid -- tiny QMI support implementation
 *
 * The uqmi side of the command engine: the command table, the state of the
 * handlers, uqmi's getopt table and the few uqmi functions the handlers
 * call. See cmd_table.h.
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

#include <getopt.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <libubox/blobmsg.h>
#include <libubox/utils.h>

/* uqmi's own headers: this file must not include uqmid's */
#include "uqmi/uqmi.h"
#include "uqmi/commands.h"

#include "cmd_table.h"

#define REFUSED_SESSION "Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown or " \
	"'ubus call uqmid.modem.<name> up|down'"
#define REFUSED_CID "Refused by uqmid: client ids are managed by uqmid"
#define REFUSED_SYNC "Refused by uqmid: --sync would release the client ids of uqmid"

/* ubus method names that differ from the internal name, see
 * docs/ubus-api.md and scripts/uqmi-commands.py */
static const struct {
	const char *name;
	const char *method;
} renamed[] = {
	{ "version", "ctl_version" },
	{ "nas_do_set_system_selection", "nas_set_system_selection" },
};

static const struct {
	const char *name;
	const char *text;
} refused[] = {
	{ "sync", REFUSED_SYNC },
	{ "get_client_id", REFUSED_CID },
	{ "set_client_id", REFUSED_CID },
	{ "wds_start_network", REFUSED_SESSION },
	{ "wds_stop_network", REFUSED_SESSION },
	{ "wds_set_autoconnect_settings", REFUSED_SESSION },
};

/* commands that change the state of their client (uqmi used a new client
 * per process, so the change never outlived the command) */
static const char * const own_client[] = {
	"wds_set_ip_family",
	"wds_bind_mux",
	"wds_reset",
	"dms_reset",
	/* a logical channel belongs to the client that opened it */
	"uim_open_logical_channel",
};

#define __uqmi_command(_name, _optname, _arg, _type) \
	[__UQMI_COMMAND_##_name] = { #_name, #_optname, _arg##_argument, _type }
static const struct {
	const char *name;
	const char *option;
	int arg;
	int type;
} commands[__UQMI_COMMAND_LAST] = {
	__uqmi_commands
};
#undef __uqmi_command

static struct uqmi_cmd_info info[__UQMI_COMMAND_LAST];

static const char *service_name(int type, const char *name)
{
	static const struct {
		int type;
		const char *name;
	} services[] = {
		{ QMI_SERVICE_CTL, "ctl" },
		{ QMI_SERVICE_WDS, "wds" },
		{ QMI_SERVICE_DMS, "dms" },
		{ QMI_SERVICE_NAS, "nas" },
		{ QMI_SERVICE_WMS, "wms" },
		{ QMI_SERVICE_WDA, "wda" },
		{ QMI_SERVICE_UIM, "uim" },
		{ QMI_SERVICE_LOC, "loc" },
		{ QMI_SERVICE_SAR, "sar" },
		{ QMI_SERVICE_TMD, "tmd" },
	};
	int i;

	if (type == CMD_TYPE_OPTION) {
		/* options are named <service>_..., except set_client_id */
		for (i = 0; i < ARRAY_SIZE(services); i++) {
			size_t len = strlen(services[i].name);

			if (!strncmp(name, services[i].name, len) && name[len] == '_')
				return services[i].name;
		}
		return "ctl";
	}

	for (i = 0; i < ARRAY_SIZE(services); i++)
		if (services[i].type == type)
			return services[i].name;

	return "ctl";
}

static void table_init(void)
{
	int i, j;

	if (info[0].option)
		return;

	for (i = 0; i < __UQMI_COMMAND_LAST; i++) {
		struct uqmi_cmd_info *c = &info[i];

		c->option = commands[i].option;
		c->type = commands[i].type;
		c->has_arg = commands[i].arg != no_argument;
		c->service = service_name(c->type, commands[i].name);
		c->hidden = !strncmp(c->option, "__", 2);

		for (j = 0; j < ARRAY_SIZE(refused); j++)
			if (!strcmp(refused[j].name, commands[i].name))
				c->refused = refused[j].text;
		for (j = 0; j < ARRAY_SIZE(own_client); j++)
			if (!strcmp(own_client[j], commands[i].name))
				c->own_client = true;

		if (c->type == CMD_TYPE_OPTION || c->refused)
			continue;

		c->method = commands[i].name;
		for (j = 0; j < ARRAY_SIZE(renamed); j++)
			if (!strcmp(renamed[j].name, commands[i].name))
				c->method = renamed[j].method;
	}
}

int uqmi_cmd_count(void)
{
	return __UQMI_COMMAND_LAST;
}

const struct uqmi_cmd_info *uqmi_cmd_get(int idx)
{
	if (idx < 0 || idx >= __UQMI_COMMAND_LAST)
		return NULL;

	table_init();
	return &info[idx];
}

/* the section of every UQMI_CMD_STATE variable, see uqmi/commands.h */
extern char __start_uqmi_cmd_state[];
extern char __stop_uqmi_cmd_state[];

void uqmi_cmd_state_reset(void)
{
	static char *copy;
	size_t len = __stop_uqmi_cmd_state - __start_uqmi_cmd_state;

	if (!copy) {
		copy = malloc(len ? len : 1);
		if (!copy)
			abort();
		memcpy(copy, __start_uqmi_cmd_state, len);
		return;
	}

	memcpy(__start_uqmi_cmd_state, copy, len);
}

enum uqmi_step uqmi_cmd_prepare(int idx, void *msg, char *arg)
{
	/* handlers ignore qmi and req; only the uqmi runner used them */
	static struct qmi_request req;

	return uqmi_cmd_handler[idx].prepare(NULL, &req, msg, arg);
}

void uqmi_cmd_answer(int idx, void *msg)
{
	static struct qmi_request req;

	uqmi_cmd_handler[idx].cb(NULL, &req, msg);
}

void uqmi_cmd_status_init(void)
{
	blob_buf_init(&status, 0);
}

struct blob_attr *uqmi_cmd_status(void)
{
	if (!status.head || !blob_len(status.head))
		return NULL;

	return blob_data(status.head);
}

void uqmi_cmd_add_error(const char *msg)
{
	uqmi_add_error(msg);
}

/* uqmi's getopt table (uqmi/uqmi.c) */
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

int uqmi_cmd_parse(int argc, char **argv, void (*add)(void *ctx, int idx, char *arg),
		   void *ctx, char *err, int err_len)
{
	int ch;

	/* start over (glibc and musl both reset on 0) and keep quiet */
	optind = 0;
	opterr = 0;

	while ((ch = getopt_long(argc, argv, ":d:k:smt:", uqmi_getopt, NULL)) != -1) {
		int cmd_opt = CMD_OPT(ch);

		if (ch < 0 && cmd_opt >= 0 && cmd_opt < __UQMI_COMMAND_LAST) {
			add(ctx, cmd_opt, optarg);
			continue;
		}

		switch (ch) {
		case 'd':
		case 'k':
		case 'r':
		case 's':
		case 'm':
		case 't':
			/* handled by the client, or meaningless with uqmid */
			break;
		case ':':
			snprintf(err, err_len, "option '%s' requires an argument", argv[optind - 1]);
			return -1;
		default:
			snprintf(err, err_len, "unrecognized option '%s'", argv[optind - 1]);
			return -1;
		}
	}

	return 0;
}

/* --- uqmi functions the handlers call ------------------------------------ */

void uqmi_add_command(char *arg, int cmd)
{
	uqmid_cmd_queue(cmd, arg);
}

int uqmid_cmd_fprintf(FILE *f, const char *fmt, ...)
{
	char buf[256];
	va_list ap;
	int ret;

	va_start(ap, fmt);
	if (f != stderr) {
		ret = vfprintf(f, fmt, ap);
		va_end(ap);
		return ret;
	}
	ret = vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	uqmid_cmd_stderr(buf);

	return ret;
}

/* only --get-client-id and --set-client-id use these, and uqmid refuses
 * both: they never run */
int qmi_service_connect(struct qmi_dev *qmi, QmiService svc, int client_id)
{
	return -1;
}

int qmi_service_get_client_id(struct qmi_dev *qmi, QmiService svc)
{
	return -1;
}

QmiService qmi_service_get_by_name(const char *str)
{
	return -1;
}
