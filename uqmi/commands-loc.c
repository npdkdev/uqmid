/*
 * uqmi -- tiny QMI support implementation
 *
 * LOC (location, GNSS) commands, added for uqmid (docs/ubus-api.md,
 * service note "loc"). Upstream uqmi has no LOC commands.
 *
 * --loc-start and --loc-stop each send two requests: the event
 * registration, then the start or the stop. The answer to the first queues
 * the same command again with LOC_SECOND as its argument (the commands
 * take no argument from the command line), and that step sends the second.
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

/* built once data/qmi-service-loc.json is there, see commands-loc.h */
#ifdef QMI_HAVE_LOC

#include <stdlib.h>

#include "qmi-message.h"

/* the LOC event mask bit for NMEA reports, and the one session uqmid uses */
#define LOC_EVENT_NMEA		(1ULL << 2)
#define LOC_SESSION_ID		1
#define LOC_FIX_PERIODIC	1
#define LOC_INTERVAL_MIN	100
#define LOC_INTERVAL_MAX	3600000

/* the argument of the second step (read only, never written) */
#define LOC_SECOND ((char *) "second")

/*
 * uqmid: hang its NMEA listener on uqmid's LOC client before the events
 * are registered (uqmid/loc.c). uqmi has no listener: the weak reference
 * stays NULL there.
 */
extern void uqmid_loc_attach(void) __attribute__((weak));

static struct {
	uint32_t interval_ms;
	/* the step in flight sends the event registration */
	bool registering;
} loc_state UQMI_CMD_STATE = {
	.interval_ms = 1000,
};

#define cmd_loc_interval_ms_cb no_cb
static enum qmi_cmd_result
cmd_loc_interval_ms_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	unsigned long val;
	char *end;

	/* digits only: strtoul would take a sign or leading blanks */
	if (*arg < '0' || *arg > '9')
		goto invalid;
	val = strtoul(arg, &end, 10);
	if (*end || val < LOC_INTERVAL_MIN || val > LOC_INTERVAL_MAX)
		goto invalid;

	loc_state.interval_ms = val;
	return QMI_CMD_DONE;

invalid:
	uqmi_add_error("Invalid interval (100-3600000 ms)");
	return QMI_CMD_EXIT;
}

static void
cmd_loc_register_events(struct qmi_msg *msg, uint64_t mask)
{
	struct qmi_loc_register_events_request ereq = {
		QMI_INIT(event_registration_mask, mask),
	};

	qmi_set_loc_register_events_request(msg, &ereq);
	loc_state.registering = true;
}

/* the answer to a step: the registration queues the second step */
static void
cmd_loc_answer(int cmd)
{
	if (!loc_state.registering)
		return;

	loc_state.registering = false;
	uqmi_add_command(LOC_SECOND, cmd);
}

static void
cmd_loc_start_cb(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg)
{
	cmd_loc_answer(__UQMI_COMMAND_loc_start);
}

static enum qmi_cmd_result
cmd_loc_start_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	struct qmi_loc_start_request sreq = {
		QMI_INIT(session_id, LOC_SESSION_ID),
		QMI_INIT(fix_recurrence_type, LOC_FIX_PERIODIC),
		QMI_INIT(minimum_interval_between_position_reports, loc_state.interval_ms),
	};

	if (!arg) {
		if (uqmid_loc_attach)
			uqmid_loc_attach();
		cmd_loc_register_events(msg, LOC_EVENT_NMEA);
		return QMI_CMD_REQUEST;
	}

	qmi_set_loc_start_request(msg, &sreq);
	return QMI_CMD_REQUEST;
}

static void
cmd_loc_stop_cb(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg)
{
	cmd_loc_answer(__UQMI_COMMAND_loc_stop);
}

static enum qmi_cmd_result
cmd_loc_stop_prepare(struct qmi_dev *qmi, struct qmi_request *req, struct qmi_msg *msg, char *arg)
{
	struct qmi_loc_stop_request sreq = {
		QMI_INIT(session_id, LOC_SESSION_ID),
	};

	/* the events go first: they end even when the modem refuses the stop */
	if (!arg) {
		cmd_loc_register_events(msg, 0);
		return QMI_CMD_REQUEST;
	}

	qmi_set_loc_stop_request(msg, &sreq);
	return QMI_CMD_REQUEST;
}

#endif /* QMI_HAVE_LOC */
