/*
 * uqmid
 * Copyright (C) 2023 Alexander Couzens <lynxis@fe80.eu>
 *
 * based on netifd/ubus.c by
 * Copyright (C) 2012 Felix Fietkau <nbd@openwrt.org>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License version 2
 * as published by the Free Software Foundation
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 */
#include <ctype.h>
#include <errno.h>
#include "gsmtap_util.h"
#include "osmocom/fsm.h"
#include "qmi-enums-wds.h"

#include <arpa/inet.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <stdio.h>

#include <libubus.h>
#include <talloc.h>

#include "qmi-errors.h"
#include "uqmid.h"
#include "logging.h"
#include "modem.h"
#include "modem_fsm.h"
#include "utils.h"

#include "ubus.h"
#include "cmd.h"
#include "request.h"

#include "events.h"

struct ubus_context *ubus_ctx = NULL;
static struct blob_buf b;
static const char *ubus_path;
/* global object */

static void uqmid_ubus_add_fd(void)
{
	ubus_add_uloop(ubus_ctx);
	system_fd_set_cloexec(ubus_ctx->sock.fd);
}

static int uqmid_handle_restart(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
				const char *method, struct blob_attr *msg)
{
	/* uqmid never spawns or execs a process (docs/plan.md): nothing to do */
	return 0;
}

static int uqmid_reload(void)
{
	return 1;
}

static int uqmid_handle_reload(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			       const char *method, struct blob_attr *msg)
{
	if (uqmid_reload())
		return UBUS_STATUS_NOT_FOUND;

	return UBUS_STATUS_OK;
}

enum {
	GSMTAP_TARGET,
	__GSMTAP_MAX
};

static const struct blobmsg_policy enable_gsmtap_policy[__GSMTAP_MAX] = {
	[GSMTAP_TARGET] = { .name = "target", .type = BLOBMSG_TYPE_STRING },
};

