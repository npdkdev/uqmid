/*
 * uqmi -- tiny QMI support implementation
 *
 * Thermal Mitigation Device service (TMD, 0x18): the mitigation devices of
 * the modem (power amplifier, modem processor, ...) and their levels, as
 * docs/ubus-api.md describes them (service note "tmd").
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

#include "qmi-message.h"

/* the longest device id the service takes */
#define TMD_DEVICE_ID_MAX 32

static enum qmi_cmd_result
cmd_tmd_get_devices_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	qmi_set_tmd_get_mitigation_device_list_request(msg);
	return QMI_CMD_REQUEST;
}

static void
cmd_tmd_get_devices_cb(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg)
{
	struct qmi_tmd_get_mitigation_device_list_response res;
	void *t, *c;
	unsigned int i;

	/* a list cut short ends at the last whole entry (the parser says so
	 * on stderr) */
	qmi_parse_tmd_get_mitigation_device_list_response(msg, &res);

	t = blobmsg_open_table(&status, NULL);

	c = blobmsg_open_array(&status, "devices");
	for (i = 0; i < res.data.mitigation_device_list_n; i++)
		blobmsg_add_string(&status, NULL, res.data.mitigation_device_list[i].id);
	blobmsg_close_array(&status, c);

	/* a device id can appear twice in a list; blobmsg keeps both */
	c = blobmsg_open_table(&status, "max_level");
	for (i = 0; i < res.data.mitigation_device_list_n; i++)
		blobmsg_add_u32(&status, res.data.mitigation_device_list[i].id,
				res.data.mitigation_device_list[i].max_level);
	blobmsg_close_table(&status, c);

	blobmsg_close_table(&status, t);
}

static enum qmi_cmd_result
cmd_tmd_get_level_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	struct qmi_tmd_get_mitigation_level_request mreq = {
		QMI_INIT_PTR(mitigation_device, arg),
	};
	size_t len = strlen(arg);

	if (!len || len > TMD_DEVICE_ID_MAX) {
		uqmi_add_error("Invalid device id (1 to 32 characters)");
		return QMI_CMD_EXIT;
	}

	qmi_set_tmd_get_mitigation_level_request(msg, &mreq);
	return QMI_CMD_REQUEST;
}

static void
cmd_tmd_get_level_cb(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg)
{
	struct qmi_tmd_get_mitigation_level_response res;
	void *t;

	qmi_parse_tmd_get_mitigation_level_response(msg, &res);

	t = blobmsg_open_table(&status, NULL);
	if (res.set.current_level)
		blobmsg_add_u32(&status, "level", res.data.current_level);
	if (res.set.requested_level)
		blobmsg_add_u32(&status, "mitigation", res.data.requested_level);
	blobmsg_close_table(&status, t);
}
