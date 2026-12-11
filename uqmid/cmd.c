/*
 * uqmid -- tiny QMI support implementation
 *
 * The command engine: runs uqmi command lines inside uqmid and exports
 * them over ubus, as the <service>_<command> methods and the uqmi method
 * (docs/ubus-api.md, "Per-command methods" and "uqmi").
 *
 * A run is the list of steps of one command line. As in uqmi, the option
 * steps run first, in order, then the commands, in order, and the run stops
 * at the first error. Each step runs uqmi's own handler (cmd_table.h): its
 * prepare fills the request, the request goes out on uqmid's client of the
 * service, and the answer goes to the handler's callback.
 *
 * The handlers keep option values in static variables, so one run at a time
 * is executed, for all modems; the others wait in a queue. The variables are
 * put back to their start values before each run.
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

#include <errno.h>
#include <string.h>
#include <time.h>

#include <talloc.h>
#include <libubox/blobmsg.h>
#include <libubox/list.h>
#include <libubox/uloop.h>
#include <libubox/utils.h>
#include <libubus.h>

#include "qmi-message.h"

#include "uqmid.h"
#include "logging.h"
#include "modem.h"
#include "services.h"
#include "ubus.h"
#include "utils.h"

#include "cmd.h"
#include "cmd_table.h"

/* docs/ubus-api.md, Conventions */
#define CMD_TIMEOUT_MS 5000
#define CMD_SCAN_TIMEOUT_MS 30000
#define CMD_MAX_TIMEOUT_MS 120000
/* runs waiting at most; more are refused */
#define CMD_MAX_QUEUED 32

struct cmd_step {
	int idx;
	char *arg;
};

struct cmd_run;

/* a child of the request in flight: tells the run when the request is
 * freed without an answer (its service went away) */
struct cmd_req_guard {
	struct cmd_run *run;
};

#define CMD_RUN_CLIENTS 2

/* a client of its own for one service, for the length of a run */
struct cmd_client {
	int type;
	struct qmi_service *service;
	struct cmd_client_guard *guard;
};

/* talloc child of the service: tells the run when the service goes */
struct cmd_client_guard {
	struct cmd_client *client;
};

struct cmd_run {
	struct list_head list;
	/* NULL once the modem is removed */
	struct modem *modem;
	struct ubus_request_data ureq;

	/* the per-command method's command, or -1 for the uqmi method */
	int method;

	struct cmd_step *steps;
	int n_steps;
	int pos;
	bool options;

	struct cmd_client clients[CMD_RUN_CLIENTS];

	/* timeout_ms of the call: the whole run must end by then */
	unsigned int timeout_ms;
	uint64_t end;

	struct uloop_timeout next;
	struct cmd_req_guard *guard;
	bool started;

	/* uqmi method: the reply under construction */
	struct blob_buf out;
	void *output;
	bool timed_out;
	char *err_text;

	/* per-command method: the command's result, or the error */
	struct blob_attr *result;
	int status;
	char *error;

	/* a job instead of a uqmi run (cmd.h) */
	struct uqmid_cmd_job *job;
};

static LIST_HEAD(queue);
static int n_queued;
static struct cmd_run *current;
static struct blob_buf b;

static void cmd_run_next(struct uloop_timeout *t);
static struct uloop_timeout kick_timer = { .cb = cmd_run_next };

static const char *arg_name(const char *option, char *buf, size_t len)
{
	size_t i;

	for (i = 0; option[i] && i + 1 < len; i++)
		buf[i] = option[i] == '-' ? '_' : option[i];
	buf[i] = 0;

	return buf;
}

static uint64_t now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t) ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int cmd_add_step(struct cmd_run *run, int idx, const char *arg)
{
	struct cmd_step *steps;

	steps = talloc_realloc(run, run->steps, struct cmd_step, run->n_steps + 1);
	if (!steps)
		return -ENOMEM;
	run->steps = steps;
	steps[run->n_steps].idx = idx;
	steps[run->n_steps].arg = arg ? talloc_strdup(run, arg) : NULL;
	run->n_steps++;

	return 0;
}

static int cmd_client_guard_destructor(struct cmd_client_guard *guard)
{
	if (guard->client) {
		guard->client->service = NULL;
		guard->client->guard = NULL;
	}
	return 0;
}

