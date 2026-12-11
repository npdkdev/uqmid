/*
 * uqmid -- tiny QMI support implementation
 *
 * The raw request method (docs/ubus-api.md, "request"): one QMI message,
 * given as service, message id and TLVs in hex, on uqmid's client of the
 * service; the answer's TLVs come back in hex.
 *
 * A call is a job of the command engine (uqmid/cmd.c): it waits in the
 * queue of uqmi runs, so it never goes out in the middle of one.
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

#include <errno.h>
#include <string.h>

#include <talloc.h>
#include <libubox/blobmsg.h>
#include <libubox/uloop.h>
#include <libubox/utils.h>
#include <libubus.h>

#include "qmi-message.h"

#include "uqmid.h"
#include "modem.h"
#include "services.h"
#include "ubus.h"

#include "cmd.h"
#include "request.h"

/* docs/ubus-api.md, Conventions */
#define REQ_TIMEOUT_MS 5000
#define REQ_MAX_TIMEOUT_MS 120000
/* the whole message, as a per-command method's (UQMI_CMD_MSG_LEN) */
#define REQ_MSG_LEN 4096
/* marker, QMUX header, then the SDU header of CTL or of a service */
#define REQ_HDR_CTL (1 + 5 + 6)
#define REQ_HDR_SVC (1 + 5 + 7)

#define REQ_ID(service, message) ((service) << 16 | (message))

/* messages that would change the state of uqmid's client of the service,
 * or the indications it gets; "reset" (0x0000) of every service too */
static const uint32_t req_client_state[] = {
	REQ_ID(QMI_SERVICE_WDS, 0x0001),	/* set event report */
	REQ_ID(QMI_SERVICE_WDS, 0x0003),	/* indication register */
	REQ_ID(QMI_SERVICE_WDS, 0x004d),	/* set IP family */
	REQ_ID(QMI_SERVICE_WDS, 0x00a2),	/* bind mux data port */
	REQ_ID(QMI_SERVICE_DMS, 0x0001),	/* set event report */
	REQ_ID(QMI_SERVICE_NAS, 0x0002),	/* set event report */
	REQ_ID(QMI_SERVICE_NAS, 0x0003),	/* register indications */
	REQ_ID(QMI_SERVICE_WMS, 0x0001),	/* set event report */
	REQ_ID(QMI_SERVICE_UIM, 0x002e),	/* register events */
};

/* the texts of the refused uqmi commands (docs/ubus-api.md); literals, so
 * that the linker keeps one copy with cmd_table.c's */
#define REQ_REFUSED_CTL "Refused by uqmid: client ids are managed by uqmid"
#define REQ_REFUSED_WDS "Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown or " \
	"'ubus call uqmid.modem.<name> up|down'"
#define REQ_REFUSED_CLIENT "Refused by uqmid: the message would change the state of uqmid's client"

struct req_guard;

struct req_call {
	struct uqmid_cmd_job job;
	struct ubus_request_data ureq;
	unsigned int timeout_ms;
	struct qmi_msg *msg;
	/* the request in flight, NULL otherwise */
	struct req_guard *guard;
	/* the request went away without an answer */
	struct uloop_timeout gone;
};

/* a child of the request in flight: tells the call when the request is
 * freed without an answer (its service or the modem went away) */
struct req_guard {
	struct req_call *call;
};

static struct blob_buf b;

static void req_reply_error(struct ubus_request_data *req, const char *text)
{
	blob_buf_init(&b, 0);
	blobmsg_add_string(&b, "error", text);
	ubus_send_reply(ubus_ctx, req, b.head);
}

/* end a deferred call */
static void req_finish(struct req_call *call, int status, const char *text)
{
	if (text)
		req_reply_error(&call->ureq, text);
	ubus_complete_deferred_request(ubus_ctx, &call->ureq, status);
	uqmid_cmd_job_done(&call->job);
	talloc_free(call);
}

