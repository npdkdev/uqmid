/*
 * uqmid -- tiny QMI support implementation
 *
 * LOC: NMEA indications as the nmea event (docs/ubus-api.md, service
 * note "loc").
 *
 * The LOC methods (uqmi/commands-loc.c) run on uqmid's main LOC client, so
 * the modem sends its NMEA indications there, also after the method has
 * replied. The listener is hung on that client when a LOC command runs and
 * goes away with the client (device gone, resync, modem removed), as the
 * modem's LOC session does.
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

#include "loc.h"

/* built once data/qmi-service-loc.json is there (QMI_HAVE_LOC) */
#ifdef QMI_HAVE_LOC

#include <string.h>

#include <libubox/blobmsg.h>

#include "qmi-message.h"

#include "modem.h"
#include "services.h"
#include "ubus.h"

#define QMI_LOC_IND_NMEA 0x0026

static void loc_nmea_ind_cb(struct qmi_service *service, struct qmi_msg *msg, void *data)
{
	struct qmi_loc_nmea_indication res = {};
	struct modem *modem = service->qmi->modem;
	static struct blob_buf b;
	char *s, *end;

	if (qmi_parse_loc_nmea_indication(msg, &res) || !res.data.nmea_string)
		return;

	/* one event per sentence; the string may hold several, each ending
	 * with CR LF */
	for (s = res.data.nmea_string; *s; s = end) {
		end = s + strcspn(s, "\r\n");
		if (end == s) {
			end++;
			continue;
		}
		if (*end)
			*end++ = 0;

		blob_buf_init(&b, 0);
		blobmsg_add_string(&b, "sentence", s);
		uqmid_ubus_modem_event(modem, "nmea", b.head);
	}
}

void uqmid_loc_attach(void)
{
	struct qmi_service *loc;
	struct modem *modem;

	list_for_each_entry(modem, &uqmid_modems, list) {
		loc = uqmi_service_find(modem->qmi, QMI_SERVICE_LOC);
		if (!loc)
			continue;
		/* once per client */
		uqmi_service_remove_indication(loc, QMI_LOC_IND_NMEA, loc_nmea_ind_cb, NULL);
		uqmi_service_register_indication(loc, QMI_LOC_IND_NMEA, loc_nmea_ind_cb, NULL);
	}
}

#endif /* QMI_HAVE_LOC */