/* release the clients of the run; their requests are over */
static void cmd_run_release_clients(struct cmd_run *run)
{
	int i;

	for (i = 0; i < CMD_RUN_CLIENTS; i++) {
		struct cmd_client *client = &run->clients[i];
		struct qmi_service *service = client->service;

		if (!service)
			continue;
		client->guard->client = NULL;
		client->guard = NULL;
		client->service = NULL;
		uqmi_service_close(service);
	}
}

static int cmd_run_destructor(struct cmd_run *run)
{
	uloop_timeout_cancel(&run->next);
	if (run->guard)
		run->guard->run = NULL;
	cmd_run_release_clients(run);
	blob_buf_free(&run->out);
	return 0;
}

static struct cmd_run *cmd_run_alloc(struct modem *modem, int method)
{
	struct cmd_run *run = talloc_zero(NULL, struct cmd_run);

	if (!run)
		return NULL;

	INIT_LIST_HEAD(&run->list);
	run->modem = modem;
	run->method = method;
	run->status = UBUS_STATUS_OK;
	talloc_set_destructor(run, cmd_run_destructor);

	if (method < 0) {
		blob_buf_init(&run->out, 0);
		run->output = blobmsg_open_array(&run->out, "output");
	}

	return run;
}

/* --- calls from the handlers --------------------------------------------- */

void uqmid_cmd_queue(int idx, char *arg)
{
	if (current)
		cmd_add_step(current, idx, arg);
}

void uqmid_cmd_stderr(const char *text)
{
	if (current)
		current->err_text = talloc_strdup_append(current->err_text, text);
}

/* --- the end of a run ------------------------------------------------------ */

/* reply of a per-command method: the result as docs/ubus-api.md says */
static void cmd_reply_result(struct cmd_run *run)
{
	struct blob_attr *attr = run->result, *cur;
	const char *name;
	size_t rem;

	blob_buf_init(&b, 0);
	name = blobmsg_name(attr);
	if (!*name && blobmsg_type(attr) == BLOBMSG_TYPE_TABLE) {
		blobmsg_for_each_attr(cur, attr, rem)
			blobmsg_add_blob(&b, cur);
	} else {
		blobmsg_add_field(&b, blobmsg_type(attr), *name ? name : "value",
				  blobmsg_data(attr), blobmsg_data_len(attr));
	}
	ubus_send_reply(ubus_ctx, &run->ureq, b.head);
}

static void cmd_run_finish(struct cmd_run *run, bool ok)
{
	if (run->method < 0) {
		blobmsg_close_array(&run->out, run->output);
		blobmsg_add_u8(&run->out, "ok", ok);
		if (run->timed_out)
			blobmsg_add_u8(&run->out, "timed_out", true);
		if (run->err_text)
			blobmsg_add_string(&run->out, "stderr", run->err_text);
		ubus_send_reply(ubus_ctx, &run->ureq, run->out.head);
		ubus_complete_deferred_request(ubus_ctx, &run->ureq, UBUS_STATUS_OK);
	} else if (ok) {
		if (run->result)
			cmd_reply_result(run);
		ubus_complete_deferred_request(ubus_ctx, &run->ureq, UBUS_STATUS_OK);
	} else {
		if (run->error) {
			blob_buf_init(&b, 0);
			blobmsg_add_string(&b, "error", run->error);
			ubus_send_reply(ubus_ctx, &run->ureq, b.head);
		}
		ubus_complete_deferred_request(ubus_ctx, &run->ureq, run->status);
	}

	if (current == run)
		current = NULL;
	talloc_free(run);
	uloop_timeout_set(&kick_timer, 0);
}

/* what a step left in the status buffer goes to the reply */
static void cmd_step_output(struct cmd_run *run, int idx)
{
	struct blob_attr *attr = uqmi_cmd_status();
	void *entry;

	if (!attr)
		return;

	if (run->method < 0) {
		entry = blobmsg_open_table(&run->out, NULL);
		if (*blobmsg_name(attr))
			blobmsg_add_string(&run->out, "name", blobmsg_name(attr));
		blobmsg_add_field(&run->out, blobmsg_type(attr), "value",
				  blobmsg_data(attr), blobmsg_data_len(attr));
		blobmsg_close_table(&run->out, entry);
		return;
	}

	if (idx == run->method) {
		talloc_free(run->result);
		run->result = talloc_memdup(run, attr, blob_pad_len(attr));
	}
}

