/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * uqmid: ubus events from modem indications and the subscriptions to them
 * (docs/ubus-api.md, "Events" and "subscribe_indications").
 *
 * serving_system is always on: its NAS indication is asked for when the
 * modem starts its network search. signal and sms_new are counted per
 * subscribe call and per modem; their indications are on while the count is
 * above 0. The counts live here, keyed by the modem, and outlive the QMI
 * clients: uqmid_events_modem_ready() sets them up again on new clients.
 *
 * The fields of serving_system and signal are what uqmi prints for
 * --get-serving-system and --get-signal-info: the indication goes through
 * uqmi's own handler, which writes to uqmi's status buffer. That buffer is
 * swapped for ours meanwhile, so a uqmi run that waits for an answer keeps
 * what it has.
 */

#include <stdlib.h>
#include <string.h>

#include <libubus.h>
#include <talloc.h>

#include "qmi-message.h"
#include "qmi-errors.h"
#include "qmi-enums-nas.h"

#include "uqmid.h"
#include "logging.h"
#include "modem.h"
#include "services.h"
#include "ubus.h"
#include "cmd_table.h"
#include "events.h"

#define QMI_NAS_CONFIG_SIGNAL_INFO 0x0050
#define QMI_NAS_IND_SIGNAL_INFO 0x0051
#define QMI_WMS_IND_EVENT_REPORT 0x0001

#define MAX_THRESHOLDS 16

/* uqmi/commands.c: where uqmi's handlers print */
extern struct blob_buf status;

enum {
	SUB_SIGNAL,
	SUB_SMS_NEW,
	__SUB_MAX,
};

/* the threshold kinds of a signal subscription: the ubus argument, the TLV
 * of "config signal info", its element size, the range in the argument's
 * unit, and the factor to the TLV's unit (SNR goes in 0.1 dB) */
enum {
	KIND_RSSI,
	KIND_RSRP,
	KIND_SNR,
	__KIND_MAX,
};

static const struct {
	int arg;
	uint8_t tlv;
	uint8_t size;
	int16_t min, max;
	int16_t scale;
} kinds[__KIND_MAX] = {
	[KIND_RSSI] = { EVENTS_ARG_THRESHOLDS, 0x10, 1, -128, 127, 1 },
	[KIND_RSRP] = { EVENTS_ARG_RSRP_THRESHOLDS, 0x16, 2, -140, -44, 1 },
	[KIND_SNR] = { EVENTS_ARG_SNR_THRESHOLDS, 0x13, 2, -20, 30, 10 },
};

/* one subscribe call */
struct events_sub {
	struct list_head list;
	uint8_t event;
	uint8_t n[__KIND_MAX];
	int16_t thresholds[__KIND_MAX][MAX_THRESHOLDS];
};

struct events_modem {
	struct list_head list;
	struct modem *modem;
	struct list_head subs;
	unsigned int count[__SUB_MAX];
};

static LIST_HEAD(modems);

static struct blob_buf evb;

const struct blobmsg_policy uqmid_events_policy[__EVENTS_ARG_MAX] = {
	[EVENTS_ARG_EVENT] = { .name = "event", .type = BLOBMSG_TYPE_STRING },
	[EVENTS_ARG_THRESHOLDS] = { .name = "thresholds", .type = BLOBMSG_TYPE_ARRAY },
	[EVENTS_ARG_RSRP_THRESHOLDS] = { .name = "rsrp_thresholds", .type = BLOBMSG_TYPE_ARRAY },
	[EVENTS_ARG_SNR_THRESHOLDS] = { .name = "snr_thresholds", .type = BLOBMSG_TYPE_ARRAY },
};

/* the event names of docs/ubus-api.md: the subscriptions first, then the
 * ones that need no subscription (nmea follows loc_start and loc_stop) */
static const char * const names[] = {
	[SUB_SIGNAL] = "signal",
	[SUB_SMS_NEW] = "sms_new",
	"state", "sim", "serving_system", "packet_service", "address",
	"nmea",
};

static struct events_modem *events_find(struct modem *modem, bool create);

/* the TLV type of msg with at least len bytes, else NULL; the generated
 * parsers of these messages would cost 3 KB for a few bytes */
