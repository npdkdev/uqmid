
#include <stddef.h>
#include <string.h>
#include <fcntl.h>
#include <talloc.h>

#include <libubox/list.h>
#include <libubox/utils.h>

#include "qmi-enums.h"
#include "qmi-enums-private.h"
#include "qmi-message.h"
#include "qmi-struct.h"

#include "ctrl.h"
#include "uqmid.h"
#include "logging.h"
#include "services.h"
#include "modem.h"
#include "gsmtap_util.h"

/* Raw packet dumps are not needed: gsmtap_send() gives a full trace in
 * wireshark when enabled over ubus (enable_gsmtap). */

/* the largest QMUX message uqmid accepts; QMI_BUFFER_LEN is what uqmi uses */
#define QMUX_MAX_LEN 0x4000

static struct qmi_request *
qmi_find_request(struct qmi_service *service, uint16_t tid)
{
	struct qmi_request *req;

	list_for_each_entry(req, &service->reqs, list) {
		if (req->pending && req->tid == tid)
			return req;
	}

	return NULL;
}

static void
qmi_process_msg(struct qmi_dev *qmi, struct qmi_msg *msg)
{
	struct qmi_service *service, *tmp;
	struct qmi_request *req;
	uint16_t tid;
	bool resp, ind;
	bool found = false;

	if (msg->qmux.service == QMI_SERVICE_CTL) {
		modem_log(qmi->modem, LOGL_DEBUG, "Process message from srv %d msg %04x flag: %02x tid: %02x",
			  msg->qmux.service, le16_to_cpu(msg->ctl.message), msg->flags, msg->ctl.transaction);
		tid = msg->ctl.transaction;
		ind = msg->flags & QMI_CTL_FLAG_INDICATION;
		resp = msg->flags & QMI_CTL_FLAG_RESPONSE;
	} else {
		modem_log(qmi->modem, LOGL_DEBUG, "Process message from srv %d msg %04x flag: %02x tid: %04x",
			  msg->qmux.service, le16_to_cpu(msg->svc.message), msg->flags, msg->svc.transaction);
		tid = le16_to_cpu(msg->svc.transaction);
		ind = msg->flags & QMI_SERVICE_FLAG_INDICATION;
		resp = msg->flags & QMI_SERVICE_FLAG_RESPONSE;
	}

	if (!ind && !resp) {
		modem_log(qmi->modem, LOGL_ERROR, "Ignoring a message that is neither response nor indication");
		return;
	}

	list_for_each_entry_safe(service, tmp, &qmi->services, list) {
		if (service->service != msg->qmux.service)
			continue;

		/* CTL has no client ids; 0xff is the broadcast client */
		if (msg->qmux.service != QMI_SERVICE_CTL &&
		    msg->qmux.client != 0xff &&
		    service->client_id != msg->qmux.client)
			continue;

		found = true;
		uqmi_service_got_answer(service);

		/* Hopefully an indication *and* response isn't possible */
		if (ind) {
			uqmi_service_handle_indication(service, msg);
			continue;
		}

		req = qmi_find_request(service, tid);
		if (req) {
			void *tlv_buf;
			int tlv_len;

			tlv_buf = qmi_msg_get_tlv_buf(msg, &tlv_len);
			uqmi_request_complete(req, msg, qmi_check_message_status(tlv_buf, tlv_len));
			return;
		}
	}

	if (!found)
		modem_log(qmi->modem, LOGL_DEBUG, "No client for message from srv %d client %d",
			  msg->qmux.service, msg->qmux.client);
	else if (resp)
		modem_log(qmi->modem, LOGL_DEBUG, "No request for tid %d (srv %d), late answer?", tid,
			  msg->qmux.service);
}

/* QMUX control flags of a message the device sent */
#define QMUX_FLAG_FROM_SERVICE 0x80

/* Returns the length of the frame that starts at buf, 0 if more bytes are
 * needed to tell, or -1 if buf does not start a frame.
 *
 * A frame is: marker 0x01, QMUX header (length, flags 0x80, service, client),
 * then the SDU header (CTL: flags, u8 tid, message, tlv length; any other
 * service: flags, u16 tid, message, tlv length) and the TLVs. The QMUX length
 * must match the TLV length of the SDU header, which is what lets the reader
 * find the next frame again after garbage. */
static int qmux_frame_len(const uint8_t *buf, int len)
{
	int msg_len, hdr_len, tlv_len;

	if (buf[0] != 0x01)
		return -1;
	if (len < 4)
		return 0;
	if (buf[3] != QMUX_FLAG_FROM_SERVICE)
		return -1;

	msg_len = (buf[1] | buf[2] << 8) + 1;
	if (msg_len > QMUX_MAX_LEN)
		return -1;
	if (len < 5)
		return 0;

	/* 6 bytes marker + QMUX, then the SDU header */
	hdr_len = buf[4] == QMI_SERVICE_CTL ? 6 + 6 : 6 + 7;
	if (msg_len < hdr_len)
		return -1;
	if (len < hdr_len)
		return 0;

	tlv_len = buf[hdr_len - 2] | buf[hdr_len - 1] << 8;
	if (hdr_len + tlv_len != msg_len)
		return -1;

	return msg_len;
}

