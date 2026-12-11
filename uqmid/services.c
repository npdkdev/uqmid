/* similar to dev.c but self container */

#include <stdint.h>

#include <talloc.h>
#include <errno.h>

#include "qmi-enums.h"
#include "qmi-message.h"

#include "ctrl.h"
#include "logging.h"
#include "modem.h"
#include "services.h"
#include "utils.h"
#include "uqmid.h"

#include "gsmtap_util.h"

#ifdef DEBUG_PACKET
static void dump_packet(const char *prefix, void *ptr, int len)
{
	unsigned char *data = ptr;
	int i;

	fprintf(stderr, "%s:", prefix);
	for (i = 0; i < len; i++)
		fprintf(stderr, " %02x", data[i]);
	fprintf(stderr, "\n");
}
#else
static void dump_packet(const char *prefix, void *ptr, int len)
{
}
#endif

const char *uqmid_error_str(int ret)
{
	switch (ret) {
	case QMI_ERROR_TIMEOUT:
		return "Request timed out";
	case QMI_ERROR_DEVICE_GONE:
		return "Modem not available";
	default:
		return qmi_get_error_str(ret);
	}
}

/* find the main client of a service (the one uqmid's state machines use) */
struct qmi_service *
uqmi_service_find(struct qmi_dev *qmi, int service_id)
{
	struct qmi_service *service;

	/* no device while the modem is gone */
	if (!qmi)
		return NULL;
	list_for_each_entry(service, &qmi->services, list) {
		if (service->service == service_id && !service->extra &&
		    !service->run_client)
			return service;
	}

	return NULL;
}

static int uqmi_service_destructor(struct qmi_service *service)
{
	struct qmi_service *ctrl = service->qmi->ctrl;
	struct qmi_request *req;

	/* a client id request for this service may still be pending on CTL */
	if (ctrl && ctrl != service) {
		list_for_each_entry(req, &ctrl->reqs, list) {
			if (req->cb_data == service)
				req->cb_data = NULL;
		}
	}

	if (service->qmi->ctrl == service)
		service->qmi->ctrl = NULL;

	/* the requests are talloc children of the service and go with it */
	return 0;
}

struct qmi_service *
uqmi_service_create(struct qmi_dev *qmi, int service_id)
{
	struct qmi_service *service = talloc_zero(qmi, struct qmi_service);

	service->service = service_id;
	service->qmi = qmi;
	service->client_id = -1;

	list_add(&service->list, &qmi->services);
	INIT_LIST_HEAD(&service->indications);
	INIT_LIST_HEAD(&service->reqs);
	talloc_set_destructor(service, uqmi_service_destructor);

	return service;
}

struct qmi_service *
uqmi_service_create_extra(struct qmi_dev *qmi, int service_id)
{
	struct qmi_service *service = uqmi_service_create(qmi, service_id);

	service->extra = true;
	return service;
}

/* find the second client of a service */
struct qmi_service *
uqmi_service_find_extra(struct qmi_dev *qmi, int service_id)
{
	struct qmi_service *service;

	if (!qmi)
		return NULL;
	list_for_each_entry(service, &qmi->services, list) {
		if (service->service == service_id && service->extra &&
		    !service->run_client)
			return service;
	}

	return NULL;
}

struct qmi_service *
uqmi_service_find_or_init(struct qmi_dev *qmi, int service_id)
{
	struct qmi_service *service = uqmi_service_find(qmi, service_id);

	if (service || !qmi)
		return service;

	return uqmi_service_create(qmi, service_id);
}

int
uqmi_service_get_next_tid(struct qmi_service *service)
{
	service->tid++;
	/* CTL only has 8 bit tid */
	if (service->service == QMI_SERVICE_CTL && service->tid >= (1 << 8))
			service->tid = 1;
	else if (!service->tid)
			service->tid = 1;

	return service->tid;
}

static void
_service_send_request(struct qmi_service *service, struct qmi_request *req)
{
	struct qmi_msg *msg = req->msg;
	int len = qmi_complete_request_message(msg);
	uint16_t tid = uqmi_service_get_next_tid(service);

	if (req->service->service == QMI_SERVICE_CTL) {
		msg->ctl.transaction = tid;
	} else {
		/* only called once the service has a client id */
		msg->svc.transaction = cpu_to_le16(tid);
		msg->qmux.client = service->client_id;
	}

	req->tid = tid;
	req->pending = true;

	if (service->service == QMI_SERVICE_CTL)
		modem_log(service->qmi->modem, LOGL_DEBUG, "Transmit message to srv %d msg %04x flag: %02x tid: %02x",
			  msg->qmux.service, le16_to_cpu(msg->ctl.message), msg->flags, le16_to_cpu(msg->ctl.transaction));
	else
		modem_log(service->qmi->modem, LOGL_DEBUG, "Transmit message to srv %d msg %04x flag: %02x tid: %04x",
			  msg->qmux.service, le16_to_cpu(msg->svc.message), msg->flags, le16_to_cpu(msg->svc.transaction));

	dump_packet("Send packet", msg, len);
	gsmtap_send(service->qmi->modem, msg, len);
	ustream_write(&service->qmi->sf.stream, (void *) msg, len, false);
}