static uint8_t *find_tlv(struct qmi_msg *msg, uint8_t type, unsigned int len)
{
	unsigned int buflen = le16_to_cpu(msg->svc.tlv_len);
	void *buf = msg->svc.tlv;
	struct tlv *tlv;

	while ((tlv = tlv_get_next(&buf, &buflen)) != NULL)
		if (tlv->type == type && le16_to_cpu(tlv->len) >= len)
			return tlv->data;
	return NULL;
}

/* --- sending the events ---------------------------------------------- */

/* the index of a uqmi command in the engine's table, by its long option */
static int cmd_index(const char *option)
{
	int i;

	for (i = 0; i < uqmi_cmd_count(); i++)
		if (!strcmp(uqmi_cmd_get(i)->option, option))
			return i;
	return -1;
}

/* send event with what uqmi prints for the command <option> given msg as
 * its answer: the members of a table, anything else as "value" */
static void event_from_uqmi(struct modem *modem, const char *event, const char *option, struct qmi_msg *msg)
{
	struct blob_buf saved = status;
	struct blob_attr *out;
	int idx = cmd_index(option);

	if (idx < 0)
		return;

	memset(&status, 0, sizeof(status));
	blob_buf_init(&status, 0);
	qmi_overflow_take();
	uqmi_cmd_answer(idx, msg);
	out = uqmi_cmd_status();

	blob_buf_init(&evb, 0);
	if (out && blobmsg_type(out) != BLOBMSG_TYPE_TABLE)
		blobmsg_add_field(&evb, blobmsg_type(out), "value", blobmsg_data(out), blobmsg_data_len(out));
	if (qmi_overflow_take()) {
		modem_log(modem, LOGL_ERROR, "Indication for %s too large", event);
	} else if (out && blobmsg_data_len(out)) {
		/* an empty table (no fields at all) sends nothing */
		uqmid_ubus_modem_event(modem, event, blobmsg_type(out) == BLOBMSG_TYPE_TABLE ? out : evb.head);
	}

	blob_buf_free(&status);
	status = saved;
}

/* The serving system indication has the TLVs of the "get serving system"
 * answer up to 0x18; from 0x19 on the numbers differ. uqmi prints 0x01,
 * 0x10 and 0x12: pass on what is below 0x19. Returns the registration state
 * (the first byte of TLV 0x01), -1 without it; ps_attach gets the packet
 * switched attach state (its third byte), 0 (unknown) without it. */
int uqmid_events_serving_system(struct modem *modem, struct qmi_msg *msg, uint8_t *ps_attach)
{
	unsigned int len = le16_to_cpu(msg->svc.tlv_len);
	unsigned int hdr = offsetof(struct qmi_msg, svc.tlv);
	void *buf = msg->svc.tlv;
	struct qmi_msg *copy;
	struct tlv *tlv;
	uint16_t out = 0;
	uint8_t *state = find_tlv(msg, 0x01, 1);
	uint8_t *attach = find_tlv(msg, 0x01, 3);

	*ps_attach = attach ? attach[2] : QMI_NAS_ATTACH_STATE_UNKNOWN;
	copy = talloc_size(NULL, hdr + len);
	if (copy) {
		memcpy(copy, msg, hdr);
		while ((tlv = tlv_get_next(&buf, &len)) != NULL) {
			unsigned int n = sizeof(*tlv) + le16_to_cpu(tlv->len);

			if (tlv->type >= 0x19)
				continue;
			memcpy((uint8_t *) copy->svc.tlv + out, tlv, n);
			out += n;
		}
		copy->svc.tlv_len = cpu_to_le16(out);

		event_from_uqmi(modem, "serving_system", "get-serving-system", copy);
		talloc_free(copy);
	}

	return state ? *state : -1;
}

/* the signal info indication has the TLVs of the "get signal info" answer */
static void signal_ind_cb(struct qmi_service *service, struct qmi_msg *msg, void *data)
{
	event_from_uqmi(data, "signal", "get-signal-info", msg);
}

