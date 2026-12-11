/*
 * uqmi -- tiny QMI support implementation
 *
 * The uqmi client's side of ubus: finds the modem of a device with
 * "uqmid list", runs the command line through the modem's uqmi method and
 * prints the reply the way uqmi printed its results (docs/ubus-api.md,
 * "uqmi" and "The uqmi client").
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

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <libubox/blobmsg.h>
#include <libubox/blobmsg_json.h>
#include <libubus.h>

#include "client.h"

static struct blob_buf b;

struct client_state {
	struct uqmi_client *c;
	int64_t end;
	char *modem;		/* the name of the modem in uqmid */
	struct blob_attr *reply;
};

static int64_t now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

/* what is left of the wait; at least 1 ms, as 0 would mean no timeout */
static int remaining(struct client_state *s)
{
	int64_t left = s->end - now_ms();

	return left > 0 ? left : 1;
}

static bool same_device(const char *a, const char *b)
{
	char ra[PATH_MAX], rb[PATH_MAX];

	if (!strcmp(a, b))
		return true;

	/* realpath() resolves names only; nothing is opened */
	return realpath(a, ra) && realpath(b, rb) && !strcmp(ra, rb);
}

enum {
	MODEM_NAME,
	MODEM_DEVICE,
	__MODEM_MAX,
};

static const struct blobmsg_policy modem_policy[__MODEM_MAX] = {
	[MODEM_NAME] = { .name = "name", .type = BLOBMSG_TYPE_STRING },
	[MODEM_DEVICE] = { .name = "device", .type = BLOBMSG_TYPE_STRING },
};

static void list_cb(struct ubus_request *req, int type, struct blob_attr *msg)
{
	static const struct blobmsg_policy policy = { .name = "modems", .type = BLOBMSG_TYPE_ARRAY };
	struct client_state *s = req->priv;
	struct blob_attr *modems, *cur, *tb[__MODEM_MAX];
	size_t rem;

	blobmsg_parse(&policy, 1, &modems, blob_data(msg), blob_len(msg));
	if (!modems)
		return;

	/* a device path first, through symlinks; else a modem name */
	blobmsg_for_each_attr(cur, modems, rem) {
		blobmsg_parse(modem_policy, __MODEM_MAX, tb, blobmsg_data(cur), blobmsg_data_len(cur));
		if (!tb[MODEM_NAME] || !tb[MODEM_DEVICE])
			continue;
		if (same_device(s->c->device, blobmsg_get_string(tb[MODEM_DEVICE]))) {
			free(s->modem);
			s->modem = strdup(blobmsg_get_string(tb[MODEM_NAME]));
			return;
		}
		if (!s->modem && !strcmp(s->c->device, blobmsg_get_string(tb[MODEM_NAME])))
			s->modem = strdup(s->c->device);
	}
}

static void uqmi_cb(struct ubus_request *req, int type, struct blob_attr *msg)
{
	struct client_state *s = req->priv;

	free(s->reply);
	s->reply = blob_memdup(msg);
}

/* one printed value, as uqmi printed its status buffer */
static void print_entry(struct uqmi_client *c, struct blob_attr *entry)
{
	static const struct blobmsg_policy policy[2] = {
		{ .name = "name", .type = BLOBMSG_TYPE_STRING },
		{ .name = "value", .type = BLOBMSG_TYPE_UNSPEC },
	};
	struct blob_attr *tb[2];
	char *str;

	blobmsg_parse(policy, 2, tb, blobmsg_data(entry), blobmsg_data_len(entry));
	if (!tb[1])
		return;

	blob_buf_init(&b, 0);
	blobmsg_add_field(&b, blobmsg_type(tb[1]), tb[0] ? blobmsg_get_string(tb[0]) : NULL,
			  blobmsg_data(tb[1]), blobmsg_data_len(tb[1]));
	str = blobmsg_format_json_indent(blob_data(b.head), false, c->single ? -1 : 0);
	if (!str)
		return;

	printf("%s\n", str);
	free(str);
}

enum {
	REPLY_OUTPUT,
	REPLY_OK,
	REPLY_TIMED_OUT,
	REPLY_STDERR,
	REPLY_USAGE,
	REPLY_ERROR,
	__REPLY_MAX,
};