/* send out all queued requests */
static void
uqmi_service_send_request(struct qmi_service *service)
{
	struct qmi_request *req;
	list_for_each_entry(req, &service->reqs, list) {
		if (!req->pending && !req->complete)
			_service_send_request(service, req);
	}
}

static int uqmi_request_destructor(struct qmi_request *req)
{
	uloop_timeout_cancel(&req->timer);
	if (req->queued) {
		list_del(&req->list);
		req->queued = false;
	}
	return 0;
}

void
uqmi_request_complete(struct qmi_request *req, struct qmi_msg *msg, int ret)
{
	struct qmi_service *service = req->service;

	if (req->complete)
		return;

	req->complete = true;
	req->pending = false;
	uloop_timeout_cancel(&req->timer);
	if (req->queued) {
		list_del(&req->list);
		req->queued = false;
	}

	req->ret = ret;
	if (req->cb && (msg || !req->no_error_cb))
		req->cb(service, req, msg);

	talloc_free(req);
}

/* fail every queued request of a service, e.g. when it got no client id */
void
uqmi_service_fail_requests(struct qmi_service *service, int ret)
{
	struct qmi_request *req;
	LIST_HEAD(failed);

	/* Fail the requests queued now. A callback may queue new ones on this
	 * service: those stay queued and get the next client id. */
	list_splice_init(&service->reqs, &failed);
	while (!list_empty(&failed)) {
		req = list_first_entry(&failed, struct qmi_request, list);
		uqmi_request_complete(req, NULL, ret);
	}
}

/* Forget a service without releasing its client id: its requests fail
 * with ret. Used when the client ids are gone anyway (CTL sync, device
 * removed). */
void
uqmi_service_drop(struct qmi_service *service, int ret)
{
	/* the service goes away, so also fail what callbacks queue meanwhile */
	while (!list_empty(&service->reqs))
		uqmi_service_fail_requests(service, ret);
	list_del(&service->list);
	talloc_free(service);
}

static void
uqmi_request_timeout_cb(struct uloop_timeout *timer)
{
	struct qmi_request *req = container_of(timer, struct qmi_request, timer);
	struct qmi_service *service = req->service;
	struct qmi_dev *qmi = service->qmi;
	bool waiting_cid = !req->pending;

	unsigned int timeouts = 0;
	int service_id = service->service;

	service_log(service, LOGL_ERROR, "Request %s timed out",
		    waiting_cid ? "waiting for a client id" : "");

	/* a request that never got sent says nothing about the modem: the
	 * client id request on CTL times out and counts there */
	if (!waiting_cid && ++service->timeouts >= UQMID_MAX_TIMEOUTS) {
		timeouts = service->timeouts;
		service->timeouts = 0;
	}

	/* the callback may free the service: do not touch it afterwards */
	uqmi_request_complete(req, NULL, QMI_ERROR_TIMEOUT);

	if (timeouts && qmi->timeout_cb)
		qmi->timeout_cb(qmi, service_id, timeouts, qmi->timeout_cb_data);
}

void
uqmi_service_got_answer(struct qmi_service *service)
{
	service->timeouts = 0;
}

void
uqmi_service_get_client_id_cb(struct qmi_service *service, uint16_t client_id)
{
	service->client_id = client_id;
	service->state = SERVICE_READY;

	service_log(service, LOGL_INFO, "Assigned client id %d. Service READY", client_id);
	uqmi_service_send_request(service);
}

void
uqmi_service_get_client_id_failed(struct qmi_service *service, int ret)
{
	service_log(service, LOGL_ERROR, "Couldn't get a client id: %s", uqmid_error_str(ret));
	service->state = SERVICE_IDLE;
	uqmi_service_fail_requests(service, ret);
}

/* get a client id via ctrl service */
static int
uqmi_service_get_client_id(struct qmi_service *service)
{
	if (service->service == QMI_SERVICE_CTL)
		return -EINVAL;

	service_log(service, LOGL_INFO, "Request client id");

	service->state = SERVICE_WAIT_CID;
	return uqmi_ctrl_request_clientid(service);
}

