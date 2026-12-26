/*
 * uqmid -- tiny QMI support implementation
 *
 * Copyright (C) 2014-2015 Felix Fietkau <nbd@openwrt.org>
 * Copyright (C) 2023 Alexander Couzens <lynxis@fe80.eu>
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
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the
 * Free Software Foundation, Inc., 51 Franklin Street, Fifth Floor,
 * Boston, MA 02110-1301 USA.
 */

#ifndef __UQMID_H
#define __UQMID_H

#include <libubox/ustream.h>
#include <libubox/uloop.h>

/* every request ends after this long without an answer */
#define UQMID_REQ_TIMEOUT_MS 5000
/* this many timeouts in a row on one service and uqmid re-syncs the modem */
#define UQMID_MAX_TIMEOUTS 3

/* req->ret when a request got no answer in time (next to QMI_ERROR_*) */
#define QMI_ERROR_TIMEOUT -4
/* req->ret when a request was dropped because the device went away */
#define QMI_ERROR_DEVICE_GONE -5

enum {
	L_CRIT,
	L_WARNING,
	L_NOTICE,
	L_INFO,
	L_DEBUG
};

struct qmi_dev;
struct qmi_service;
struct qmi_request;
struct qmi_msg;
struct modem;

typedef void (*request_cb)(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg);

struct qmi_request {
	struct list_head list; /*! entry on service->reqs */
	struct qmi_service *service; /*! pointer back */

	struct qmi_msg *msg;

	request_cb cb;
	void *cb_data;

	bool complete;
	/* sent, waiting for the answer */
	bool pending;
	/* on service->reqs (waiting for a client id or for the answer) */
	bool queued;
	/* don't call cb when the request ends without an answer */
	bool no_error_cb;
	uint16_t tid;
	int ret;

	/* 0: UQMID_REQ_TIMEOUT_MS */
	unsigned int timeout_ms;
	struct uloop_timeout timer;
};

/* qmi_dev->state:
 * QMI_RUNNING: the device is open and used.
 * QMI_ERROR: reading or writing failed (device gone); only closing is left.
 * QMI_STOPPING: closing, client ids are being released. */
enum {
	QMI_RUNNING,
	QMI_ERROR,
	QMI_STOPPING,
};

struct qmi_dev {
	struct ustream_fd sf;

	struct list_head services;
	struct qmi_service *ctrl;
	struct modem *modem;

	/* frames that wait for the one before them to be written
	 * (qmi_device_send()) */
	struct list_head txq;

	bool is_mbim;

	struct {
		bool valid;
		uint8_t profile_id;
		uint32_t packet_handle;
	} wds;

	int state;
	struct uloop_timeout shutdown;
	void (*error_cb)(struct qmi_dev *dev, void *data);
	void *error_cb_data;
	void (*closing_cb)(struct qmi_dev *dev, void *data);
	void *closing_cb_data;
	/* called when a service had UQMID_MAX_TIMEOUTS timeouts in a row */
	/* called when UQMID_MAX_TIMEOUTS requests of one service timed out in a
	 * row; the service may already be gone, so only its number is given */
	void (*timeout_cb)(struct qmi_dev *dev, int service, unsigned int timeouts, void *data);
	void *timeout_cb_data;
};

/* set by --test-mode: no sysfs or netdev configuration */
extern bool uqmid_test_mode;

struct qmi_dev *qmi_device_open(struct modem *modem, const char *path);
void qmi_device_send(struct qmi_dev *qmi, const void *frame, int len);
void qmi_device_forget_services(struct qmi_dev *qmi, int ret);
void qmi_device_free(struct qmi_dev *qmi);
void qmi_device_close(struct qmi_dev *qmi, int timeout_ms);
void qmi_device_service_closed(struct qmi_dev *qmi);

/* end a request: calls its callback (msg is NULL when there is no answer)
 * and frees it */
void uqmi_request_complete(struct qmi_request *req, struct qmi_msg *msg, int ret);
/* text for req->ret, like uqmi's qmi_get_error_str() plus uqmid's own codes */
const char *uqmid_error_str(int ret);

#endif /* __UQMID_H */