/* a per-command method failed: ubus status and error text */
static void cmd_fail(struct cmd_run *run, int status, const char *text)
{
	char *end;

	run->status = status;
	if (!text && run->err_text) {
		/* the handler wrote its complaint to stderr, as uqmi does */
		text = run->err_text;
		end = run->err_text + strlen(run->err_text);
		while (end > run->err_text && end[-1] == '\n')
			*--end = 0;
	}
	if (text && *text)
		run->error = talloc_strdup(run, text);
}

/* a step ended with an error; the status buffer holds uqmi's error entry */
static void cmd_step_failed(struct cmd_run *run, int idx, int status)
{
	struct blob_attr *attr = uqmi_cmd_status();

	if (run->method < 0) {
		cmd_step_output(run, idx);
	} else {
		cmd_fail(run, status, attr && blobmsg_type(attr) == BLOBMSG_TYPE_STRING ?
			 blobmsg_get_string(attr) : NULL);
	}
	cmd_run_finish(run, false);
}

/* --- running the steps ----------------------------------------------------- */

static void cmd_step(struct uloop_timeout *t);

static void cmd_schedule(struct cmd_run *run)
{
	run->next.cb = cmd_step;
	uloop_timeout_set(&run->next, 0);
}

static unsigned int cmd_request_timeout(struct cmd_run *run, int idx)
{
	const struct uqmi_cmd_info *c = uqmi_cmd_get(idx);
	uint64_t now;

	if (run->timeout_ms) {
		now = now_ms();
		return run->end > now ? run->end - now : 1;
	}

	if (c->method && !strcmp(c->method, "nas_network_scan"))
		return CMD_SCAN_TIMEOUT_MS;

	return CMD_TIMEOUT_MS;
}

static void cmd_answer(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct cmd_req_guard *guard = req->cb_data;
	struct cmd_run *run = guard->run;
	int ret = req->ret;
	int idx;

	if (!run)
		return;
	guard->run = NULL;
	run->guard = NULL;
	idx = run->steps[run->pos].idx;

	if (!msg && !ret)
		ret = QMI_ERROR_DEVICE_GONE;

	if (!ret) {
		/* an answer with more data than uqmi's 2048 byte parse buffer
		 * holds fails; upstream uqmi aborted */
		qmi_overflow_take();
		uqmi_cmd_answer(idx, msg);
		if (qmi_overflow_take()) {
			uqmi_cmd_status_init();
			uqmi_cmd_add_error("Answer too large");
			cmd_step_failed(run, idx, UBUS_STATUS_UNKNOWN_ERROR);
			return;
		}
		cmd_step_output(run, idx);
		run->pos++;
		cmd_schedule(run);
		return;
	}

	/* the error entry, as uqmi adds it */
	switch (ret) {
	case QMI_ERROR_TIMEOUT:
		/* uqmi says "Request timed out" on stderr (the client does)
		 * and its cancelled request ends with "Unknown error" */
		run->timed_out = true;
		uqmi_cmd_add_error(qmi_get_error_str(QMI_ERROR_CANCELLED));
		if (run->method >= 0) {
			cmd_fail(run, UBUS_STATUS_TIMEOUT, uqmid_error_str(ret));
			cmd_run_finish(run, false);
			return;
		}
		break;
	case QMI_ERROR_DEVICE_GONE:
		uqmi_cmd_add_error(uqmid_error_str(ret));
		if (run->method >= 0) {
			cmd_fail(run, UBUS_STATUS_CONNECTION_FAILED, uqmid_error_str(ret));
			cmd_run_finish(run, false);
			return;
		}
		break;
	default:
		/* never sent: no client id for the service */
		if (!msg && !req->tid)
			uqmi_cmd_add_error("Failed to connect to service");
		else
			uqmi_cmd_add_error(uqmid_error_str(ret));
		break;
	}

	cmd_step_failed(run, idx, UBUS_STATUS_UNKNOWN_ERROR);
}

static int cmd_guard_destructor(struct cmd_req_guard *guard)
{
	struct cmd_run *run = guard->run;

	/* the request went away without an answer */
	if (run) {
		run->guard = NULL;
		run->next.cb = cmd_step;
		run->modem = NULL;
		uloop_timeout_set(&run->next, 0);
	}
	return 0;
}