int
uqmi_service_send_simple(struct qmi_service *service,
			 int(*encoder)(struct qmi_msg *msg),
			 request_cb cb, void *cb_data)
{
	struct qmi_request *req;
	struct qmi_msg *msg;
	int ret;

	if (!service)
		return -EINVAL;

	req = talloc_zero(service, struct qmi_request);
	msg = talloc_zero_size(req, 1024);
	req->msg = msg;
	req->cb = cb;
	req->cb_data = cb_data;

	ret = encoder(msg);
	if (ret) {
		modem_log(service->qmi->modem, LOGL_ERROR, "Failed to encode in send_simple");
		talloc_free(req);
		return -1;
	}

	return uqmi_service_send_msg(service, req);
}

int
uqmi_service_send_msg(struct qmi_service *service, struct qmi_request *req)
{
	if (!service || service->qmi->state != QMI_RUNNING) {
		/* nothing can be sent: end it like a request without answer */
		if (service)
			req->service = service;
		if (req->cb && !req->no_error_cb)
			req->cb(service, req, NULL);
		talloc_free(req);
		return -ENODEV;
	}

	req->pending = false;
	req->complete = false;
	req->service = service;
	req->ret = -1;

	talloc_set_destructor(req, uqmi_request_destructor);
	list_add_tail(&req->list, &service->reqs);
	req->queued = true;
	req->timer.cb = uqmi_request_timeout_cb;
	uloop_timeout_set(&req->timer, req->timeout_ms ? req->timeout_ms : UQMID_REQ_TIMEOUT_MS);

	switch (service->state) {
	case SERVICE_IDLE:
		return uqmi_service_get_client_id(service);
	case SERVICE_WAIT_CID:
		return 0;
	default:
		uqmi_service_send_request(service);
		return 0;
	}
}

int
uqmi_service_send_msg2(struct qmi_dev *qmi, struct qmi_request *req, int service_id)
{
	return uqmi_service_send_msg(uqmi_service_find_or_init(qmi, service_id), req);
}

/* called when the client id has been released */
void uqmi_service_close_cb(struct qmi_service *service)
{
	struct qmi_dev *qmi = service->qmi;
	service_log(service, LOGL_INFO, "Released service.");

	list_del(&service->list);
	talloc_free(service);
	qmi_device_service_closed(qmi);
}

void uqmi_service_close(struct qmi_service *service)
{
	if (service->service == QMI_SERVICE_CTL)
		return;

	service_log(service, LOGL_INFO, "Closing service %d (cid %d)", service->service, service->client_id);

	/* Without a client id there is nothing to release. A client id request
	 * still on its way is answered later; the CTL callback then sees that the
	 * service is gone and releases the new client id (see ctrl.c). */
	if (service->state != SERVICE_READY) {
		uqmi_service_close_cb(service);
		return;
	}

	uqmi_ctrl_release_clientid(service);
}

int uqmi_service_register_indication(struct qmi_service *service, uint16_t qmi_ind, indication_cb cb, void *cb_data)
{
	struct qmi_indication *indication;

	indication = talloc_zero(service, struct qmi_indication);
	if (!indication)
		return 1;

	indication->cb = cb;
	indication->cb_data = cb_data;
	indication->qmi_ind = qmi_ind;
	list_add(&indication->list, &service->indications);

	return 0;
}

int uqmi_service_remove_indication(struct qmi_service *service, uint16_t qmi_ind, indication_cb cb, void *cb_data)
{
	struct qmi_indication *indication, *tmp;

	list_for_each_entry_safe(indication, tmp, &service->indications, list) {
		if (qmi_ind != indication->qmi_ind)
			continue;

		if (indication->cb != cb)
			continue;

		if (indication->cb_data != cb_data)
			continue;

		list_del(&indication->list);
		talloc_free(indication);
	}

	return 0;
}

int uqmi_service_handle_indication(struct qmi_service *service, struct qmi_msg *msg)
{
	uint16_t qmi_ind;
	bool handled = false;
	struct qmi_indication *indication, *tmp;

	if (msg->qmux.service == QMI_SERVICE_CTL)
		qmi_ind = msg->ctl.message;
	else
		qmi_ind = le16_to_cpu(msg->svc.message);

	list_for_each_entry_safe(indication, tmp, &service->indications, list) {
		if (qmi_ind != indication->qmi_ind)
			continue;

		if (indication->cb) {
			indication->cb(service, msg, indication->cb_data);
			handled = true;
		}
	}

	return handled ? 0 : 1;
}