static void req_finish_qmi_error(struct req_call *call, int ret)
{
	switch (ret) {
	case QMI_ERROR_TIMEOUT:
		req_finish(call, UBUS_STATUS_TIMEOUT, uqmid_error_str(ret));
		break;
	case QMI_ERROR_DEVICE_GONE:
		req_finish(call, UBUS_STATUS_CONNECTION_FAILED, uqmid_error_str(ret));
		break;
	default:
		req_finish(call, UBUS_STATUS_UNKNOWN_ERROR, uqmid_error_str(ret));
		break;
	}
}

static void req_add_hex(const char *name, const uint8_t *data, unsigned int len)
{
	static const char digits[] = "0123456789abcdef";
	char *str = blobmsg_alloc_string_buffer(&b, name, 2 * len + 1);
	unsigned int i;

	if (!str)
		return;
	for (i = 0; i < len; i++) {
		str[2 * i] = digits[data[i] >> 4];
		str[2 * i + 1] = digits[data[i] & 0xf];
	}
	str[2 * len] = 0;
	blobmsg_add_string_buffer(&b);
}

/* the answer: result and error of the result TLV, then every TLV */
static void req_reply_answer(struct req_call *call, struct qmi_msg *msg)
{
	void *tlv_buf, *buf, *list, *entry;
	unsigned int len, rem;
	struct tlv *tlv;
	int tlv_len;

	blob_buf_init(&b, 0);

	tlv_buf = qmi_msg_get_tlv_buf(msg, &tlv_len);
	len = tlv_len > 0 ? tlv_len : 0;

	buf = tlv_buf;
	rem = len;
	while ((tlv = tlv_get_next(&buf, &rem)) != NULL) {
		if (tlv->type != 2 || tlv_data_len(tlv) != 4)
			continue;
		blobmsg_add_u32(&b, "result", tlv->data[0] | tlv->data[1] << 8);
		blobmsg_add_u32(&b, "error", tlv->data[2] | tlv->data[3] << 8);
		break;
	}

	list = blobmsg_open_array(&b, "tlvs");
	buf = tlv_buf;
	rem = len;
	while ((tlv = tlv_get_next(&buf, &rem)) != NULL) {
		entry = blobmsg_open_table(&b, NULL);
		blobmsg_add_u32(&b, "type", tlv->type);
		req_add_hex("value", tlv->data, tlv_data_len(tlv));
		blobmsg_close_table(&b, entry);
	}
	blobmsg_close_array(&b, list);

	ubus_send_reply(ubus_ctx, &call->ureq, b.head);
	req_finish(call, UBUS_STATUS_OK, NULL);
}

static void req_answer(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct req_guard *guard = req->cb_data;
	struct req_call *call = guard->call;
	int ret = req->ret;

	if (!call)
		return;
	guard->call = NULL;
	call->guard = NULL;

	/* an answer, a QMI error in its result TLV included */
	if (msg) {
		req_reply_answer(call, msg);
		return;
	}

	if (!ret)
		ret = QMI_ERROR_DEVICE_GONE;
	/* never sent: no client id for the service */
	if (ret != QMI_ERROR_TIMEOUT && ret != QMI_ERROR_DEVICE_GONE && !req->tid) {
		req_finish(call, UBUS_STATUS_UNKNOWN_ERROR, "Failed to connect to service");
		return;
	}
	req_finish_qmi_error(call, ret);
}

static void req_gone_cb(struct uloop_timeout *t)
{
	struct req_call *call = container_of(t, struct req_call, gone);

	req_finish_qmi_error(call, QMI_ERROR_DEVICE_GONE);
}

static int req_guard_destructor(struct req_guard *guard)
{
	struct req_call *call = guard->call;

	if (call) {
		call->guard = NULL;
		uloop_timeout_set(&call->gone, 0);
	}
	return 0;
}

static int req_call_destructor(struct req_call *call)
{
	uloop_timeout_cancel(&call->gone);
	if (call->guard)
		call->guard->call = NULL;
	return 0;
}