/* does any step of the run change the state of its client of this type? */
static bool cmd_run_needs_own_client(struct cmd_run *run, int type)
{
	int i;

	for (i = 0; i < run->n_steps; i++) {
		const struct uqmi_cmd_info *c = uqmi_cmd_get(run->steps[i].idx);

		if (c->type == type && c->own_client)
			return true;
	}
	return false;
}

/*
 * The client a step is sent on: uqmid's main client of the service, or,
 * when a step of the run changes the state of its client (the IP family
 * of a WDS client, ...), a new client that is released when the run ends,
 * as uqmi's client was released when uqmi exited.
 */
static struct qmi_service *cmd_service(struct cmd_run *run, struct qmi_dev *qmi, int type)
{
	struct cmd_client *client = NULL;
	struct qmi_service *service;
	int i;

	if (type == QMI_SERVICE_CTL)
		return qmi->ctrl;
	if (!cmd_run_needs_own_client(run, type))
		return uqmi_service_find_or_init(qmi, type);

	for (i = 0; i < CMD_RUN_CLIENTS; i++) {
		if (run->clients[i].service && run->clients[i].type == type)
			return run->clients[i].service;
		if (!run->clients[i].service && !client)
			client = &run->clients[i];
	}
	if (!client)
		return NULL;

	service = uqmi_service_create(qmi, type);
	if (!service)
		return NULL;
	service->run_client = true;
	client->guard = talloc_zero(service, struct cmd_client_guard);
	if (!client->guard) {
		uqmi_service_close(service);
		return NULL;
	}
	client->guard->client = client;
	talloc_set_destructor(client->guard, cmd_client_guard_destructor);
	client->type = type;
	client->service = service;

	return service;
}

static int cmd_send(struct cmd_run *run, int idx, char *arg)
{
	const struct uqmi_cmd_info *c = uqmi_cmd_get(idx);
	struct qmi_dev *qmi = run->modem->qmi;
	struct qmi_service *service;
	struct qmi_request *req;
	struct cmd_req_guard *guard;
	enum uqmi_step res;
	void *msg;

	service = cmd_service(run, qmi, c->type);
	if (!service) {
		uqmi_cmd_add_error("Failed to connect to service");
		return -1;
	}

	req = talloc_zero(service, struct qmi_request);
	msg = req ? talloc_zero_size(req, UQMI_CMD_MSG_LEN) : NULL;
	guard = msg ? talloc_zero(req, struct cmd_req_guard) : NULL;
	if (!guard) {
		talloc_free(req);
		uqmi_cmd_add_error("Out of memory");
		return -1;
	}

	/* a request that does not fit (a TLV beyond uqmi's 2048 byte buffer,
	 * the TLVs beyond the message) is refused; upstream uqmi aborted */
	qmi_overflow_take();
	qmi_msg_set_end((uint8_t *) msg + UQMI_CMD_MSG_LEN);
	res = uqmi_cmd_prepare(idx, msg, arg);
	qmi_msg_set_end(NULL);
	if (qmi_overflow_take() && res == UQMI_STEP_REQUEST) {
		uqmi_cmd_status_init();
		uqmi_cmd_add_error("Invalid argument");
		res = UQMI_STEP_EXIT;
	}
	if (res != UQMI_STEP_REQUEST) {
		talloc_free(req);
		return res;
	}

	guard->run = run;
	talloc_set_destructor(guard, cmd_guard_destructor);
	run->guard = guard;

	req->msg = msg;
	req->cb = cmd_answer;
	req->cb_data = guard;
	req->timeout_ms = cmd_request_timeout(run, idx);
	uqmi_service_send_msg(service, req);

	return UQMI_STEP_REQUEST;
}