/* copy up to len bytes from the start of the read buffers without consuming */
static int qmi_peek(struct ustream *us, char *dst, int len)
{
	struct ustream_buf *b;
	int n = 0, chunk;

	for (b = us->r.head; b && n < len; b = b->next) {
		chunk = b->tail - b->data;
		if (chunk > len - n)
			chunk = len - n;
		memcpy(dst + n, b->data, chunk);
		n += chunk;
	}

	return n;
}

static void qmi_notify_read(struct ustream *us, int bytes)
{
	struct qmi_dev *qmi = container_of(us, struct qmi_dev, sf.stream);
	struct qmi_msg *msg;
	char *buf, *copy;
	int len, msg_len;

	while (qmi->state == QMI_RUNNING) {
		buf = ustream_get_read_buf(us, &len);
		if (!buf || !len)
			return;

		msg_len = qmux_frame_len((uint8_t *) buf, len);
		if (msg_len < 0) {
			/* lost track of the stream (or garbage): skip a byte and
			 * look for the next frame */
			modem_log(qmi->modem, LOGL_ERROR, "Skipping a byte that does not start a QMUX frame (0x%02x)",
				  (unsigned char) buf[0]);
			ustream_consume(us, 1);
			continue;
		}

		/* a partial frame stays in the ustream buffer until the rest
		 * arrives */
		if (msg_len == 0 && len < us->r.data_bytes) {
			/* the header itself is split over two ustream buffers */
			char hdr[13];
			int n = qmi_peek(us, hdr, sizeof(hdr));

			msg_len = qmux_frame_len((uint8_t *) hdr, n);
			if (msg_len < 0) {
				ustream_consume(us, 1);
				continue;
			}
		}
		if (msg_len == 0 || us->r.data_bytes < msg_len)
			return;

		if (len >= msg_len) {
			msg = (struct qmi_msg *) buf;
			gsmtap_send(qmi->modem, msg, msg_len);
			qmi_process_msg(qmi, msg);
			/* the callbacks may have closed the device */
			if (qmi->state == QMI_ERROR)
				return;
			ustream_consume(us, msg_len);
			continue;
		}

		/* the frame is complete but spread over more than one ustream
		 * buffer: copy it out */
		copy = talloc_size(qmi, msg_len);
		if (!copy)
			return;
		ustream_read(us, copy, msg_len);
		gsmtap_send(qmi->modem, (struct qmi_msg *) copy, msg_len);
		qmi_process_msg(qmi, (struct qmi_msg *) copy);
		talloc_free(copy);
	}
}

static void qmi_notify_state(struct ustream *us)
{
	struct qmi_dev *qmi = container_of(us, struct qmi_dev, sf.stream);

	if (us->eof || us->write_error) {
		modem_log(qmi->modem, LOGL_ERROR, "Modem connection died! Closing modem.");
	} else {
		modem_log(qmi->modem, LOGL_ERROR, "Unknown modem fd state change eof: %d write_error: %d. Closing modem anyways",
			  us->eof, us->write_error);
	}

	/* errors! */
	if (qmi->state != QMI_STOPPING)
		qmi->state = QMI_ERROR;

	if (qmi->error_cb)
		qmi->error_cb(qmi, qmi->error_cb_data);
}

/* a frame in qmi->txq */
struct qmi_tx {
	struct list_head list;
	int len;
	char data[];
};

static void qmi_tx_drop(struct qmi_dev *qmi)
{
	struct qmi_tx *tx, *tmp;

	list_for_each_entry_safe(tx, tmp, &qmi->txq, list) {
		list_del(&tx->list);
		talloc_free(tx);
	}
}

/* the ustream wrote what it had: give it the next frame */
static void qmi_notify_write(struct ustream *us, int bytes)
{
	struct qmi_dev *qmi = container_of(us, struct qmi_dev, sf.stream);
	struct qmi_tx *tx;

	while (!us->w.data_bytes && !us->write_error && !list_empty(&qmi->txq)) {
		tx = list_first_entry(&qmi->txq, struct qmi_tx, list);
		list_del(&tx->list);
		ustream_write(us, tx->data, tx->len, false);
		talloc_free(tx);
	}
}

/* Send one QMUX frame.
 *
 * The kernel's cdc-wdm sends every write() as one command and refuses the
 * next write() with EAGAIN while a command is on its way. The ustream keeps
 * what was refused and later writes all it has in one write(): two frames
 * sent while a third was on its way became one command, and the modem
 * answered neither (Dell DW5821E, 2026-12-26: "Request timed out" whenever
 * three requests were sent at the same moment). So the ustream never holds
 * more than one frame; the others wait here until it has written that one. */