/* the call's turn in the queue */
static void req_start(struct uqmid_cmd_job *job)
{
	struct req_call *call = container_of(job, struct req_call, job);
	struct modem *modem = job->modem;
	struct qmi_service *service;
	struct qmi_request *req;
	struct req_guard *guard;
	int service_id = call->msg->qmux.service;
	int err;

	/* NULL once the modem is removed */
	err = modem ? uqmid_modem_reachable(modem) : QMI_ERROR_DEVICE_GONE;
	if (err) {
		req_finish_qmi_error(call, err);
		return;
	}

	/* the services the modem listed in its version info exist */
	if (service_id == QMI_SERVICE_CTL)
		service = modem->qmi->ctrl;
	else
		service = uqmi_service_find(modem->qmi, service_id);
	if (!service) {
		req_finish(call, UBUS_STATUS_NOT_SUPPORTED, "Service not supported by the modem");
		return;
	}

	req = talloc_zero(service, struct qmi_request);
	guard = req ? talloc_zero(req, struct req_guard) : NULL;
	if (!guard) {
		talloc_free(req);
		req_finish(call, UBUS_STATUS_NO_MEMORY, NULL);
		return;
	}

	guard->call = call;
	talloc_set_destructor(guard, req_guard_destructor);
	call->guard = guard;

	req->msg = call->msg;
	req->cb = req_answer;
	req->cb_data = guard;
	req->timeout_ms = call->timeout_ms;
	uqmi_service_send_msg(service, req);
}

/* --- arguments -------------------------------------------------------------- */

enum { REQ_SERVICE, REQ_MESSAGE, REQ_TLVS, REQ_TIMEOUT };

const struct blobmsg_policy uqmid_request_policy[4] = {
	[REQ_SERVICE] = { .name = "service", .type = BLOBMSG_TYPE_INT32 },
	[REQ_MESSAGE] = { .name = "message", .type = BLOBMSG_TYPE_INT32 },
	[REQ_TLVS] = { .name = "tlvs", .type = BLOBMSG_TYPE_ARRAY },
	[REQ_TIMEOUT] = { .name = "timeout_ms", .type = BLOBMSG_TYPE_INT32 },
};

static const struct blobmsg_policy req_tlv_policy[2] = {
	{ .name = "type", .type = BLOBMSG_TYPE_INT32 },
	{ .name = "value", .type = BLOBMSG_TYPE_STRING },
};

/*
 * Parse a table or a message by policy. Every member must be one of the
 * policy, of its type, and given once: the count of what was found must
 * be the count of members. Returns that count, or -1.
 */
static int req_parse_strict(const struct blobmsg_policy *policy, int n, struct blob_attr **tb,
			    void *data, unsigned int len)
{
	struct blob_attr *cur;
	int found = 0, members = 0, i;
	size_t rem = len;

	if (blobmsg_parse(policy, n, tb, data, len) < 0 && len)
		return -1;
	for (i = 0; i < n; i++)
		found += !!tb[i];
	__blob_for_each_attr(cur, data, rem)
		members++;

	return found == members ? found : -1;
}

/* an int32 attribute from 0 to max (def when not given), or -1 */
static int req_get_int(struct blob_attr *attr, int max, int def)
{
	int v;

	if (!attr)
		return def;
	v = blobmsg_get_u32(attr);
	return v >= 0 && v <= max ? v : -1;
}

static int req_hex_digit(char c)
{
	if (c >= '0' && c <= '9')
		return c - '0';
	c |= 0x20;
	if (c >= 'a' && c <= 'f')
		return c - 'a' + 10;
	return -1;
}

/*
 * Check the arguments and build the message into call->msg. Returns 0, -1
 * for an argument that is missing, of the wrong type or out of range, or
 * a message larger than REQ_MSG_LEN, -2 without memory.
 */
