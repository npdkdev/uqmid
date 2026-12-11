/*
 * uqmid -- tiny QMI support implementation
 *
 * The command engine: uqmi commands over ubus (uqmid/cmd.c).
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version.
 */

#ifndef __UQMID_CMD_H
#define __UQMID_CMD_H

struct modem;
struct ubus_method;

/*
 * A job: work other than a uqmi run that takes its turn in the queue of
 * runs, so that it never runs in the middle of one (uqmid/request.c).
 * start() is called when its turn comes; the job then ends with
 * uqmid_cmd_job_done(). modem is set to NULL when the modem is removed
 * (while the job waits, or while it runs).
 */
struct uqmid_cmd_job {
	void (*start)(struct uqmid_cmd_job *job);
	struct modem *modem;
	/* private to cmd.c */
	void *run;
};

/* 0, or -EBUSY when too many runs wait ("Too many requests") */
int uqmid_cmd_job_queue(struct uqmid_cmd_job *job);
void uqmid_cmd_job_done(struct uqmid_cmd_job *job);

int uqmid_cmd_init(void);
/* the <service>_<command> methods and the uqmi method of a modem object */
int uqmid_cmd_methods(const struct ubus_method **methods);
/* the modem is being removed: fail its calls */
void uqmid_cmd_modem_gone(struct modem *modem);

#endif /* __UQMID_CMD_H */