static const struct blobmsg_policy reply_policy[__REPLY_MAX] = {
	[REPLY_OUTPUT] = { .name = "output", .type = BLOBMSG_TYPE_ARRAY },
	[REPLY_OK] = { .name = "ok", .type = BLOBMSG_TYPE_BOOL },
	[REPLY_TIMED_OUT] = { .name = "timed_out", .type = BLOBMSG_TYPE_BOOL },
	[REPLY_STDERR] = { .name = "stderr", .type = BLOBMSG_TYPE_STRING },
	[REPLY_USAGE] = { .name = "usage", .type = BLOBMSG_TYPE_STRING },
	[REPLY_ERROR] = { .name = "error", .type = BLOBMSG_TYPE_STRING },
};

static enum uqmi_client_result print_reply(struct uqmi_client *c, int status, struct blob_attr *reply)
{
	struct blob_attr *tb[__REPLY_MAX], *cur;
	size_t rem;

	memset(tb, 0, sizeof(tb));
	if (reply)
		blobmsg_parse(reply_policy, __REPLY_MAX, tb, blob_data(reply), blob_len(reply));

	switch (status) {
	case UBUS_STATUS_OK:
		break;
	case UBUS_STATUS_NOT_FOUND:
		/* the modem was removed meanwhile */
		return UQMI_CLIENT_NO_DEVICE;
	case UBUS_STATUS_CONNECTION_FAILED:
		/* with a text: the modem's device is gone; without: ubusd went
		 * away */
		return tb[REPLY_ERROR] ? UQMI_CLIENT_NO_DEVICE : UQMI_CLIENT_NO_UQMID;
	case UBUS_STATUS_TIMEOUT:
		fprintf(stderr, "Request timed out\n");
		return UQMI_CLIENT_FAILED;
	default:
		fprintf(stderr, "%s\n", tb[REPLY_ERROR] ? blobmsg_get_string(tb[REPLY_ERROR]) :
			ubus_strerror(status));
		return UQMI_CLIENT_FAILED;
	}

	if (!tb[REPLY_OUTPUT] || !tb[REPLY_OK]) {
		fprintf(stderr, "%s\n", ubus_strerror(UBUS_STATUS_NO_DATA));
		return UQMI_CLIENT_FAILED;
	}

	if (tb[REPLY_USAGE]) {
		/* uqmid's getopt refused an option this client knows: the
		 * command tables differ */
		fprintf(stderr, "uqmi: %s\n", blobmsg_get_string(tb[REPLY_USAGE]));
		return UQMI_CLIENT_USAGE;
	}

	/* uqmi wrote these as it ran, before the value of the step */
	if (tb[REPLY_STDERR])
		fputs(blobmsg_get_string(tb[REPLY_STDERR]), stderr);
	if (tb[REPLY_TIMED_OUT] && blobmsg_get_bool(tb[REPLY_TIMED_OUT]))
		fprintf(stderr, "Request timed out\n");

	blobmsg_for_each_attr(cur, tb[REPLY_OUTPUT], rem)
		if (blobmsg_type(cur) == BLOBMSG_TYPE_TABLE)
			print_entry(c, cur);

	return blobmsg_get_bool(tb[REPLY_OK]) ? UQMI_CLIENT_OK : UQMI_CLIENT_FAILED;
}

enum uqmi_client_result uqmi_client_run(struct uqmi_client *c)
{
	struct client_state s = { .c = c, .end = now_ms() + c->wait_ms };
	struct ubus_context *ctx;
	enum uqmi_client_result ret;
	char obj[128];
	uint32_t id;
	int status;

	/* the default socket, or the one the tests run their ubusd on */
	ctx = ubus_connect(getenv("UQMI_UBUS_SOCKET"));
	if (!ctx)
		return UQMI_CLIENT_NO_UQMID;

	if (ubus_lookup_id(ctx, "uqmid", &id) ||
	    ubus_invoke(ctx, id, "list", NULL, list_cb, &s, remaining(&s))) {
		ret = UQMI_CLIENT_NO_UQMID;
		goto out;
	}

	if (!s.modem || snprintf(obj, sizeof(obj), "uqmid.modem.%s", s.modem) >= sizeof(obj) ||
	    ubus_lookup_id(ctx, obj, &id)) {
		ret = UQMI_CLIENT_NO_DEVICE;
		goto out;
	}

	status = ubus_invoke(ctx, id, "uqmi", c->call, uqmi_cb, &s, remaining(&s));
	ret = print_reply(c, status, s.reply);

out:
	free(s.modem);
	free(s.reply);
	ubus_free(ctx);
	return ret;
}