/* WMS event report: TLV 0x10, MT message: storage type u8, index u32 */
static void sms_ind_cb(struct qmi_service *service, struct qmi_msg *msg, void *data)
{
	uint8_t *mt = find_tlv(msg, 0x10, 5);
	uint32_t index;

	if (!mt)
		return;

	memcpy(&index, mt + 1, 4);
	blob_buf_init(&evb, 0);
	blobmsg_add_string(&evb, "storage", mt[0] == QMI_WMS_STORAGE_TYPE_UIM ? "sim" :
			   mt[0] == QMI_WMS_STORAGE_TYPE_NV ? "me" : "unknown");
	blobmsg_add_u32(&evb, "index", le32_to_cpu(index));
	uqmid_ubus_modem_event(data, "sms_new", evb.head);
}

/* --- turning the indications on and off ------------------------------ */

static void request_answer_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;

	if (req->ret)
		modem_log(modem, LOGL_INFO, "Service %d: indication request 0x%04x failed: %d/%s", service->service,
			  le16_to_cpu(req->msg->svc.message), req->ret, uqmid_error_str(req->ret));
}

static int send_request(struct modem *modem, struct qmi_service *service, struct qmi_msg *msg, request_cb cb)
{
	struct qmi_request *req;

	if (!msg)
		return -1;
	req = talloc_zero(service, struct qmi_request);
	if (!req) {
		talloc_free(msg);
		return -1;
	}
	talloc_steal(req, msg);
	req->msg = msg;
	req->cb = cb;
	req->cb_data = modem;
	return uqmi_service_send_msg(service, req);
}

static struct qmi_msg *new_msg(struct qmi_service *service)
{
	return talloc_zero_size(service, 256);
}

/* serving system on, signal info as subscribed, system info and
 * subscription info off: nothing reads them */
static void nas_register(struct modem *modem, struct qmi_service *nas, bool signal, request_cb cb)
{
	struct qmi_nas_register_indications_request ind = {};
	struct qmi_msg *msg = new_msg(nas);

	qmi_set(&ind, serving_system_events, true);
	qmi_set(&ind, signal_info, signal);
	qmi_set(&ind, system_info, false);
	qmi_set(&ind, subscription_info, false);
	if (msg)
		qmi_set_nas_register_indications_request(msg, &ind);
	send_request(modem, nas, msg, cb);

	uqmi_service_remove_indication(nas, QMI_NAS_IND_SIGNAL_INFO, signal_ind_cb, modem);
	if (signal)
		uqmi_service_register_indication(nas, QMI_NAS_IND_SIGNAL_INFO, signal_ind_cb, modem);
}

/* the union of the thresholds of one kind over every signal
 * subscription, sorted; MAX_THRESHOLDS + 1 when it would not fit */
static unsigned int thresholds_union(struct events_modem *em, int kind, int16_t *out)
{
	struct events_sub *sub;
	unsigned int n = 0, i, j;

	list_for_each_entry(sub, &em->subs, list) {
		if (sub->event != SUB_SIGNAL)
			continue;
		for (i = 0; i < sub->n[kind]; i++) {
			int16_t v = sub->thresholds[kind][i];

			for (j = 0; j < n && out[j] < v; j++)
				;
			if (j < n && out[j] == v)
				continue;
			if (n == MAX_THRESHOLDS)
				return MAX_THRESHOLDS + 1;
			memmove(out + j + 1, out + j, (n - j) * sizeof(*out));
			out[j] = v;
			n++;
		}
	}

	return n;
}

static bool unions_fit(struct events_modem *em)
{
	int16_t tmp[MAX_THRESHOLDS + 1];
	int k;

	for (k = 0; k < __KIND_MAX; k++)
		if (thresholds_union(em, k, tmp) > MAX_THRESHOLDS)
			return false;
	return true;
}

/* "config signal info" with the thresholds of each kind that has any (a
 * TLV per kind: count u8, then the values, little endian), built by hand:
 * the generated encoder takes 1 KB */