static int enable_gsmtap(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			 const char *method, struct blob_attr *msg)
{
	struct blob_attr *tb[__GSMTAP_MAX];
	char *target = NULL;
	int ret;

	blobmsg_parse(enable_gsmtap_policy, __GSMTAP_MAX, tb, blob_data(msg), blob_len(msg));
	if (tb[GSMTAP_TARGET]) {
		target = blobmsg_get_string(tb[GSMTAP_TARGET]);
	} else {
		target = "127.0.0.1";
	}
	ret = gsmtap_enable(target);
	if (ret)
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

static int disable_gsmtap_policy(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
				 const char *method, struct blob_attr *msg)
{
	gsmtap_disable();
	return UBUS_STATUS_OK;
}

static int uqmid_add_object(struct ubus_object *obj)
{
	int ret = ubus_add_object(ubus_ctx, obj);

	if (ret != 0)
		LOG_ERROR("Failed to publish object '%s': %s\n", obj->name, ubus_strerror(ret));

	return ret;
}

enum {
	AM_NAME,
	AM_DEVICE,
	AM_DRIVER,
	__AM_MAX
};

/** ubus call add_modem{name: slot1, device: /dev/cdc-wdm0, driver: qmi or mbim (optional, default qmi)}` */
static const struct blobmsg_policy add_modem_policy[__AM_MAX] = {
	[AM_NAME] = { .name = "name", .type = BLOBMSG_TYPE_STRING },
	[AM_DEVICE] = { .name = "device", .type = BLOBMSG_TYPE_STRING },
	[AM_DRIVER] = { .name = "driver", .type = BLOBMSG_TYPE_STRING },
};

static int add_modem(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
		     const char *method, struct blob_attr *msg)
{
	struct blob_attr *tb[__AM_MAX];
	char *name = NULL;
	char *device = NULL;
	/* tunnel qmi over mbim? */
	bool qmi_over_mbim = false;
	int ret;

	blobmsg_parse(add_modem_policy, __AM_MAX, tb, blob_data(msg), blob_len(msg));
	if (!tb[AM_NAME]) {
		LOG_ERROR("ubus add_modem: missing required argument name.");
		return UBUS_STATUS_INVALID_ARGUMENT;
	}
	name = blobmsg_get_string(tb[AM_NAME]);

	if (!tb[AM_DEVICE]) {
		LOG_ERROR("ubus add_modem: missing required argument device.");
		return UBUS_STATUS_INVALID_ARGUMENT;
	}
	device = blobmsg_get_string(tb[AM_DEVICE]);

	if (tb[AM_DRIVER]) {
		const char *driver = blobmsg_get_string(tb[AM_DRIVER]);
		if (!strcmp(driver, "qmi")) {
			/* default */
		} else if (!strcmp(driver, "mbim")) {
			/* QMI over MBIM is not done yet, see docs/status.md */
			LOG_ERROR("ubus add_modem: driver mbim is not supported yet.");
			return UBUS_STATUS_NOT_SUPPORTED;
		} else {
			LOG_ERROR("ubus add_modem: invalid driver. Valid qmi or mbim.");
			return UBUS_STATUS_INVALID_ARGUMENT;
		}
	}

	ret = uqmid_modem_add(name, device, qmi_over_mbim);
	if (ret == -EINVAL || ret == -EALREADY)
		return UBUS_STATUS_INVALID_ARGUMENT;
	if (ret)
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

/** ubus call remove_modem{name: slot1}` */
enum {
	RM_NAME,
	__RM_MAX,
};

static const struct blobmsg_policy remove_modem_policy[__RM_MAX] = {
	[RM_NAME] = { .name = "name", .type = BLOBMSG_TYPE_STRING },
};

static int remove_modem(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			const char *method, struct blob_attr *msg)
{
	struct blob_attr *tb[__RM_MAX];
	struct modem *modem;
	char *name = NULL;
	int ret;

	blobmsg_parse(remove_modem_policy, __RM_MAX, tb, blob_data(msg), blob_len(msg));
	if (!tb[RM_NAME]) {
		LOG_ERROR("ubus add_modem: missing required argument name.");
		return UBUS_STATUS_INVALID_ARGUMENT;
	}
	name = blobmsg_get_string(tb[RM_NAME]);
	modem = uqmid_modem_find_by_name(name);
	if (!modem) {
		LOG_ERROR("Couldn't find modem %s.", name);
		return UBUS_STATUS_NOT_FOUND;
	}

	ret = uqmid_modem_remove(modem);
	if (ret)
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

/** clean up the ubus state of a modem */
void uqmid_ubus_modem_destroy(struct modem *modem)
{
	ubus_remove_object(ubus_ctx, &modem->ubus);
}

/* "LIVE" -> "live": the state strings of docs/ubus-api.md */
const char *uqmid_state_str(const char *fsm_name, char *buf, size_t len)
{
	size_t i;

	for (i = 0; fsm_name[i] && i + 1 < len; i++)
		buf[i] = tolower((unsigned char) fsm_name[i]);
	buf[i] = '\0';

	return buf;
}

static struct blob_buf ev;

/**
 * send uqmid.modem.<name>.<event> (docs/ubus-api.md, Events): "name" and
 * the members of fields, a blobmsg table (NULL: no more fields)
 */
void uqmid_ubus_modem_event(struct modem *modem, const char *event, struct blob_attr *fields)
{
	struct blob_attr *cur;
	char *type;
	size_t rem;

	if (!ubus_ctx || !modem->ubus.name)
		return;

	type = talloc_asprintf(modem, "%s.%s", modem->ubus.name, event);
	if (!type)
		return;

	/* own buffer: an event can be sent while a method builds its reply */
	blob_buf_init(&ev, 0);
	blobmsg_add_string(&ev, "name", modem->name);
	if (fields)
		blobmsg_for_each_attr(cur, fields, rem)
			blobmsg_add_blob(&ev, cur);
	ubus_send_event(ubus_ctx, type, ev.head);
	talloc_free(type);
}

/** send the uqmid.modem.<name>.state event (docs/ubus-api.md, Events) */
void uqmid_ubus_modem_state_event(struct modem *modem, const char *previous)
{
	char state[32], prev[32];
	char *event;

	if (!ubus_ctx || !modem->ubus.name)
		return;

	event = talloc_asprintf(modem, "%s.state", modem->ubus.name);
	if (!event)
		return;

	/* own buffer: a state change can happen while a method builds its
	 * reply in b */
	blob_buf_init(&ev, 0);
	blobmsg_add_string(&ev, "name", modem->name);
	blobmsg_add_string(&ev, "state", uqmid_state_str(osmo_fsm_inst_state_name(modem->fi), state, sizeof(state)));
	blobmsg_add_string(&ev, "previous", uqmid_state_str(previous, prev, sizeof(prev)));
	blobmsg_add_string(&ev, "reason", modem->last_error ? modem->last_error : "");
	ubus_send_event(ubus_ctx, event, ev.head);
	talloc_free(event);
}

static struct blob_buf ev_fields;

void uqmid_ubus_packet_service_event(struct modem *modem, bool connected, int ip_family, int reason,
				     int verbose_type, int verbose_reason)
{
	blob_buf_init(&ev_fields, 0);
	blobmsg_add_u8(&ev_fields, "connected", connected);
	blobmsg_add_string(&ev_fields, "family", ip_family == 6 ? "ipv6" : "ipv4");
	blobmsg_add_u32(&ev_fields, "reason", reason);
	/* the modem's detailed cause (QmiWdsVerboseCallEndReasonType and its
	 * reason, e.g. 6/<3GPP cause>), only when it sent one */
	if (verbose_type) {
		blobmsg_add_u32(&ev_fields, "verbose_type", verbose_type);
		blobmsg_add_u32(&ev_fields, "verbose_reason", verbose_reason);
	}
	uqmid_ubus_modem_event(modem, "packet_service", ev_fields.head);
}

/* a family is up while the other one is still starting; the session number
 * is the one the session gets once both answered */
void uqmid_ubus_address_event(struct modem *modem, int ip_family, const char *address)
{
	blob_buf_init(&ev_fields, 0);
	blobmsg_add_string(&ev_fields, "family", ip_family == 6 ? "ipv6" : "ipv4");
	blobmsg_add_string(&ev_fields, "address", address);
	blobmsg_add_u32(&ev_fields, "session", modem->session + 1);
	uqmid_ubus_modem_event(modem, "address", ev_fields.head);
}

void uqmid_ubus_session_event(struct modem *modem, const char *reason)
{
	blob_buf_init(&ev_fields, 0);
	blobmsg_add_u32(&ev_fields, "session", modem->session);
	blobmsg_add_string(&ev_fields, "reason", reason);
	uqmid_ubus_modem_event(modem, "session", ev_fields.head);
}

void uqmid_ubus_sim_event(struct modem *modem, const char *state)
{
	blob_buf_init(&ev_fields, 0);
	blobmsg_add_string(&ev_fields, "state", state);
	blobmsg_add_u32(&ev_fields, "pin_retries", modem->sim.pin_retries);
	blobmsg_add_u32(&ev_fields, "puk_retries", modem->sim.puk_retries);
	uqmid_ubus_modem_event(modem, "sim", ev_fields.head);
}

static void uqmid_ubus_reconnect_timer(struct uloop_timeout *timeout)
{
	static struct uloop_timeout retry = {
		.cb = uqmid_ubus_reconnect_timer,
	};
	int t = 2;

	if (ubus_reconnect(ubus_ctx, ubus_path) != 0) {
		LOG_INFO("failed to reconnect, trying again in %d seconds\n", t);
		uloop_timeout_set(&retry, t * 1000);
		return;
	}

	LOG_INFO("reconnected to ubus, new id: %08x\n", ubus_ctx->local_id);
	uqmid_ubus_add_fd();
}

static void uqmid_ubus_connection_lost(struct ubus_context *ctx)
{
	uqmid_ubus_reconnect_timer(NULL);
}

static int list_modems(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
		       const char *method, struct blob_attr *msg)
{
	struct modem *modem;
	char state[32];
	void *array, *table;

	blob_buf_init(&b, 0);
	array = blobmsg_open_array(&b, "modems");
	list_for_each_entry(modem, &uqmid_modems, list) {
		table = blobmsg_open_table(&b, NULL);
		blobmsg_add_string(&b, "name", modem->name);
		blobmsg_add_string(&b, "device", modem->device);
		blobmsg_add_string(&b, "state", uqmid_state_str(osmo_fsm_inst_state_name(modem->fi), state, sizeof(state)));
		blobmsg_close_table(&b, table);
	}
	blobmsg_close_array(&b, array);

	ubus_send_reply(ctx, req, b.head);
	return UBUS_STATUS_OK;
}

static struct ubus_method main_object_methods[] = {
	{ .name = "restart", .handler = uqmid_handle_restart },
	{ .name = "reload", .handler = uqmid_handle_reload },
	UBUS_METHOD("enable_gsmtap", enable_gsmtap, enable_gsmtap_policy),
	{ .name = "disable_gsmtap", .handler = disable_gsmtap_policy },
	UBUS_METHOD("add_modem", add_modem, add_modem_policy),
	UBUS_METHOD("remove_modem", remove_modem, remove_modem_policy),
	UBUS_METHOD_NOARG("list", list_modems),
};

static struct ubus_object_type main_object_type = UBUS_OBJECT_TYPE("uqmid", main_object_methods);

static struct ubus_object main_object = {
	.name = "uqmid",
	.type = &main_object_type,
	.methods = main_object_methods,
	.n_methods = ARRAY_SIZE(main_object_methods),
};

/* modem object */

/** ubus call uqmid.modem.some1 remove_modem{name: slot1}` */
static int modem_remove(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	int ret;

	ret = uqmid_modem_remove(modem);
	if (ret)
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

enum { CFG_APN, CFG_PIN, CFG_PINCODE, CFG_PUK, CFG_ROAMING, CFG_USERNAME, CFG_PASSWORD,
       CFG_PDPTYPE, CFG_AUTOCONNECT, CFG_MTU, CFG_V6APN, CFG_AUTH, CFG_PROFILE, CFG_V6PROFILE,
       CFG_MODES, CFG_PLMN, CFG_TIMEOUT, __CFG_MAX };

/** ubus call uqmid.modem.<name> configure '{"apn": "internet", "pin": "2342", "roaming": false}' */
static const struct blobmsg_policy modem_configure_policy[__CFG_MAX] = {
	[CFG_APN] = { .name = "apn", .type = BLOBMSG_TYPE_STRING },
	[CFG_PIN] = { .name = "pin", .type = BLOBMSG_TYPE_STRING },
	[CFG_PINCODE] = { .name = "pincode", .type = BLOBMSG_TYPE_STRING },
	[CFG_PUK] = { .name = "puk", .type = BLOBMSG_TYPE_STRING },
	[CFG_ROAMING] = { .name = "roaming", .type = BLOBMSG_TYPE_BOOL },
	[CFG_USERNAME] = { .name = "username", .type = BLOBMSG_TYPE_STRING },
	[CFG_PASSWORD] = { .name = "password", .type = BLOBMSG_TYPE_STRING },
	[CFG_PDPTYPE] = { .name = "pdptype", .type = BLOBMSG_TYPE_STRING },
	[CFG_AUTOCONNECT] = { .name = "autoconnect", .type = BLOBMSG_TYPE_BOOL },
	[CFG_MTU] = { .name = "mtu", .type = BLOBMSG_TYPE_INT32 },
	[CFG_V6APN] = { .name = "v6apn", .type = BLOBMSG_TYPE_STRING },
	[CFG_AUTH] = { .name = "auth", .type = BLOBMSG_TYPE_STRING },
	[CFG_PROFILE] = { .name = "profile", .type = BLOBMSG_TYPE_STRING },
	[CFG_V6PROFILE] = { .name = "v6profile", .type = BLOBMSG_TYPE_STRING },
	[CFG_MODES] = { .name = "modes", .type = BLOBMSG_TYPE_STRING },
	[CFG_PLMN] = { .name = "plmn", .type = BLOBMSG_TYPE_STRING },
	[CFG_TIMEOUT] = { .name = "timeout", .type = BLOBMSG_TYPE_INT32 },
};

/* a missing value keeps the old one, an empty string clears it */
static void config_set_string(struct modem *modem, char **field, struct blob_attr *attr)
{
	const char *value;

	if (!attr)
		return;

	TALLOC_FREE(*field);
	value = blobmsg_get_string(attr);
	if (value && *value)
		*field = talloc_strdup(modem, value);
}

/* configure gives another value than the one stored ("" is none) */
static bool config_string_differs(const char *stored, struct blob_attr *attr)
{
	return attr && strcmp(stored ? stored : "", blobmsg_get_string(attr));
}

static int config_pdp_type(const char *value, uint8_t *pdp_type)
{
	if (!*value || !strcmp(value, "ipv4"))
		*pdp_type = QMI_WDS_PDP_TYPE_IPV4;
	else if (!strcmp(value, "ipv6"))
		*pdp_type = QMI_WDS_PDP_TYPE_IPV6;
	else if (!strcmp(value, "ipv4v6"))
		*pdp_type = QMI_WDS_PDP_TYPE_IPV4_OR_IPV6;
	else
		return -EINVAL;

	return 0;
}

/* digits only, at most 6 of them */
static int config_number(const char *value, unsigned long *out)
{
	size_t len = strspn(value, "0123456789");

	*out = strtoul(value, NULL, 10);
	return value[len] || len > 6 ? -EINVAL : 0;
}

/* a profile index: 1 to 255, "" for none */
static int config_profile(struct blob_attr *attr, uint8_t *profile)
{
	unsigned long value;

	if (!attr)
		return 0;
	value = !config_number(blobmsg_get_string(attr), &value) ? value : 256;
	if (*blobmsg_get_string(attr) && value - 1 > 254)
		return -EINVAL;
	*profile = value;
	return 0;
}

/* the index of word (len bytes, case ignored) in words, -1 when not there */
static int config_word(const char *words, const char *word, size_t len)
{
	int i;

	for (i = 0; *words; i++, words += strlen(words) + 1)
		if (strlen(words) == len && !strncasecmp(words, word, len))
			return i;
	return -1;
}

/* the words of uqmi --set-network-modes and their QmiNasRatModePreference */
static const uint8_t config_mode_masks[] = { 0x03, 0x04, 0x08, 0x10, 0x20, 0x40, 0x7f };

static int config_modes(const char *value, uint16_t *modes)
{
	size_t len;
	int i;

	*modes = 0;
	while (*value) {
		len = strcspn(value, ",");
		i = config_word("cdma\0gsm\0umts\0lte\0td-scdma\0005gnr\0all\0", value, len);
		if (i < 0)
			return -EINVAL;
		*modes |= config_mode_masks[i];
		value += len;
		if (*value && !*++value)
			return -EINVAL;
	}
	return 0;
}

/* MCCMNC with a 2 or 3 digit MNC, or "" / "0" for automatic selection */
static int config_plmn(const char *value, struct modem_config *cfg)
{
	unsigned long number;
	size_t len = strlen(value);
	unsigned int div = len == 6 ? 1000 : 100;

	cfg->plmn = MODEM_PLMN_AUTOMATIC;
	if (!len || !strcmp(value, "0"))
		return 0;
	if (len < 5 || config_number(value, &number))
		return -EINVAL;
	cfg->plmn = MODEM_PLMN_MANUAL;
	cfg->plmn_3digit_mnc = len == 6;
	cfg->mcc = number / div;
	cfg->mnc = number % div;
	return 0;
}

/* the longest APN (3GPP TS 23.003) and credentials uqmid passes on */
static const uint8_t config_max_len[__CFG_MAX] = {
	[CFG_APN] = 100, [CFG_V6APN] = 100, [CFG_USERNAME] = 255, [CFG_PASSWORD] = 255,
};

/* the string options and their place in struct modem_config; pin after
 * pincode, so pin wins when both are given */
static const struct {
	uint8_t attr;
	uint8_t offset;
} config_strings[] = {
	{ CFG_APN, offsetof(struct modem_config, apn) },
	{ CFG_V6APN, offsetof(struct modem_config, v6apn) },
	{ CFG_PINCODE, offsetof(struct modem_config, pin) },
	{ CFG_PIN, offsetof(struct modem_config, pin) },
	{ CFG_PUK, offsetof(struct modem_config, puk) },
	{ CFG_USERNAME, offsetof(struct modem_config, username) },
	{ CFG_PASSWORD, offsetof(struct modem_config, password) },
};

static int modem_configure(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			   const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct blob_attr *tb[__CFG_MAX];
	struct modem_config cfg = modem->config;
	const struct modem_config *old = &modem->config;
	const char *profile_apn = modem_fsm_profile_apn(modem);
	bool profile_stale, had_apn = profile_apn && *profile_apn;
	unsigned int i;

	blobmsg_parse(modem_configure_policy, __CFG_MAX, tb, blob_data(msg), blob_len(msg));

	/* check everything before changing anything */
	if (tb[CFG_PDPTYPE] && config_pdp_type(blobmsg_get_string(tb[CFG_PDPTYPE]), &cfg.pdp_type))
		return UBUS_STATUS_INVALID_ARGUMENT;
	if (tb[CFG_MTU] && (blobmsg_get_u32(tb[CFG_MTU]) > 65535))
		return UBUS_STATUS_INVALID_ARGUMENT;
	for (i = 0; i < __CFG_MAX; i++)
		if (tb[i] && config_max_len[i] && strlen(blobmsg_get_string(tb[i])) > config_max_len[i])
			return UBUS_STATUS_INVALID_ARGUMENT;
	if (config_profile(tb[CFG_PROFILE], &cfg.profile) || config_profile(tb[CFG_V6PROFILE], &cfg.v6profile))
		return UBUS_STATUS_INVALID_ARGUMENT;
	if (tb[CFG_AUTH]) {
		/* the words of uqmi --auth-type; the index is the QmiWdsAuthentication */
		const char *auth = blobmsg_get_string(tb[CFG_AUTH]);
		int word = config_word("none\0pap\0chap\0both\0", auth, strlen(auth));

		cfg.auth_set = !!*auth;
		if (word < 0 && *auth)
			return UBUS_STATUS_INVALID_ARGUMENT;
		cfg.auth = word;
	}
	if (tb[CFG_MODES] && config_modes(blobmsg_get_string(tb[CFG_MODES]), &cfg.modes))
		return UBUS_STATUS_INVALID_ARGUMENT;
	if (tb[CFG_PLMN] && config_plmn(blobmsg_get_string(tb[CFG_PLMN]), &cfg))
		return UBUS_STATUS_INVALID_ARGUMENT;
	if (tb[CFG_TIMEOUT] && (cfg.timeout = blobmsg_get_u32(tb[CFG_TIMEOUT])) > 86400)
		return UBUS_STATUS_INVALID_ARGUMENT;

	/* what tx_wds_modify_profile writes, compared before the strings are
	 * replaced */
	profile_stale = cfg.pdp_type != old->pdp_type || cfg.profile != old->profile ||
			cfg.v6profile != old->v6profile || cfg.auth_set != old->auth_set ||
			(cfg.auth_set && cfg.auth != old->auth) ||
			(tb[CFG_ROAMING] && blobmsg_get_bool(tb[CFG_ROAMING]) != old->roaming) ||
			config_string_differs(old->apn, tb[CFG_APN]) ||
			config_string_differs(old->v6apn, tb[CFG_V6APN]) ||
			config_string_differs(old->username, tb[CFG_USERNAME]) ||
			config_string_differs(old->password, tb[CFG_PASSWORD]);

	for (i = 0; i < ARRAY_SIZE(config_strings); i++)
		config_set_string(modem, (char **)((char *)&cfg + config_strings[i].offset), tb[config_strings[i].attr]);

	if (tb[CFG_ROAMING])
		cfg.roaming = blobmsg_get_bool(tb[CFG_ROAMING]);
	if (tb[CFG_AUTOCONNECT])
		cfg.autoconnect = blobmsg_get_bool(tb[CFG_AUTOCONNECT]);
	if (tb[CFG_MTU])
		cfg.mtu = blobmsg_get_u32(tb[CFG_MTU]);
	modem->config = cfg;
	if (profile_stale) {
		modem->profile_stale = true;
		modem_fsm_forget_full_name(modem);
	}
	/* the profile had an APN and now has none: see attach_stale */
	profile_apn = modem_fsm_profile_apn(modem);
	if (had_apn && profile_apn && !*profile_apn)
		modem->attach_stale = true;

	if (uqmid_modem_configured(modem, (cfg.pin && (tb[CFG_PIN] || tb[CFG_PINCODE])) ||
					  (cfg.puk && tb[CFG_PUK])))
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

static int modem_up(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
		    const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);

	switch (uqmid_modem_up(modem)) {
	case 0:
		return UBUS_STATUS_OK;
	case -ENODEV:
		return UBUS_STATUS_CONNECTION_FAILED;
	case -EINVAL:
		return UBUS_STATUS_INVALID_ARGUMENT;
	default:
		return UBUS_STATUS_UNKNOWN_ERROR;
	}
}

static int modem_down(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
		      const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);

	if (uqmid_modem_down(modem))
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

static const char *sockaddr_str(const struct sockaddr_storage *ss, char *buf, size_t len)
{
	const void *addr;

	switch (ss->ss_family) {
	case AF_INET:
		addr = &((const struct sockaddr_in *)ss)->sin_addr;
		break;
	case AF_INET6:
		addr = &((const struct sockaddr_in6 *)ss)->sin6_addr;
		break;
	default:
		return NULL;
	}

	return inet_ntop(ss->ss_family, addr, buf, len);
}

/* a bearer counts as connected once its addresses arrived */
static bool bearer_connected(struct modem *modem, int idx)
{
	/* session_ready: every family got its first settings, so status
	 * never shows a session half read */
	return modem->fi->state == MODEM_ST_LIVE && modem->session_ready && modem->bearer[idx].up &&
	       modem->bearer[idx].addr.ss_family;
}

static void blob_add_bearer(struct blob_buf *blob, struct modem *modem, int idx, const char *name)
{
	struct modem_bearer *bearer = &modem->bearer[idx];
	char buf[INET6_ADDRSTRLEN];
	void *table, *array;
	uint32_t mtu = modem->config.mtu ? modem->config.mtu : bearer->mtu;

	table = blobmsg_open_table(blob, name);
	blobmsg_add_string(blob, "address", sockaddr_str(&bearer->addr, buf, sizeof(buf)));
	blobmsg_add_u32(blob, "prefix", bearer->prefix);
	if (sockaddr_str(&bearer->gateway, buf, sizeof(buf)))
		blobmsg_add_string(blob, "gateway", buf);
	array = blobmsg_open_array(blob, "dns");
	if (sockaddr_str(&bearer->dns1, buf, sizeof(buf)))
		blobmsg_add_string(blob, NULL, buf);
	if (sockaddr_str(&bearer->dns2, buf, sizeof(buf)))
		blobmsg_add_string(blob, NULL, buf);
	blobmsg_close_array(blob, array);
	if (mtu)
		blobmsg_add_u32(blob, "mtu", mtu);
	blobmsg_close_table(blob, table);
}

static int modem_status(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	bool v4 = bearer_connected(modem, MODEM_BEARER_IPV4);
	bool v6 = bearer_connected(modem, MODEM_BEARER_IPV6);
	char state[32];

	blob_buf_init(&b, 0);
	blobmsg_add_string(&b, "name", modem->name);
	blobmsg_add_string(&b, "state", uqmid_state_str(osmo_fsm_inst_state_name(modem->fi), state, sizeof(state)));
	blobmsg_add_u8(&b, "connected", v4 || v6);
	blobmsg_add_string(&b, "ifname", modem->wwan.dev ? modem->wwan.dev : "");
	blobmsg_add_string(&b, "data_format", "raw-ip");
	blobmsg_add_u32(&b, "mux_id", 0);
	blobmsg_add_u32(&b, "uptime", (v4 || v6) ? (uint32_t)(time(NULL) - modem->session_start) : 0);
	blobmsg_add_string(&b, "last_error", modem->last_error ? modem->last_error : "");
	blobmsg_add_u32(&b, "session", modem->session);
	if (v4)
		blob_add_bearer(&b, modem, MODEM_BEARER_IPV4, "ipv4");
	if (v6)
		blob_add_bearer(&b, modem, MODEM_BEARER_IPV6, "ipv6");

	ubus_send_reply(ctx, req, b.head);
	return UBUS_STATUS_OK;
}

static void modem_reregister_cb(void *data, int ret)
{
	struct ubus_request_data *req = data;
	int status;

	switch (ret) {
	case 0:
		status = UBUS_STATUS_OK;
		break;
	case QMI_ERROR_TIMEOUT:
		status = UBUS_STATUS_TIMEOUT;
		break;
	case QMI_ERROR_DEVICE_GONE:
		status = UBUS_STATUS_CONNECTION_FAILED;
		break;
	case QMI_PROTOCOL_ERROR_INVALID_QMI_COMMAND:
	case QMI_PROTOCOL_ERROR_NOT_SUPPORTED:
		status = UBUS_STATUS_NOT_SUPPORTED;
		break;
	default:
		status = UBUS_STATUS_UNKNOWN_ERROR;
		break;
	}
	ubus_complete_deferred_request(ubus_ctx, req, status);
	free(req);
}

/* reregister and renew: the modem's answer completes the call */
static int modem_new_connection(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
				int (*start)(struct modem *modem, uqmid_modem_reregister_cb cb, void *cb_data))
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct ubus_request_data *new_req = calloc(1, sizeof(*req));
	int ret;

	if (!new_req)
		return UBUS_STATUS_NO_MEMORY;

	/* on success the callback answers, maybe before this returns */
	ubus_defer_request(ctx, req, new_req);
	ret = start(modem, modem_reregister_cb, new_req);
	if (!ret)
		return UBUS_STATUS_OK;

	switch (ret) {
	case -ENODEV:
		ret = UBUS_STATUS_CONNECTION_FAILED;
		break;
	case -EINVAL:
		ret = UBUS_STATUS_INVALID_ARGUMENT;
		break;
	case -ENOENT:
	case -ENOTSUP:
		ret = UBUS_STATUS_NOT_SUPPORTED;
		break;
	default:
		ret = UBUS_STATUS_UNKNOWN_ERROR;
		break;
	}
	ubus_complete_deferred_request(ctx, new_req, ret);
	free(new_req);
	return UBUS_STATUS_OK;
}

static int modem_reregister(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			    const char *method, struct blob_attr *msg)
{
	return modem_new_connection(ctx, obj, req, uqmid_modem_reregister);
}

static int modem_renew(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
		       const char *method, struct blob_attr *msg)
{
	return modem_new_connection(ctx, obj, req, uqmid_modem_renew);
}

static void modem_get_opmode_cb(void *data, int opmode_err, int opmode)
{
	struct ubus_request_data *req = data;

	/* no answer from the modem: fail the call, see docs/ubus-api.md */
	if (opmode_err < 0) {
		int status;

		switch (opmode_err) {
		case QMI_ERROR_TIMEOUT:
			status = UBUS_STATUS_TIMEOUT;
			break;
		case QMI_ERROR_DEVICE_GONE:
			status = UBUS_STATUS_CONNECTION_FAILED;
			break;
		default:
			status = UBUS_STATUS_UNKNOWN_ERROR;
			break;
		}
		ubus_complete_deferred_request(ubus_ctx, req, status);
		free(req);
		return;
	}

	if (opmode_err) {
		blob_buf_init(&b, 0);
		blobmsg_add_u16(&b, "operror", opmode_err & 0xff);
	} else {
		blob_buf_init(&b, 0);
		blobmsg_add_u16(&b, "opmode", opmode & 0xff);
	}
	/* the string form comes with dms_get_operating_mode (uqmi parity) */
	ubus_send_reply(ubus_ctx, req, b.head);
	ubus_complete_deferred_request(ubus_ctx, req, 0);
	free(req);
}

static int modem_get_opmode(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			    const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct ubus_request_data *new_req = calloc(sizeof(*req), 1);
	if (!new_req)
		return UBUS_STATUS_NO_MEMORY;

	ubus_defer_request(ctx, req, new_req);
	/* on failure the callback has already answered the deferred request */
	uqmid_modem_get_opmode(modem, modem_get_opmode_cb, new_req);

	return UBUS_STATUS_OK;
}

static int modem_networkstatus(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			       const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	int ret;

	ret = uqmid_modem_networkstatus(modem);
	if (ret == -ENODEV)
		return UBUS_STATUS_CONNECTION_FAILED;
	if (ret == -ETIMEDOUT)
		return UBUS_STATUS_TIMEOUT;
	if (ret)
		return UBUS_STATUS_UNKNOWN_ERROR;

	return UBUS_STATUS_OK;
}

static void blob_add_addr(struct blob_buf *blob, const char *name, struct sockaddr *addr)
{
	struct sockaddr_in *v4 = (struct sockaddr_in *)addr;
	struct sockaddr_in6 *v6 = (struct sockaddr_in6 *)addr;
	char buf[INET6_ADDRSTRLEN];

	if (!addr) {
		blobmsg_add_string(blob, name, "");
		return;
	}

	switch (addr->sa_family) {
	case AF_INET:
		blobmsg_add_string(blob, name, inet_ntop(AF_INET, &v4->sin_addr, buf, sizeof(buf)));
		break;
	case AF_INET6:
		blobmsg_add_string(blob, name, inet_ntop(AF_INET6, &v6->sin6_addr, buf, sizeof(buf)));
		break;
	}
}

#define BLOBMSG_ADD_STR_CHECK(buffer, field, value) blobmsg_add_string(buffer, field, value ? value : "")

static int modem_dump_state(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			    const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct modem_bearer *v4, *v6, *dns;

	blob_buf_init(&b, 0);
	blobmsg_add_string(&b, "name", modem->name);
	blobmsg_add_string(&b, "device", modem->device);
	blobmsg_add_u32(&b, "state", modem->fi->state);
	blobmsg_add_string(&b, "state_name",  osmo_fsm_inst_state_name(modem->fi));
	BLOBMSG_ADD_STR_CHECK(&b, "manufactor", modem->manuf);
	BLOBMSG_ADD_STR_CHECK(&b, "model", modem->model);
	BLOBMSG_ADD_STR_CHECK(&b, "rev", modem->rev);
	BLOBMSG_ADD_STR_CHECK(&b, "imei", modem->imei);
	BLOBMSG_ADD_STR_CHECK(&b, "imeisv", modem->imeisv);
	BLOBMSG_ADD_STR_CHECK(&b, "meid", modem->meid);
	BLOBMSG_ADD_STR_CHECK(&b, "imsi", modem->imsi);
	BLOBMSG_ADD_STR_CHECK(&b, "iccid", modem->iccid);
	/* session state */
	BLOBMSG_ADD_STR_CHECK(&b, "config_apn", modem->config.apn);
	blobmsg_add_u8(&b, "roaming", modem->config.roaming);
	v4 = &modem->bearer[MODEM_BEARER_IPV4];
	v6 = &modem->bearer[MODEM_BEARER_IPV6];
	dns = v4->dns1.ss_family ? v4 : v6;
	if (v4->addr.ss_family) {
		struct sockaddr_in mask = {
			.sin_family = AF_INET,
			.sin_addr.s_addr = htonl(v4->prefix ? ~0U << (32 - v4->prefix) : 0),
		};
		blob_add_addr(&b, "ipv4_addr", (struct sockaddr *)&v4->addr);
		blob_add_addr(&b, "ipv4_netmask", (struct sockaddr *)&mask);
		blob_add_addr(&b, "ipv4_gateway", (struct sockaddr *)&v4->gateway);
	}
	blob_add_addr(&b, "ipv6", (struct sockaddr *)&v6->addr);
	blob_add_addr(&b, "dns1", (struct sockaddr *)&dns->dns1);
	blob_add_addr(&b, "dns2", (struct sockaddr *)&dns->dns2);
	/* sim */
	/* sim_state_name below is the readable form */
	blobmsg_add_u16(&b, "sim_state", modem->sim.state);
	blobmsg_add_string(&b, "sim_state_name",  osmo_fsm_inst_state_name(modem->sim.fi));
	blobmsg_add_u8(&b, "sim_use_upin", modem->sim.use_upin);
	blobmsg_add_u16(&b, "sim_pin_retries", modem->sim.pin_retries & 0xff);
	blobmsg_add_u16(&b, "sim_puk_retries", modem->sim.puk_retries & 0xff);

	ubus_send_reply(ubus_ctx, req, b.head);
	return UBUS_STATUS_OK;
}

static struct ubus_method modem_instance_object_methods[] = {
	UBUS_METHOD("configure", modem_configure, modem_configure_policy),
	UBUS_METHOD_NOARG("up", modem_up),
	UBUS_METHOD_NOARG("down", modem_down),
	UBUS_METHOD_NOARG("reregister", modem_reregister),
	UBUS_METHOD_NOARG("renew", modem_renew),
	UBUS_METHOD_NOARG("status", modem_status),
	UBUS_METHOD_NOARG("remove", modem_remove),
	UBUS_METHOD_NOARG("opmode", modem_get_opmode),
	UBUS_METHOD_NOARG("networkstatus", modem_networkstatus),
	UBUS_METHOD_NOARG("dump", modem_dump_state),
	UBUS_METHOD("request", uqmid_request_handler, uqmid_request_policy),

	UBUS_METHOD("subscribe_indications", uqmid_events_subscribe, uqmid_events_policy),
	UBUS_METHOD("unsubscribe_indications", uqmid_events_unsubscribe, uqmid_events_policy),
	//	{ .name = "serving_system", .handler = modem_get_serving_system},
};

static struct ubus_object_type modem_instance_object_type =
	UBUS_OBJECT_TYPE("uqmid_modem_instance", modem_instance_object_methods);

/* the methods above plus the uqmi commands (cmd.c) */
static struct ubus_method *modem_methods;
static int n_modem_methods;

static int uqmid_ubus_modem_methods_init(void)
{
	const struct ubus_method *cmds;
	int n_cmds, ret;

	if (modem_methods)
		return 0;

	ret = uqmid_cmd_init();
	if (ret)
		return ret;

	n_cmds = uqmid_cmd_methods(&cmds);
	n_modem_methods = ARRAY_SIZE(modem_instance_object_methods) + n_cmds;
	modem_methods = calloc(n_modem_methods, sizeof(*modem_methods));
	if (!modem_methods)
		return -ENOMEM;

	memcpy(modem_methods, modem_instance_object_methods, sizeof(modem_instance_object_methods));
	memcpy(modem_methods + ARRAY_SIZE(modem_instance_object_methods), cmds, n_cmds * sizeof(*cmds));
	modem_instance_object_type.methods = modem_methods;
	modem_instance_object_type.n_methods = n_modem_methods;

	return 0;
}

/* uqmid.modem.* is a namespace only; each modem has its own object */
static struct ubus_method modem_object_methods[] = {};

static struct ubus_object_type modem_object_type = UBUS_OBJECT_TYPE("uqmid_modem", modem_object_methods);

/* empty uqmid.modem object, only used as paraent */
static struct ubus_object modem_object = {
	.name = "uqmid.modem",
	.type = &modem_object_type,
	.methods = modem_object_methods,
	.n_methods = 0,
};

/** called by modem.c to create the ubus object for a modem */
int uqmid_ubus_modem_add(struct modem *modem)
{
	struct ubus_object *obj = &modem->ubus;
	int ret = 0;

	obj->name = talloc_asprintf(modem, "%s.modem.%s", main_object.name, modem->name);
	obj->type = &modem_instance_object_type;
	obj->methods = modem_methods;
	obj->n_methods = n_modem_methods;
	if ((ret = ubus_add_object(ubus_ctx, &modem->ubus))) {
		LOG_ERROR("failed to publish ubus object for modem '%s' (ret = %d).\n", modem->name, ret);
		talloc_free((void *)obj->name);
		obj->name = NULL;
		return ret;
	}

	return ret;
}

int uqmid_ubus_init(const char *path)
{
	int ret;

	ret = uqmid_ubus_modem_methods_init();
	if (ret)
		return ret;

	ubus_path = path;
	ubus_ctx = ubus_connect(path);
	if (!ubus_ctx)
		return -EIO;

	LOG_DEBUG("connected as %08x\n", ubus_ctx->local_id);
	ubus_ctx->connection_lost = uqmid_ubus_connection_lost;
	uqmid_ubus_add_fd();

	ret = uqmid_add_object(&main_object);
	if ((ret = uqmid_add_object(&modem_object))) {
		fprintf(stderr, "Failed to add modem object %d", ret);
		return ret;
	}

	return 0;
}
