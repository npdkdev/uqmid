
#include <stdint.h>
#include <talloc.h>
#include <errno.h>


#include "modem.h"
#include "logging.h"
#include "services.h"
#include "uqmid.h"

#include "ctrl.h"
#include "qmi-message.h"

static int uqmi_ctrl_release_cid(struct qmi_service *ctrl, int service_id, int cid, void *cb_data);

static void uqmi_ctrl_request_clientid_cb(struct qmi_service *ctrl, struct qmi_request *req, struct qmi_msg *msg)
{
	struct qmi_ctl_allocate_cid_response res = {};
	struct qmi_service *service = req->cb_data;
	int ret = req->ret;

	if (msg && !ret) {
		if (qmi_parse_ctl_allocate_cid_response(msg, &res) || !res.set.allocation_info)
			ret = QMI_ERROR_INVALID_DATA;
	}

	if (!service) {
		/* the service went away while waiting: give the client id back */
		if (!ret && ctrl)
			uqmi_ctrl_release_cid(ctrl, res.data.allocation_info.service,
					      res.data.allocation_info.cid, NULL);
		return;
	}

	if (ret) {
		uqmi_service_get_client_id_failed(service, ret ? ret : QMI_ERROR_INVALID_DATA);
		return;
	}

	if (res.data.allocation_info.service != service->service) {
		service_log(service, LOGL_ERROR, "Got a client id for service %d instead",
			    res.data.allocation_info.service);
		uqmi_ctrl_release_cid(ctrl, res.data.allocation_info.service,
				      res.data.allocation_info.cid, NULL);
		uqmi_service_get_client_id_failed(service, QMI_ERROR_INVALID_DATA);
		return;
	}

	uqmi_service_get_client_id_cb(service, res.data.allocation_info.cid);
}

int uqmi_ctrl_request_clientid(struct qmi_service *service)
{
	struct qmi_service *ctrl = service->qmi->ctrl;
	struct qmi_request *req;
	struct qmi_msg *msg;

	if (!ctrl)
		return -ENODEV;

	req = talloc_zero(ctrl, struct qmi_request);
	msg = talloc_zero_size(req, 128);

	struct qmi_ctl_allocate_cid_request creq = {
		QMI_INIT(service, service->service)
	};
	qmi_set_ctl_allocate_cid_request(msg, &creq);
	req->cb = uqmi_ctrl_request_clientid_cb;
	req->cb_data = service;
	req->msg = msg;

	/* the client id is part of the request that asked for it: wait as
	 * long as that request waits (a network scan up to 30 s) */
	if (!list_empty(&service->reqs)) {
		struct qmi_request *first = list_first_entry(&service->reqs, struct qmi_request, list);

		req->timeout_ms = first->timeout_ms;
	}

	return uqmi_service_send_msg(ctrl, req);
}

static void uqmi_ctrl_release_clientid_cb(struct qmi_service *ctrl, struct qmi_request *req, struct qmi_msg *msg)
{
	struct qmi_service *service = req->cb_data;

	/* Whatever the answer, the client id is given up: on an error or a
	 * timeout the modem either never had it or lost it already. */
	if (!service)
		return;

	if (req->ret)
		service_log(service, LOGL_INFO, "Release of client id ended with %s", uqmid_error_str(req->ret));

	uqmi_service_close_cb(service);
}

static int uqmi_ctrl_release_cid(struct qmi_service *ctrl, int service_id, int cid, void *cb_data)
{
	struct qmi_request *req = talloc_zero(ctrl, struct qmi_request);
	struct qmi_msg *msg = talloc_zero_size(req, 128);

	struct qmi_ctl_release_cid_request creq = {
		QMI_INIT_SEQUENCE(release_info,
			.service = service_id,
			.cid = cid,
		)
	};
	qmi_set_ctl_release_cid_request(msg, &creq);
	req->msg = msg;
	req->cb = uqmi_ctrl_release_clientid_cb;
	req->cb_data = cb_data;

	return uqmi_service_send_msg(ctrl, req);
}

int uqmi_ctrl_release_clientid(struct qmi_service *service)
{
	struct qmi_service *ctrl = service->qmi->ctrl;

	if (!ctrl) {
		uqmi_service_close_cb(service);
		return -ENODEV;
	}

	return uqmi_ctrl_release_cid(ctrl, service->service, service->client_id, service);
}

struct qmi_service *uqmi_ctrl_generate(struct qmi_dev *qmi)
{
	qmi->ctrl = uqmi_service_create(qmi, 0);
	qmi->ctrl->client_id = 0;
	qmi->ctrl->state = SERVICE_READY;

	return qmi->ctrl;
}

