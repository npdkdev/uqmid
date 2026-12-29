/*
 * uqmi -- tiny QMI support implementation
 *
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

/* Used by uqmid to contain the modem state */

#include <limits.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <talloc.h>

#include "qmi-message.h"

#include "qmi-enums-dms.h"
#include "qmi-enums-nas.h"
#include "qmi-enums-wds.h"
#include "qmi-enums.h"
#include "sim_fsm.h"
#include "uqmid.h"
#include "qmi-errors.h"
#include "qmi-errors.c"

#include "mbim.h"
#include "services.h"

#include "modem.h"
#include "cmd.h"
#include "modem_fsm.h"
#include "modem_tx.h"
#include "osmocom/fsm.h"
#include "osmocom/utils.h"
#include "ubus.h"
#include "logging.h"
#include "utils.h"

LIST_HEAD(uqmid_modems);

struct modem *
uqmid_modem_find_by_device(const char *device)
{
	struct modem *modem;

	list_for_each_entry(modem, &uqmid_modems, list) {
		if (!strcmp(device, modem->device))
			return modem;
	}

	return NULL;
}

struct modem *
uqmid_modem_find_by_name(const char *name)
{
	struct modem *modem;
	list_for_each_entry(modem, &uqmid_modems, list) {
		if (!strcmp(name, modem->name))
			return modem;
	}

	return NULL;
}

/* The device fd failed (EOF, read or write error): the modem is gone until
 * the node comes back. The state machine closes the device. */
static void
modem_error_cb(struct qmi_dev *dev, void *data)
{
	struct modem *modem = data;

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_REQ_GONE, NULL);
}

static void
modem_timeout_cb(struct qmi_dev *dev, int service, unsigned int timeouts, void *data)
{
	struct modem *modem = data;

	modem_log(modem, LOGL_ERROR, "Service %d: %u requests in a row timed out", service, timeouts);
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_REQ_RESYNC, NULL);
}

/* (Re)open the device node. Returns 0 on success. */
int
uqmid_modem_open(struct modem *modem)
{
	if (modem->qmi)
		return 0;

	modem->qmi = qmi_device_open(modem, modem->device);
	if (!modem->qmi)
		return -errno;

	modem->qmi->error_cb = modem_error_cb;
	modem->qmi->error_cb_data = modem;
	modem->qmi->timeout_cb = modem_timeout_cb;
	modem->qmi->timeout_cb_data = modem;

	return 0;
}

/* sysfs root for the driver check; tests point UQMID_SYSFS at a fake tree */
static const char *
modem_sysfs_root(void)
{
	const char *root = getenv("UQMID_SYSFS");

	if (root && *root)
		return root;
	/* the fake device has no sysfs entry: test mode skips the check */
	return uqmid_test_mode ? NULL : "/sys";
}

/* Whether the device node is a QMI control node: its USB interface is bound
 * to qmi_wwan. After the modem moves to another USB configuration (MBIM)
 * the same /dev/cdc-wdm0 is an MBIM node, and QMI requests sent there
 * starve the MBIM client. A node whose driver cannot be read (another bus,
 * no sysfs) counts as QMI, as before. */
bool
uqmid_modem_node_is_qmi(const struct modem *modem, char *driver, size_t len)
{
	const char *root = modem_sysfs_root();
	char real[PATH_MAX], path[PATH_MAX], link[PATH_MAX];
	const char *node, *name;
	ssize_t n;

	if (driver && len)
		driver[0] = '\0';
	if (!root)
		return true;
	/* the device may be named through a link (/dev/serial/by-id/...) */
	node = realpath(modem->device, real) ? real : modem->device;
	name = strrchr(node, '/');
	name = name ? name + 1 : node;
	if (snprintf(path, sizeof(path), "%s/class/usbmisc/%s/device/driver",
		     root, name) >= (int)sizeof(path))
		return true;
	n = readlink(path, link, sizeof(link) - 1);
	if (n < 0)
		return true;
	link[n] = '\0';
	name = strrchr(link, '/');
	name = name ? name + 1 : link;
	if (driver && len)
		snprintf(driver, len, "%s", name);
	return !strcmp(name, "qmi_wwan");
}

/* Close the device node right away; every pending request fails with
 * QMI_ERROR_DEVICE_GONE. */
void
uqmid_modem_close(struct modem *modem)
{
	struct qmi_dev *qmi = modem->qmi;

	if (!qmi)
		return;

	/* callbacks run below must not use the device any more */
	modem->qmi = NULL;
	qmi_device_free(qmi);
}