static void cmd_step(struct uloop_timeout *t)
{
	struct cmd_run *run = container_of(t, struct cmd_run, next);
	const struct uqmi_cmd_info *c;
	static char optbuf[UQMI_CMD_MSG_LEN];
	char *arg;
	int i, idx, res;

	while (1) {
		if (run->pos >= run->n_steps) {
			if (!run->options) {
				cmd_run_finish(run, true);
				return;
			}
			run->options = false;
			run->pos = 0;

			/* a hidden command (nas_set_system_selection) runs only
			 * when its options queued it */
			if (run->method >= 0) {
				for (i = 0; i < run->n_steps; i++)
					if (run->steps[i].idx == run->method)
						break;
				if (i == run->n_steps) {
					cmd_fail(run, UBUS_STATUS_INVALID_ARGUMENT, "Missing argument");
					cmd_run_finish(run, false);
					return;
				}
			}
			continue;
		}

		/* a step may add steps (and move the array): keep copies */
		idx = run->steps[run->pos].idx;
		arg = run->steps[run->pos].arg;
		c = uqmi_cmd_get(idx);
		if ((c->type == UQMI_CMD_OPTION) != run->options) {
			run->pos++;
			continue;
		}

		uqmi_cmd_status_init();

		if (c->type == UQMI_CMD_OPTION) {
			res = uqmi_cmd_prepare(idx, optbuf, arg);
		} else if (!run->modem || uqmid_modem_reachable(run->modem)) {
			int err = run->modem ? uqmid_modem_reachable(run->modem) : QMI_ERROR_DEVICE_GONE;

			uqmi_cmd_add_error(uqmid_error_str(err));
			cmd_step_failed(run, idx, err == QMI_ERROR_TIMEOUT ?
					UBUS_STATUS_TIMEOUT : UBUS_STATUS_CONNECTION_FAILED);
			return;
		} else {
			res = cmd_send(run, idx, arg);
			if (res == UQMI_STEP_REQUEST)
				return;
			if (res < 0) {
				cmd_step_failed(run, idx, UBUS_STATUS_UNKNOWN_ERROR);
				return;
			}
		}

		if (res == UQMI_STEP_DONE) {
			cmd_step_output(run, idx);
			run->pos++;
			continue;
		}

		/* prepare refused: uqmi's argument check */
		cmd_step_failed(run, idx, UBUS_STATUS_INVALID_ARGUMENT);
		return;
	}
}

static void cmd_run_next(struct uloop_timeout *t)
{
	struct cmd_run *run;

	if (current || list_empty(&queue))
		return;

	run = list_first_entry(&queue, struct cmd_run, list);
	list_del_init(&run->list);
	n_queued--;

	current = run;
	run->started = true;
	if (run->job) {
		run->job->start(run->job);
		return;
	}
	run->options = true;
	run->pos = 0;
	if (run->timeout_ms)
		run->end = now_ms() + run->timeout_ms;
	uqmi_cmd_state_reset();
	cmd_schedule(run);
}

/*
 * A guard against huge ubus calls only: what does not fit in a request is
 * refused when the request is built (cmd_send). The longest uqmi argument
 * is an APDU, 2048 hex digits.
 */
#define CMD_MAX_ARG	4096

static bool cmd_args_fit(struct cmd_run *run)
{
	int i;

	for (i = 0; i < run->n_steps; i++)
		if (run->steps[i].arg && strlen(run->steps[i].arg) > CMD_MAX_ARG)
			return false;
	return true;
}

static int cmd_run_queue(struct ubus_context *ctx, struct ubus_request_data *req, struct cmd_run *run)
{
	if (!cmd_args_fit(run)) {
		int ret = UBUS_STATUS_INVALID_ARGUMENT;

		if (run->method < 0) {
			/* as a refused command: ok false, the error as the only entry */
			void *entry = blobmsg_open_table(&run->out, NULL);

			blobmsg_add_string(&run->out, "value", "Invalid argument");
			blobmsg_close_table(&run->out, entry);
			blobmsg_close_array(&run->out, run->output);
			blobmsg_add_u8(&run->out, "ok", false);
			ubus_send_reply(ctx, req, run->out.head);
			ret = UBUS_STATUS_OK;
		} else {
			blob_buf_init(&b, 0);
			blobmsg_add_string(&b, "error", "Invalid argument");
			ubus_send_reply(ctx, req, b.head);
		}
		talloc_free(run);
		return ret;
	}

	if (n_queued >= CMD_MAX_QUEUED) {
		talloc_free(run);
		blob_buf_init(&b, 0);
		blobmsg_add_string(&b, "error", "Too many requests");
		ubus_send_reply(ctx, req, b.head);
		return UBUS_STATUS_UNKNOWN_ERROR;
	}

	ubus_defer_request(ctx, req, &run->ureq);
	list_add_tail(&run->list, &queue);
	n_queued++;
	uloop_timeout_set(&kick_timer, 0);

	return UBUS_STATUS_OK;
}