static void nas_thresholds(struct modem *modem, struct qmi_service *nas, struct events_modem *em)
{
	uint8_t tlv[1 + MAX_THRESHOLDS * 2];
	int16_t values[MAX_THRESHOLDS + 1];
	struct qmi_msg *msg = NULL;
	unsigned int n, i;
	int k;

	for (k = 0; k < __KIND_MAX; k++) {
		n = thresholds_union(em, k, values);
		if (!n || n > MAX_THRESHOLDS)
			continue;
		if (!msg) {
			msg = new_msg(nas);
			if (!msg)
				return;
			qmi_init_request_message(msg, QMI_SERVICE_NAS);
			msg->svc.message = cpu_to_le16(QMI_NAS_CONFIG_SIGNAL_INFO);
		}
		tlv[0] = n;
		for (i = 0; i < n; i++) {
			int16_t v = values[i] * kinds[k].scale;

			if (kinds[k].size == 1) {
				tlv[1 + i] = (uint8_t) (int8_t) v;
			} else {
				tlv[1 + 2 * i] = (uint16_t) v & 0xff;
				tlv[2 + 2 * i] = (uint16_t) v >> 8;
			}
		}
		tlv_new(msg, kinds[k].tlv, 1 + n * kinds[k].size, tlv);
	}
	if (msg)
		send_request(modem, nas, msg, request_answer_cb);
}

static void wms_report(struct modem *modem, struct events_modem *em)
{
	struct qmi_wms_set_event_report_request report = {};
	bool on = em->count[SUB_SMS_NEW] > 0;
	struct qmi_service *wms = uqmi_service_find_or_init(modem->qmi, QMI_SERVICE_WMS);
	struct qmi_msg *msg;

	if (!wms)
		return;

	msg = new_msg(wms);
	report.set.new_mt_message_indicator = 1;
	report.data.new_mt_message_indicator.report = on;
	if (msg)
		qmi_set_wms_set_event_report_request(msg, &report);
	send_request(modem, wms, msg, request_answer_cb);

	uqmi_service_remove_indication(wms, QMI_WMS_IND_EVENT_REPORT, sms_ind_cb, modem);
	if (on)
		uqmi_service_register_indication(wms, QMI_WMS_IND_EVENT_REPORT, sms_ind_cb, modem);
}

void uqmid_events_modem_ready(struct modem *modem, struct qmi_service *nas, request_cb cb)
{
	struct events_modem *em = events_find(modem, false);
	bool signal = em && em->count[SUB_SIGNAL];

	nas_register(modem, nas, signal, cb);
	if (signal)
		nas_thresholds(modem, nas, em);
	if (em && em->count[SUB_SMS_NEW])
		wms_report(modem, em);
}

/* a count went from 0 to 1 or back, or the thresholds changed: tell the
 * modem now if it can hear it; else uqmid_events_modem_ready() does */
static void apply(struct modem *modem, struct events_modem *em, int event, bool switched)
{
	struct qmi_service *nas;

	if (uqmid_modem_reachable(modem))
		return;

	if (event == SUB_SMS_NEW) {
		if (switched)
			wms_report(modem, em);
		return;
	}

	nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);
	if (!nas)
		return;
	if (switched)
		nas_register(modem, nas, em->count[SUB_SIGNAL] > 0, request_answer_cb);
	if (em->count[SUB_SIGNAL])
		nas_thresholds(modem, nas, em);
}

/* --- the subscriptions ----------------------------------------------- */

static int events_modem_destructor(struct events_modem *em)
{
	list_del(&em->list);
	return 0;
}

static struct events_modem *events_find(struct modem *modem, bool create)
{
	struct events_modem *em;

	list_for_each_entry(em, &modems, list)
		if (em->modem == modem)
			return em;
	if (!create)
		return NULL;

	em = talloc_zero(modem, struct events_modem);
	if (!em)
		return NULL;
	em->modem = modem;
	INIT_LIST_HEAD(&em->subs);
	list_add(&em->list, &modems);
	talloc_set_destructor(em, events_modem_destructor);
	return em;
}

static int reply_error(struct ubus_context *ctx, struct ubus_request_data *req, int ret, const char *text)
{
	blob_buf_init(&evb, 0);
	blobmsg_add_string(&evb, "error", text);
	ubus_send_reply(ctx, req, evb.head);
	return ret;
}