/**
 *
 * @param name an unique name also used by ubus
 * @param device path to the device. /dev/cdc-wdm0
 * @param qmi_over_mbim true if qmi needs to be tunneled over mbim
 * @return 0 on success
 */
int
uqmid_modem_add(const char *name, const char *device, bool qmi_over_mbim)
{
	struct modem *modem;
	int ret;

	/* the name becomes part of the ubus object and of the state machine
	 * ids: printable, no blanks or punctuation such as . or / */
	if (!*name || strlen(name) > UQMID_MODEM_NAME_MAX || !osmo_identifier_valid(name))
		return -EINVAL;

	modem = uqmid_modem_find_by_name(name);
	if (modem)
		return -EALREADY;

	modem = talloc_zero(NULL, struct modem);
	modem->name = talloc_strdup(modem, name);
	modem->device = talloc_strdup(modem, device);
	if (uqmid_modem_open(modem))
		goto err;

	ret = uqmid_ubus_modem_add(modem);
	if (ret)
		goto err;
	modem->sim.use_uim = true;
	modem->wwan.skip_configuration = uqmid_test_mode;
	/* defaults of configure, see docs/ubus-api.md */
	modem->config.roaming = true;
	modem->config.autoconnect = true;
	modem->config.pdp_type = QMI_WDS_PDP_TYPE_IPV4;

	modem->fi = modem_fsm_alloc(modem);
	modem->sim.fi = modem->fi ? sim_fsm_alloc(modem) : NULL;
	if (!modem->sim.fi) {
		if (modem->fi)
			osmo_fsm_inst_free(modem->fi);
		uqmid_ubus_modem_destroy(modem);
		goto err;
	}
	list_add(&modem->list, &uqmid_modems);
	modem_fsm_start(modem);

	return 0;

err:
	if (modem->qmi)
		qmi_device_close(modem->qmi, 0);

	talloc_free(modem);
	return -1;
}


static void
modem_remove_cb(struct qmi_dev *dev, void *data)
{
	struct modem *modem = data;

	osmo_fsm_inst_term(modem->fi, OSMO_FSM_TERM_REGULAR, modem);
	uqmid_ubus_modem_destroy(modem);
	uqmid_cmd_modem_gone(modem);

	list_del(&modem->list);
	talloc_free(modem);
}

int
uqmid_modem_remove(struct modem *modem)
{
	if (!modem)
		return -EINVAL;

	if (!modem->fi)
		return 0;

	if (modem->fi->state == MODEM_ST_DESTROY)
		return 0;

	if (modem->fi->proc.terminating)
		return 0;

	/* the device is gone: nothing to close */
	if (!modem->qmi) {
		modem_remove_cb(NULL, modem);
		return 0;
	}

	/* the device closes once DESTROY released every client */
	modem->qmi->closing_cb = modem_remove_cb;
	modem->qmi->closing_cb_data = modem;
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_REQ_DESTROY, modem);

	return 0;
}

int
uqmid_modem_configured(struct modem *modem, bool new_secret)
{
	/* only stores the settings: the session starts with up */
	modem->config.configured = true;

	/* a SIM that waits for a PIN or PUK tries the new one */
	if (new_secret && modem->sim.fi &&
	    (modem->sim.fi->state == SIM_ST_FAIL_PIN_REQUIRED || modem->sim.fi->state == SIM_ST_FAIL_PUK_REQUIRED))
		osmo_fsm_inst_dispatch(modem->sim.fi, SIM_EV_REQ_CONFIGURED, NULL);
	return 0;
}

/* Ask for a data session. -ENODEV while the device is gone, -EINVAL
 * before configure. */
int
uqmid_modem_up(struct modem *modem)
{
	if (!modem->qmi)
		return -ENODEV;
	if (!modem->config.configured)
		return -EINVAL;

	modem->want_up = true;
	modem->backoff = 0;
	/* like ifup with qmi.sh: look at a missing or broken SIM again */
	if (modem->sim.fi)
		osmo_fsm_inst_dispatch(modem->sim.fi, SIM_EV_REQ_RETRY, NULL);
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_REQ_UP, NULL);
	return 0;
}

/* Stop the data session and keep the modem registered. */
int
uqmid_modem_down(struct modem *modem)
{
	modem->want_up = false;
	modem->renewing = false;
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_REQ_DOWN, NULL);
	return 0;
}

struct modem_reregister_data {
	struct modem *modem;
	uqmid_modem_reregister_cb cb;
	void *cb_data;
};