static int req_parse(struct req_call *call, struct blob_attr *msg)
{
	struct blob_attr *tb[4], *tv[2], *t;
	uint8_t data[REQ_MSG_LEN];
	int service, message, timeout, type, len, i, hi, lo;
	unsigned int total;
	struct qmi_msg *qm;
	const char *hex;
	size_t rem;

	if (req_parse_strict(uqmid_request_policy, 4, tb, blob_data(msg), blob_len(msg)) < 0)
		return -1;
	service = req_get_int(tb[REQ_SERVICE], 0xff, -1);
	message = req_get_int(tb[REQ_MESSAGE], 0xffff, -1);
	timeout = req_get_int(tb[REQ_TIMEOUT], REQ_MAX_TIMEOUT_MS, REQ_TIMEOUT_MS);
	if (service < 0 || message < 0 || timeout <= 0)
		return -1;
	if (tb[REQ_TLVS] && blobmsg_check_array(tb[REQ_TLVS], BLOBMSG_TYPE_TABLE) < 0)
		return -1;
	call->timeout_ms = timeout;

	qm = talloc_zero_size(call, REQ_MSG_LEN);
	if (!qm)
		return -2;
	call->msg = qm;
	qmi_init_request_message(qm, service);
	if (service == QMI_SERVICE_CTL)
		qm->ctl.message = cpu_to_le16(message);
	else
		qm->svc.message = cpu_to_le16(message);

	/* what is built never goes beyond REQ_MSG_LEN */
	total = service == QMI_SERVICE_CTL ? REQ_HDR_CTL : REQ_HDR_SVC;
	if (!tb[REQ_TLVS])
		return 0;
	blobmsg_for_each_attr(t, tb[REQ_TLVS], rem) {
		if (req_parse_strict(req_tlv_policy, 2, tv, blobmsg_data(t), blobmsg_data_len(t)) != 2)
			return -1;
		type = req_get_int(tv[0], 0xff, -1);
		hex = blobmsg_get_string(tv[1]);
		len = strlen(hex);
		if (type < 0 || len % 2)
			return -1;
		len /= 2;
		total += sizeof(struct tlv) + len;
		if (total > REQ_MSG_LEN)
			return -1;
		for (i = 0; i < len; i++) {
			hi = req_hex_digit(hex[2 * i]);
			lo = req_hex_digit(hex[2 * i + 1]);
			if (hi < 0 || lo < 0)
				return -1;
			data[i] = hi << 4 | lo;
		}
		tlv_new(qm, type, len, data);
	}

	return 0;
}

/* the refusal text for a message that is not sent, or NULL */
static const char *req_refused(int service, int message)
{
	uint32_t id = REQ_ID(service, message);
	int i;

	if (service == QMI_SERVICE_CTL)
		return message == 0x0021 /* get version info */ ? NULL : REQ_REFUSED_CTL;
	/* start network, stop network, set autoconnect settings */
	if (service == QMI_SERVICE_WDS &&
	    (message == 0x0020 || message == 0x0021 || message == 0x0051))
		return REQ_REFUSED_WDS;
	if (!message)
		return REQ_REFUSED_CLIENT;
	for (i = 0; i < ARRAY_SIZE(req_client_state); i++)
		if (req_client_state[i] == id)
			return REQ_REFUSED_CLIENT;

	return NULL;
}

int uqmid_request_handler(struct ubus_context *ctx, struct ubus_object *obj,
			  struct ubus_request_data *req, const char *method,
			  struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct req_call *call;
	const char *refused;
	int ret, service, message;

	call = talloc_zero(NULL, struct req_call);
	if (!call)
		return UBUS_STATUS_NO_MEMORY;
	talloc_set_destructor(call, req_call_destructor);
	call->gone.cb = req_gone_cb;
	call->job.start = req_start;
	call->job.modem = modem;

	ret = req_parse(call, msg);
	if (ret) {
		talloc_free(call);
		if (ret == -2)
			return UBUS_STATUS_NO_MEMORY;
		req_reply_error(req, "Invalid argument");
		return UBUS_STATUS_INVALID_ARGUMENT;
	}

	service = call->msg->qmux.service;
	message = le16_to_cpu(service == QMI_SERVICE_CTL ? call->msg->ctl.message :
			      call->msg->svc.message);
	refused = req_refused(service, message);
	if (refused) {
		talloc_free(call);
		req_reply_error(req, refused);
		return UBUS_STATUS_NOT_SUPPORTED;
	}

	ret = uqmid_cmd_job_queue(&call->job);
	if (ret) {
		talloc_free(call);
		if (ret != -EBUSY)
			return UBUS_STATUS_NO_MEMORY;
		req_reply_error(req, "Too many requests");
		return UBUS_STATUS_UNKNOWN_ERROR;
	}
	ubus_defer_request(ctx, req, &call->ureq);

	return UBUS_STATUS_OK;
}