void uqmid_cmd_modem_gone(struct modem *modem)
{
	struct cmd_run *run, *tmp;

	list_for_each_entry_safe(run, tmp, &queue, list) {
		if (run->modem != modem)
			continue;
		run->modem = NULL;
		/* a job finds out at its turn */
		if (run->job) {
			run->job->modem = NULL;
			continue;
		}
		list_del_init(&run->list);
		n_queued--;
		if (run->method < 0) {
			/* nothing ran: the call itself fails */
			run->method = 0;
			blob_buf_free(&run->out);
		}
		cmd_fail(run, UBUS_STATUS_CONNECTION_FAILED, uqmid_error_str(QMI_ERROR_DEVICE_GONE));
		cmd_run_finish(run, false);
	}

	/* the running one fails at its next step */
	if (current && current->modem == modem) {
		current->modem = NULL;
		if (current->job)
			current->job->modem = NULL;
	}
}

int uqmid_cmd_job_queue(struct uqmid_cmd_job *job)
{
	struct cmd_run *run;

	if (n_queued >= CMD_MAX_QUEUED)
		return -EBUSY;
	run = cmd_run_alloc(job->modem, 0);
	if (!run)
		return -ENOMEM;
	run->job = job;
	job->run = run;
	list_add_tail(&run->list, &queue);
	n_queued++;
	uloop_timeout_set(&kick_timer, 0);

	return 0;
}

void uqmid_cmd_job_done(struct uqmid_cmd_job *job)
{
	struct cmd_run *run = job->run;

	if (!list_empty(&run->list)) {
		list_del(&run->list);
		n_queued--;
	}
	if (current == run)
		current = NULL;
	talloc_free(run);
	uloop_timeout_set(&kick_timer, 0);
}

/* --- ubus ------------------------------------------------------------------ */

static int cmd_reply_error(struct ubus_context *ctx, struct ubus_request_data *req,
			   int status, const char *text)
{
	blob_buf_init(&b, 0);
	blobmsg_add_string(&b, "error", text);
	ubus_send_reply(ctx, req, b.head);
	return status;
}

/* modem state that fails a call before anything runs */
static int cmd_check_modem(struct ubus_context *ctx, struct ubus_request_data *req, struct modem *modem)
{
	int err = uqmid_modem_reachable(modem);

	if (err == QMI_ERROR_DEVICE_GONE)
		return cmd_reply_error(ctx, req, UBUS_STATUS_CONNECTION_FAILED, uqmid_error_str(err));
	if (err)
		return cmd_reply_error(ctx, req, UBUS_STATUS_TIMEOUT, uqmid_error_str(err));

	return 0;
}

static int cmd_get_timeout(struct blob_attr *attr, unsigned int *timeout_ms)
{
	uint32_t ms;

	if (blobmsg_type(attr) != BLOBMSG_TYPE_INT32)
		return -1;
	ms = blobmsg_get_u32(attr);
	if (!ms || ms > CMD_MAX_TIMEOUT_MS)
		return -1;
	*timeout_ms = ms;

	return 0;
}

/* the option of a service by its argument name */
static int cmd_find_option(const char *service, const char *name)
{
	const struct uqmi_cmd_info *c;
	char buf[64];
	int i;

	for (i = 0; i < uqmi_cmd_count(); i++) {
		c = uqmi_cmd_get(i);
		if (c->type != UQMI_CMD_OPTION || c->refused || strcmp(c->service, service))
			continue;
		if (!strcmp(arg_name(c->option, buf, sizeof(buf)), name))
			return i;
	}

	return -1;
}

static int cmd_find_method(const char *method)
{
	const struct uqmi_cmd_info *c;
	int i;

	for (i = 0; i < uqmi_cmd_count(); i++) {
		c = uqmi_cmd_get(i);
		if (c->method && !strcmp(c->method, method))
			return i;
	}

	return -1;
}