static void
nas_detach_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem_reregister_data *data = req->cb_data;

	int ret = req->ret;

	if (!data)
		return;
	data->modem->rereg_detaching = false;
	/* detached already (by the network, say): the attach is what it needs */
	if (ret == QMI_PROTOCOL_ERROR_NO_EFFECT)
		ret = 0;
	if (ret)
		modem_log(data->modem, LOGL_ERROR, "Detach failed: %d/%s", ret, uqmid_error_str(ret));
	/* without an answer the modem may have detached, and it does not
	 * attach again by itself: attach in that case too */
	if (!ret || ret == QMI_ERROR_TIMEOUT)
		modem_fsm_detached(data->modem);
	data->cb(data->cb_data, ret);
	free(data);
}

/* Register again with the radio on: detach, and attach once the modem took
 * that. cb gets the modem's answer to the detach; when the modem refuses it,
 * the session stays as it is. -EINVAL while not registered. */
int
uqmid_modem_reregister(struct modem *modem, uqmid_modem_reregister_cb cb, void *cb_data)
{
	struct modem_reregister_data *data;
	struct qmi_service *nas;

	if (!modem->qmi)
		return -ENODEV;
	nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);
	if (!modem_fsm_can_reregister(modem))
		return -EINVAL;
	if (!nas)
		return -ENOENT;

	data = calloc(1, sizeof(*data));
	if (!data)
		return -ENOMEM;
	data->modem = modem;
	data->cb = cb;
	data->cb_data = cb_data;
	modem->rereg_detaching = true;
	modem_log(modem, LOGL_INFO, "Registering again with the radio on");
	/* what can't be sent is answered at once, through the callback */
	tx_nas_attach_detach(modem, nas, nas_detach_cb, QMI_NAS_PS_ATTACH_ACTION_DETACH, data);
	return 0;
}

static void
nas_home_network_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct qmi_nas_get_home_network_response res = {};
	struct modem_reregister_data *data = req->cb_data;
	struct modem *modem;
	int ret = req->ret;

	if (!data)
		return;
	modem = data->modem;
	if (!ret && (!msg || qmi_parse_nas_get_home_network_response(msg, &res) || !res.set.home_network))
		ret = QMI_ERROR_NO_DATA;
	/* the session may have ended while the modem answered */
	if (!ret && !modem_fsm_can_renew(modem))
		ret = QMI_ERROR_NO_DATA;
	if (!ret) {
		/* always three digits, also for a network with a 2-digit MNC */
		snprintf(modem->apn_oi, sizeof(modem->apn_oi), ".mnc%03u.mcc%03u.gprs",
			 res.data.home_network.mnc % 1000u, res.data.home_network.mcc % 1000u);
		if (modem_fsm_apn_has_full_name(modem))
			modem_fsm_renew(modem);
		else
			ret = QMI_PROTOCOL_ERROR_NOT_SUPPORTED;
	}
	data->cb(data->cb_data, ret);
	free(data);
}

/* A new data connection without a new registration, see modem_fsm_renew. cb
 * gets 0 once the old session is being stopped; on an error it stays as it
 * is. -EINVAL without a session, -ENOTSUP when the network refused the APN's
 * full name before. */
int
uqmid_modem_renew(struct modem *modem, uqmid_modem_reregister_cb cb, void *cb_data)
{
	struct modem_reregister_data *data;
	struct qmi_service *nas;

	if (!modem->qmi)
		return -ENODEV;
	if (!modem_fsm_can_renew(modem))
		return -EINVAL;
	if (modem->apn_full_refused)
		return -ENOTSUP;

	/* back to the configured name: nothing to ask */
	if (modem->apn_full) {
		modem_log(modem, LOGL_INFO, "New data connection");
		modem_fsm_renew(modem);
		cb(cb_data, 0);
		return 0;
	}

	nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);
	if (!nas)
		return -ENOENT;
	data = calloc(1, sizeof(*data));
	if (!data)
		return -ENOMEM;
	data->modem = modem;
	data->cb = cb;
	data->cb_data = cb_data;
	modem_log(modem, LOGL_INFO, "New data connection, with the APN's full name");
	uqmi_service_send_simple(nas, qmi_set_nas_get_home_network_request, nas_home_network_cb, data);
	return 0;
}

