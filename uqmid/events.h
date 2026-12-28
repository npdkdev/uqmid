/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * uqmid: ubus events from modem indications and the subscriptions to them
 * (docs/ubus-api.md, "Events" and "subscribe_indications")
 */
#ifndef __UQMID_EVENTS_H
#define __UQMID_EVENTS_H

#include <libubox/blobmsg.h>

#include "uqmid.h"

struct modem;
struct qmi_service;
struct qmi_msg;
struct ubus_context;
struct ubus_object;
struct ubus_request_data;

enum {
	EVENTS_ARG_EVENT,
	EVENTS_ARG_THRESHOLDS,
	EVENTS_ARG_RSRP_THRESHOLDS,
	EVENTS_ARG_SNR_THRESHOLDS,
	__EVENTS_ARG_MAX,
};

extern const struct blobmsg_policy uqmid_events_policy[__EVENTS_ARG_MAX];

int uqmid_events_subscribe(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			   const char *method, struct blob_attr *msg);
int uqmid_events_unsubscribe(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			     const char *method, struct blob_attr *msg);

/* the modem starts its network search: ask for the NAS indications on nas
 * (cb gets the answer of "register indications") and set the subscriptions
 * up again on the current clients */
void uqmid_events_modem_ready(struct modem *modem, struct qmi_service *nas, request_cb cb);

/* send the serving_system event for a NAS serving system indication;
 * returns its registration state, -1 if it has none */
int uqmid_events_serving_system(struct modem *modem, struct qmi_msg *msg, uint8_t *ps_attach);

#endif /* __UQMID_EVENTS_H */