/* parse the arguments into sub; returns the event index or < 0 */
static int parse_args(struct ubus_context *ctx, struct ubus_request_data *req, struct blob_attr *msg,
		      struct events_sub *sub, bool *has_thresholds)
{
	struct blob_attr *tb[__EVENTS_ARG_MAX], *cur;
	unsigned int i;
	size_t rem;
	int k;

	blobmsg_parse(uqmid_events_policy, __EVENTS_ARG_MAX, tb, blob_data(msg), blob_len(msg));

	for (i = 0; tb[EVENTS_ARG_EVENT] && i < ARRAY_SIZE(names); i++)
		if (!strcmp(names[i], blobmsg_get_string(tb[EVENTS_ARG_EVENT])))
			break;
	if (!tb[EVENTS_ARG_EVENT] || i == ARRAY_SIZE(names))
		return reply_error(ctx, req, -UBUS_STATUS_INVALID_ARGUMENT, "Unknown event");

	sub->event = i;
	*has_thresholds = false;
	for (k = 0; k < __KIND_MAX; k++) {
		int16_t *sorted = sub->thresholds[k];

		if (!tb[kinds[k].arg])
			continue;
		if (i != SUB_SIGNAL)
			goto invalid;
		*has_thresholds = true;

		/* sorted, without repeats, so equal lists compare equal */
		blobmsg_for_each_attr(cur, tb[kinds[k].arg], rem) {
			int32_t v;
			unsigned int j;

			if (blobmsg_type(cur) != BLOBMSG_TYPE_INT32)
				goto invalid;
			v = (int32_t) blobmsg_get_u32(cur);
			if (v < kinds[k].min || v > kinds[k].max || sub->n[k] == MAX_THRESHOLDS)
				goto invalid;
			for (j = 0; j < sub->n[k] && sorted[j] < v; j++)
				;
			if (j < sub->n[k] && sorted[j] == v)
				continue;
			memmove(sorted + j + 1, sorted + j, (sub->n[k] - j) * sizeof(*sorted));
			sorted[j] = v;
			sub->n[k]++;
		}
	}
	return i;

invalid:
	return reply_error(ctx, req, -UBUS_STATUS_INVALID_ARGUMENT, "Invalid argument");
}

int uqmid_events_subscribe(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			   const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct events_sub tmp = {}, *sub;
	struct events_modem *em;
	bool has_thresholds;
	int event = parse_args(ctx, req, msg, &tmp, &has_thresholds);

	if (event < 0)
		return -event;
	/* always sent */
	if (event >= __SUB_MAX)
		return UBUS_STATUS_OK;

	em = events_find(modem, true);
	sub = em ? talloc_memdup(em, &tmp, sizeof(tmp)) : NULL;
	if (!sub)
		return UBUS_STATUS_UNKNOWN_ERROR;
	list_add(&sub->list, &em->subs);
	if (event == SUB_SIGNAL && !unions_fit(em)) {
		list_del(&sub->list);
		talloc_free(sub);
		return reply_error(ctx, req, UBUS_STATUS_INVALID_ARGUMENT, "Invalid argument");
	}

	em->count[event]++;
	apply(modem, em, event, em->count[event] == 1);
	return UBUS_STATUS_OK;
}

int uqmid_events_unsubscribe(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			     const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct events_sub tmp = {}, *sub;
	struct events_modem *em;
	bool has_thresholds;
	int event = parse_args(ctx, req, msg, &tmp, &has_thresholds);

	if (event < 0)
		return -event;
	if (event >= __SUB_MAX)
		return UBUS_STATUS_OK;

	em = events_find(modem, false);
	if (em) {
		/* the latest first: subscriptions are added at the head */
		list_for_each_entry(sub, &em->subs, list) {
			if (sub->event != event)
				continue;
			if (has_thresholds && (memcmp(sub->n, tmp.n, sizeof(tmp.n)) ||
					       memcmp(sub->thresholds, tmp.thresholds, sizeof(tmp.thresholds))))
				continue;

			list_del(&sub->list);
			talloc_free(sub);
			em->count[event]--;
			apply(modem, em, event, !em->count[event]);
			return UBUS_STATUS_OK;
		}
	}

	return reply_error(ctx, req, UBUS_STATUS_INVALID_ARGUMENT, "Not subscribed");
}