static void
wds_get_packet_status_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;
	struct qmi_wds_get_packet_service_status_response res = {};

	/* networkstatus has no reply: the result is only logged */
	if (req->ret || !msg) {
		modem_log(modem, LOGL_INFO, "Failed to get packet service status. Status %d/%s.", req->ret,
			  uqmid_error_str(req->ret));
		return;
	}

	ret = qmi_parse_wds_get_packet_service_status_response(msg, &res);
	if (ret) {
		modem_log(modem, LOGL_INFO, "Failed to get packet service status. Failed to parse message");
		return;
	}

	if (!res.set.connection_status) {
		modem_log(modem, LOGL_INFO, "Failed to get packet service status. No connection status");
	}

	modem_log(modem, LOGL_INFO, "Conn Status is %d", res.data.connection_status);

}

struct modem_opmode_data {
	struct modem *modem;
	void *cb_data;
	uqmid_modem_get_opmode_cb cb;
};

static void
modem_get_opmode_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem_opmode_data *data = req->cb_data;
	struct modem *modem;
	int ret = 0;
	struct qmi_dms_get_operating_mode_response res = {};

	if (!data)
		return;

	modem = data->modem;
	/* the ubus request waits for this callback: always answer it */
	if (req->ret || !msg) {
		modem_log(modem, LOGL_INFO, "Failed to get operating mode. Status %d/%s.", req->ret, uqmid_error_str(req->ret));
		data->cb(data->cb_data, req->ret ? req->ret : QMI_ERROR_NO_DATA, 0);
		goto out;
	}

	ret = qmi_parse_dms_get_operating_mode_response(msg, &res);
	if (ret || !res.set.mode) {
		modem_log(modem, LOGL_INFO, "Failed to get operating mode. Failed to parse message");
		data->cb(data->cb_data, ret ? ret : QMI_ERROR_NO_DATA, 0);
		goto out;
	}

	modem_log(modem, LOGL_INFO, "Opmode is %d", res.data.mode);
	data->cb(data->cb_data, 0, res.data.mode);
out:
	free(data);
	return;
}

/* 0 when requests can be sent to the modem now, otherwise the error to
 * answer with: QMI_ERROR_DEVICE_GONE without a device node,
 * QMI_ERROR_TIMEOUT while the modem does not answer (resync, unresponsive) */
int uqmid_modem_reachable(struct modem *modem)
{
	if (!modem->qmi)
		return QMI_ERROR_DEVICE_GONE;

	switch (modem->fi->state) {
	case MODEM_ST_RESYNC:
	case MODEM_ST_UNRESPONSIVE:
		return QMI_ERROR_TIMEOUT;
	default:
		return 0;
	}
}

int
uqmid_modem_get_opmode(struct modem *modem, uqmid_modem_get_opmode_cb cb, void *cb_data)
{
	struct qmi_service *dms = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);
	int err = uqmid_modem_reachable(modem);

	if (err) {
		cb(cb_data, err, 0);
		return err == QMI_ERROR_DEVICE_GONE ? -ENODEV : -ETIMEDOUT;
	}

	if (!dms) {
		cb(cb_data, -ENOENT, 0);
		modem_log(modem, LOGL_ERROR, "Ubus call requested, but dms not available.");
		return -1;
	}

	struct modem_opmode_data *data = calloc(1, sizeof(*data));
	if (!data) {
		cb(cb_data, -ENOMEM, 0);
		return -1;
	}

	data->cb = cb;
	data->cb_data = cb_data;
	data->modem = modem;

	uqmi_service_send_simple(dms, qmi_set_dms_get_operating_mode_request, modem_get_opmode_cb, data);
	return 0;
}

int uqmid_modem_networkstatus(struct modem *modem)
{
	struct qmi_service *wds = uqmi_service_find(modem->qmi, QMI_SERVICE_WDS);
	int err = uqmid_modem_reachable(modem);

	if (err)
		return err == QMI_ERROR_DEVICE_GONE ? -ENODEV : -ETIMEDOUT;

	if (!wds) {
		modem_log(modem, LOGL_ERROR, "Ubus call requested, but wds not available.");
		return -1;
	}

	uqmi_service_send_simple(wds, qmi_set_wds_get_packet_service_status_request, wds_get_packet_status_cb, modem);
	return 0;
}

/* the reason shown as last_error in status and in the state event; NULL
 * clears it */
void uqmid_modem_set_last_error(struct modem *modem, const char *error)
{
	TALLOC_FREE(modem->last_error);
	if (error)
		modem->last_error = talloc_strdup(modem, error);
}

void uqmid_modem_set_error(struct modem *modem, const char *error)
{
	if (modem->state.error) {
		talloc_free(modem->state.error);
	}

	if (error) {
		modem_log(modem, LOGL_ERROR, "failed with %s", error);
		modem->state.error = talloc_strdup(modem, error);
	} else {
		modem->state.error = NULL;
	}
}
