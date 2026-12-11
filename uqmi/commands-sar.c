/*
 * uqmi -- tiny QMI support implementation
 *
 * SAR (0x11): the RF SAR state, see docs/ubus-api.md, "Service `sar`".
 * The messages come from data/qmi-service-sar.json.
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

#ifdef QMI_HAVE_SAR

#include "qmi-message.h"

/* libqmi's QmiSarRfState: 0 is the default state, 1 to 8 the board's */
#define SAR_RF_STATE_MAX 8

static void cmd_sar_get_state_cb(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg)
{
	struct qmi_sar_rf_get_state_response res;

	qmi_parse_sar_rf_get_state_response(msg, &res);
	if (res.set.state)
		blobmsg_add_u32(&status, "state", res.data.state);
}

static enum qmi_cmd_result
cmd_sar_get_state_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	qmi_set_sar_rf_get_state_request(msg);
	return QMI_CMD_REQUEST;
}

#define cmd_sar_set_state_cb no_cb
static enum qmi_cmd_result
cmd_sar_set_state_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	struct qmi_sar_rf_set_state_request sreq = {};

	/* one decimal digit: no sign, space or trailing text */
	if (arg[0] < '0' || arg[0] > '0' + SAR_RF_STATE_MAX || arg[1]) {
		uqmi_add_error("Invalid SAR RF state (0-8)");
		return QMI_CMD_EXIT;
	}

	qmi_set(&sreq, state, arg[0] - '0');
	qmi_set_sar_rf_set_state_request(msg, &sreq);
	return QMI_CMD_REQUEST;
}

#endif /* QMI_HAVE_SAR */