/* ubus call uqmid.modem.<name> <service>_<command> {"value": ..., <options>} */
static int cmd_handle_method(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			     const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	const struct uqmi_cmd_info *c;
	struct blob_attr *cur;
	struct cmd_run *run;
	const char *value = NULL;
	size_t rem;
	int idx, opt, ret;

	idx = cmd_find_method(method);
	if (idx < 0)
		return UBUS_STATUS_METHOD_NOT_FOUND;
	c = uqmi_cmd_get(idx);

	run = cmd_run_alloc(modem, idx);
	if (!run)
		return UBUS_STATUS_NO_MEMORY;

	blobmsg_for_each_attr(cur, msg, rem) {
		const char *name = blobmsg_name(cur);

		if (!strcmp(name, "value")) {
			if (!c->has_arg || blobmsg_type(cur) != BLOBMSG_TYPE_STRING)
				goto invalid;
			value = blobmsg_get_string(cur);
			continue;
		}

		if (!strcmp(name, "timeout_ms")) {
			if (cmd_get_timeout(cur, &run->timeout_ms))
				goto invalid;
			continue;
		}

		opt = cmd_find_option(c->service, name);
		if (opt < 0)
			goto invalid;

		if (uqmi_cmd_get(opt)->has_arg) {
			if (blobmsg_type(cur) != BLOBMSG_TYPE_STRING)
				goto invalid;
			cmd_add_step(run, opt, blobmsg_get_string(cur));
		} else {
			if (blobmsg_type(cur) != BLOBMSG_TYPE_BOOL)
				goto invalid;
			if (blobmsg_get_bool(cur))
				cmd_add_step(run, opt, NULL);
		}
	}

	if (c->has_arg && !value) {
		talloc_free(run);
		return cmd_reply_error(ctx, req, UBUS_STATUS_INVALID_ARGUMENT, "Missing argument 'value'");
	}

	/* a hidden command is queued by its options */
	if (!c->hidden)
		cmd_add_step(run, idx, value);

	ret = cmd_check_modem(ctx, req, modem);
	if (ret) {
		talloc_free(run);
		return ret;
	}

	return cmd_run_queue(ctx, req, run);

invalid:
	talloc_free(run);
	return UBUS_STATUS_INVALID_ARGUMENT;
}

struct cmd_parse {
	struct cmd_run *run;
	const char *refused;
};

static void cmd_parse_add(void *ctx, int idx, char *arg)
{
	struct cmd_parse *p = ctx;
	const struct uqmi_cmd_info *c = uqmi_cmd_get(idx);

	if (c->refused && !p->refused)
		p->refused = c->refused;
	cmd_add_step(p->run, idx, arg);
}

enum {
	UQMI_ARGS,
	UQMI_TIMEOUT,
	__UQMI_MAX,
};

static const struct blobmsg_policy uqmi_policy[__UQMI_MAX] = {
	[UQMI_ARGS] = { .name = "args", .type = BLOBMSG_TYPE_ARRAY },
	[UQMI_TIMEOUT] = { .name = "timeout_ms", .type = BLOBMSG_TYPE_INT32 },
};

/* ubus call uqmid.modem.<name> uqmi {"args": [...]} */
static int cmd_handle_uqmi(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
			   const char *method, struct blob_attr *msg)
{
	struct modem *modem = container_of(obj, struct modem, ubus);
	struct blob_attr *tb[__UQMI_MAX], *cur;
	struct cmd_parse p = {};
	struct cmd_run *run;
	char err[128];
	char **argv;
	int argc = 1, ret;
	size_t rem;

	blobmsg_parse(uqmi_policy, __UQMI_MAX, tb, blob_data(msg), blob_len(msg));
	if (!tb[UQMI_ARGS] || blobmsg_check_array(tb[UQMI_ARGS], BLOBMSG_TYPE_STRING) < 0)
		return UBUS_STATUS_INVALID_ARGUMENT;

	run = cmd_run_alloc(modem, -1);
	if (!run)
		return UBUS_STATUS_NO_MEMORY;

	if (tb[UQMI_TIMEOUT] && cmd_get_timeout(tb[UQMI_TIMEOUT], &run->timeout_ms)) {
		talloc_free(run);
		return UBUS_STATUS_INVALID_ARGUMENT;
	}

	argv = talloc_zero_array(run, char *, blobmsg_check_array(tb[UQMI_ARGS], BLOBMSG_TYPE_STRING) + 2);
	if (!argv) {
		talloc_free(run);
		return UBUS_STATUS_NO_MEMORY;
	}
	argv[0] = "uqmi";
	blobmsg_for_each_attr(cur, tb[UQMI_ARGS], rem)
		argv[argc++] = talloc_strdup(argv, blobmsg_get_string(cur));

	p.run = run;
	ret = uqmi_cmd_parse(argc, argv, cmd_parse_add, &p, err, sizeof(err));
	if (ret || p.refused) {
		/*
		 * nothing is sent. A refused command: ok false with the refusal
		 * as the only entry, as uqmi prints an error. A getopt error:
		 * no output and the message in "usage"; uqmi printed it and its
		 * usage text on stderr and exited 1, the client does the same.
		 */
		if (!ret) {
			void *entry = blobmsg_open_table(&run->out, NULL);

			blobmsg_add_string(&run->out, "value", p.refused);
			blobmsg_close_table(&run->out, entry);
		}
		blobmsg_close_array(&run->out, run->output);
		blobmsg_add_u8(&run->out, "ok", false);
		if (ret)
			blobmsg_add_string(&run->out, "usage", err);
		ubus_send_reply(ctx, req, run->out.head);
		talloc_free(run);
		return UBUS_STATUS_OK;
	}

	ret = cmd_check_modem(ctx, req, modem);
	if (ret) {
		talloc_free(run);
		return ret;
	}

	return cmd_run_queue(ctx, req, run);
}