void qmi_device_send(struct qmi_dev *qmi, const void *frame, int len)
{
	struct ustream *us = &qmi->sf.stream;
	struct qmi_tx *tx;

	if (list_empty(&qmi->txq) && !us->w.data_bytes) {
		ustream_write(us, frame, len, false);
		return;
	}

	tx = talloc_size(qmi, sizeof(*tx) + len);
	if (!tx)
		return;
	tx->len = len;
	memcpy(tx->data, frame, len);
	list_add_tail(&tx->list, &qmi->txq);
}

struct qmi_dev *qmi_device_open(struct modem *modem, const char *path)
{
	struct qmi_dev *qmi;
	struct ustream *us;
	int fd;

	/* assert(qmi) */

	fd = open(path, O_RDWR | O_EXCL | O_NONBLOCK | O_NOCTTY);
	if (fd < 0)
		return NULL;

	qmi = talloc_zero(modem, struct qmi_dev);
	us = &qmi->sf.stream;

	us->notify_state = qmi_notify_state;
	us->notify_read = qmi_notify_read;
	us->notify_write = qmi_notify_write;
	ustream_fd_init(&qmi->sf, fd);
	INIT_LIST_HEAD(&qmi->services);
	INIT_LIST_HEAD(&qmi->txq);
	qmi->modem = modem;

	uqmi_ctrl_generate(qmi);

	return qmi;
}

/* timer callback to give service the time to shut down */
static void qmi_device_close_cb(struct uloop_timeout *timeout)
{
	struct qmi_service *service, *tmp;
	struct qmi_dev *qmi = container_of(timeout, struct qmi_dev, shutdown);

	modem_log(qmi->modem, LOGL_INFO, "Closing qmi device");
	uqmi_service_close(qmi->ctrl);
	list_for_each_entry_safe(service, tmp, &qmi->services, list) {
		list_del(&service->list);
		talloc_free(service);
	}
	qmi->ctrl = NULL;

	ustream_free(&qmi->sf.stream);
	qmi_tx_drop(qmi);
	close(qmi->sf.fd.fd);

	if (qmi->closing_cb)
		qmi->closing_cb(qmi, qmi->closing_cb_data);
}

/* called by the service when the QMI modem release the client id */
void qmi_device_service_closed(struct qmi_dev *qmi)
{
	if (qmi->state != QMI_STOPPING)
		return;
	/* only ctrl left, use schedule to decouple it from req and break a free(req) loop */
	if (qmi->services.next == qmi->services.prev && qmi->services.prev == &qmi->ctrl->list)
		uloop_timeout_set(&qmi->shutdown, 0);
}

void qmi_device_close(struct qmi_dev *qmi, int timeout_ms)
{
	struct qmi_service *service, *tmp;
	bool error = qmi->state == QMI_ERROR;

	if (qmi->state == QMI_STOPPING)
		return;

	qmi->state = QMI_STOPPING;
	if (!error) {
		list_for_each_entry_safe(service, tmp, &qmi->services, list) {
			/* CTL service is required to close the others. The pending request will be cleared in _cb */
			if (service->service == QMI_SERVICE_CTL)
				continue;

			uqmi_service_close(service);
		}
	}

	/* should we allow to close all services at once or should we close it slowly? one-by-one? */
	if (timeout_ms <= 0 || error) {
		qmi_device_close_cb(&qmi->shutdown);
	} else {
		qmi->shutdown.cb = qmi_device_close_cb;
		uloop_timeout_set(&qmi->shutdown, timeout_ms);
	}
}

/* Forget every client of the device except CTL, without releasing their
 * client ids: after a CTL sync or with the device gone they are invalid
 * anyway. Their requests fail with ret. */
void qmi_device_forget_services(struct qmi_dev *qmi, int ret)
{
	struct qmi_service *service, *tmp;

	list_for_each_entry_safe(service, tmp, &qmi->services, list) {
		if (service == qmi->ctrl)
			continue;
		uqmi_service_drop(service, ret);
	}
}

/* The device node went away (or must be given up): fail every request
 * with QMI_ERROR_DEVICE_GONE, close the fd and free the device. The caller
 * must already have stopped using qmi. */
void qmi_device_free(struct qmi_dev *qmi)
{
	qmi->state = QMI_STOPPING;
	uloop_timeout_cancel(&qmi->shutdown);

	qmi_device_forget_services(qmi, QMI_ERROR_DEVICE_GONE);
	if (qmi->ctrl)
		uqmi_service_drop(qmi->ctrl, QMI_ERROR_DEVICE_GONE);

	ustream_free(&qmi->sf.stream);
	qmi_tx_drop(qmi);
	close(qmi->sf.fd.fd);
	talloc_free(qmi);
}