/* --- method table ---------------------------------------------------------- */

static struct ubus_method *methods;
static int n_methods;

/* per service: [value, timeout_ms, options...]; a method without value
 * uses the policy from timeout_ms on */
struct cmd_service_policy {
	const char *service;
	struct blobmsg_policy *policy;
	int n;
};

/* one per service that has methods (7 in phase 2; SAR, LOC and TMD come
 * in phase 4), and the end marker */
static struct cmd_service_policy policies[16];

static struct cmd_service_policy *cmd_service_policy(const char *service)
{
	const struct uqmi_cmd_info *c;
	struct cmd_service_policy *p;
	char buf[64];
	int i, n = 2;

	for (p = policies; p->service; p++)
		if (!strcmp(p->service, service))
			return p;
	if (p - policies >= ARRAY_SIZE(policies) - 1)
		return NULL;

	for (i = 0; i < uqmi_cmd_count(); i++) {
		c = uqmi_cmd_get(i);
		if (c->type == UQMI_CMD_OPTION && !c->refused && !strcmp(c->service, service))
			n++;
	}

	p->policy = talloc_zero_array(NULL, struct blobmsg_policy, n);
	if (!p->policy)
		return NULL;
	p->service = service;
	p->policy[0].name = "value";
	p->policy[0].type = BLOBMSG_TYPE_STRING;
	p->policy[1].name = "timeout_ms";
	p->policy[1].type = BLOBMSG_TYPE_INT32;
	p->n = 2;
	for (i = 0; i < uqmi_cmd_count(); i++) {
		c = uqmi_cmd_get(i);
		if (c->type != UQMI_CMD_OPTION || c->refused || strcmp(c->service, service))
			continue;
		p->policy[p->n].name = talloc_strdup(p->policy, arg_name(c->option, buf, sizeof(buf)));
		p->policy[p->n].type = c->has_arg ? BLOBMSG_TYPE_STRING : BLOBMSG_TYPE_BOOL;
		p->n++;
	}

	return p;
}

int uqmid_cmd_init(void)
{
	const struct uqmi_cmd_info *c;
	struct cmd_service_policy *p;
	struct ubus_method *m;
	int i;

	/* the start values of the handlers' variables */
	uqmi_cmd_state_reset();

	methods = talloc_zero_array(NULL, struct ubus_method, uqmi_cmd_count() + 1);
	if (!methods)
		return -ENOMEM;

	for (i = 0; i < uqmi_cmd_count(); i++) {
		c = uqmi_cmd_get(i);
		if (!c->method)
			continue;
		p = cmd_service_policy(c->service);
		if (!p)
			return -ENOMEM;

		m = &methods[n_methods++];
		m->name = c->method;
		m->handler = cmd_handle_method;
		m->policy = c->has_arg ? p->policy : p->policy + 1;
		m->n_policy = c->has_arg ? p->n : p->n - 1;
	}

	m = &methods[n_methods++];
	m->name = "uqmi";
	m->handler = cmd_handle_uqmi;
	m->policy = uqmi_policy;
	m->n_policy = __UQMI_MAX;

	return 0;
}

int uqmid_cmd_methods(const struct ubus_method **out)
{
	*out = methods;
	return n_methods;
}
