
#include <arpa/inet.h>
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#include "osmocom/fsm.h"
#include "osmocom/utils.h"

#include "qmi-enums-dms.h"
#include "qmi-errors.h"
#include "sim_fsm.h"
#include "talloc.h"

#include "qmi-struct.h"
#include "qmi-enums.h"
#include "qmi-message.h"
#include "qmi-enums-uim.h"

#include "uqmid.h"
#include "logging.h"
#include "utils.h"

#include "modem.h"
#include "modem_fsm.h"
#include "modem_tx.h"
#include "services.h"
#include "wwan.h"
#include "ubus.h"
#include "events.h"

#define S(x) (1 << (x))

/* Timeouts periods in seconds */
#define T_GET_VERSION_S 5
/* longer than the request timeout, so the CTL sync request decides */
#define T_SYNC_S 7
/* default timeout */
#define T_DEFAULT_S 5
/* how often to look for the device node while the modem is gone */
#define T_GONE_POLL_S 1
/* how often to try a CTL sync while the modem does not answer */
#define T_UNRESPONSIVE_RETRY_S 30
/* how long to wait before asking for the operating mode again */
#define T_RETRY_S 5
/* longest wait between reconnects after the session failed or dropped */
#define T_RECONNECT_MAX_S 64
/* LIVE reads the current settings this often, to notice a session that the
 * modem set up again with other addresses without telling */
#define T_SESSION_CHECK_S 30
/* ... and this long after an indication that may mean such a change */
#define T_CHECK_SOON_S 3
/* STOP_IFACE waits this long for the stop network answers */
#define T_STOP_IFACE_S 10
/* REREGISTER asks this often whether the modem is attached (its indication
 * comes sooner; an attach the modem refused is sent again then), attaches
 * once more after the second time, and takes the radio off and on after the
 * third */
#define T_REREGISTER_POLL_S 1
#define T_REREGISTER_AGAIN_S 8
#define T_REREGISTER_MAX_S 16
/* starts of a family that had no service, while the other one came up */
#define START_RETRIES_MAX 3
/* a start without service is tried again on "registered" up to this backoff */
#define T_NO_SERVICE_BACKOFF_S 4
#define QMI_WDA_SET_DATA_FORMAT 0x0020

/* Timeout number */

enum {
	N_RESEND = 1,
	N_FAILURE,
	N_DESTROY,
	N_REOPEN,
	N_RESYNC,
	N_RECONNECT,
};

/* every state but DESTROY can lose the device or need a resync */
#define LIFECYCLE_STATES (S(MODEM_ST_GONE) | S(MODEM_ST_RESYNC) | S(MODEM_ST_UNRESPONSIVE) | S(MODEM_ST_DESTROY))

static const struct value_string modem_event_names[] = {
	{ MODEM_EV_REQ_START,			"REQ_START" },
	{ MODEM_EV_REQ_DESTROY,			"REQ_DESTROY" },
	{ MODEM_EV_RX_SYNC,			"RX_SYNC" },
	{ MODEM_EV_RX_VERSION,			"RX_VERSION" },
	{ MODEM_EV_RX_MODEL,			"RX_MODEL" },
	{ MODEM_EV_RX_MANUFACTURER,		"RX_MANUFACTURER" },
	{ MODEM_EV_RX_REVISION,			"RX_REVISION" },

	{ MODEM_EV_RX_POWEROFF,			"RX_POWEROFF" },
	{ MODEM_EV_RX_POWERON,			"RX_POWERON" },
	{ MODEM_EV_RX_POWERSET,			"RX_POWERSET" },

	{ MODEM_EV_REQ_SIM_TERM,		"RX_SIM_TERM" },
	{ MODEM_EV_REQ_SIM_READY,		"RX_SIM_READY" },

	{ MODEM_EV_RX_GET_PROFILE_LIST,		"RX_GET_PROFILE_LIST" },
	{ MODEM_EV_RX_MODIFIED_PROFILE,		"RX_MODIFIED_PROFILE" },

	{ MODEM_EV_RX_SEARCHING,		"RX_SEARCHING" },
	{ MODEM_EV_RX_UNREGISTERED,		"RX_UNREGISTERED" },
	{ MODEM_EV_RX_REGISTERED,		"RX_REGISTERED" },

	{ MODEM_EV_RX_SUBSCRIBED,		"RX_SUBSCRIBED" },
	{ MODEM_EV_RX_SUBSCRIBE_FAILED,		"RX_SUBSCRIBE_FAILED" },

	{ MODEM_EV_RX_STOPPED,			"RX_STOPPED" },
	{ MODEM_EV_RX_STARTED,			"RX_STARTED" },

	{ MODEM_EV_RX_FAILED,			"RX_FAILED" },
	{ MODEM_EV_RX_SUCCEED,			"RX_SUCCEED" },
	{ MODEM_EV_REQ_GONE,			"REQ_GONE" },
	{ MODEM_EV_REQ_RESYNC,			"REQ_RESYNC" },
	{ MODEM_EV_RX_SYNC_FAILED,		"RX_SYNC_FAILED" },
	{ MODEM_EV_REQ_UP,			"REQ_UP" },
	{ MODEM_EV_REQ_DOWN,			"REQ_DOWN" },
	{ MODEM_EV_RX_PACKET_DISCONNECTED,	"RX_PACKET_DISCONNECTED" },
	{ 0, NULL }
};

#define NAS_SERVICE_POLL_TIMEOUT_S 5

void modem_fsm_start(struct modem *modem)
{
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_REQ_START, NULL);
}

static void modem_st_unconfigured(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	switch (event) {
	case MODEM_EV_REQ_START:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_RESYNC, T_SYNC_S, N_FAILURE);
		break;
	}
}

static void ctl_sync_request_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;

	/* transaction aborted or timedout */
	if (!msg) {
		modem_log(modem, LOGL_ERROR, "Sync Request failed %d/%s", req->ret, uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SYNC_FAILED, NULL);
		return;
	}

	ret = qmi_parse_ctl_sync_response(msg);
	if (ret != QMI_PROTOCOL_ERROR_NONE) {
		modem_log(modem, LOGL_ERROR, "Sync Request returned error %d", ret);
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SYNC_FAILED, NULL);
		return;
	}

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SYNC, NULL);
}

/* Start over with the modem: the CTL sync releases every client id, so the
 * clients uqmid had are forgotten first. Used after open, after the device
 * came back and when requests keep timing out. */
static void modem_st_resync_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *ctl;

	if (!modem->qmi) {
		osmo_fsm_inst_state_chg(fi, MODEM_ST_GONE, T_GONE_POLL_S, N_REOPEN);
		return;
	}

	osmo_fsm_inst_dispatch(modem->sim.fi, SIM_EV_REQ_RESET, NULL);
	qmi_device_forget_services(modem->qmi, QMI_ERROR_TIMEOUT);

	ctl = uqmi_service_find(modem->qmi, QMI_SERVICE_CTL);
	uqmi_service_send_simple(ctl, qmi_set_ctl_sync_request, ctl_sync_request_cb, modem);
}

static void modem_st_resync(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;

	switch (event) {
	case MODEM_EV_RX_SYNC:
		/* the modem answers again: whatever took it away is over */
		uqmid_modem_set_last_error(modem, NULL);
		osmo_fsm_inst_state_chg(fi, MODEM_ST_GET_VERSION, T_GET_VERSION_S, 0);
		break;
	case MODEM_EV_RX_SYNC_FAILED:
		uqmid_modem_set_last_error(modem, "Modem does not answer");
		osmo_fsm_inst_state_chg(fi, MODEM_ST_UNRESPONSIVE, T_UNRESPONSIVE_RETRY_S, N_RESYNC);
		break;
	}
}

/* The device node is gone. Look for it every second and start over when
 * it is back. Pending requests have failed with QMI_ERROR_DEVICE_GONE. */
static void modem_st_gone_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;

	osmo_fsm_inst_dispatch(modem->sim.fi, SIM_EV_REQ_RESET, NULL);
	uqmid_modem_close(modem);
}

static void modem_st_gone(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
}

/* The device is there but CTL sync gets no answer. Try again from time to
 * time. */
static void modem_st_unresponsive(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
}

static void uqmid_modem_version_cb(struct qmi_service *ctl_service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_service *service;
	uint8_t service_id;
	uint16_t major, minor;

	struct qmi_ctl_get_version_info_response res = {};

	if (!msg || qmi_parse_ctl_get_version_info_response(msg, &res)) {
		modem_log(modem, LOGL_ERROR, "Failed to get the version info. %d/%s", req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	/* the device may have closed while the answer was pending */
	if (!modem->qmi)
		return;

	for (int i = 0; i < res.data.service_list_n; i++) {
		service_id = res.data.service_list[i].service;
		major = res.data.service_list[i].major_version;
		minor = res.data.service_list[i].minor_version;

		service = uqmi_service_find_or_init(modem->qmi, service_id);
		if (!service)
			continue;

		service->major = major;
		service->minor = minor;
	}

	/* Required services are checked where they are used: DMS in GET_MODEL
	 * (FAILED without it), UIM falls back to "no SIM", NAS and WDS fail
	 * the data session with an error. */
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_VERSION, NULL);
}

static void modem_st_get_version_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *ctl = uqmi_service_find(modem->qmi, QMI_SERVICE_CTL);

	uqmi_service_send_simple(ctl, qmi_set_ctl_get_version_info_request, uqmid_modem_version_cb, modem);
}

static void modem_st_get_version(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;

	switch (event) {
	case MODEM_EV_RX_VERSION:
		osmo_fsm_inst_dispatch(modem->sim.fi, SIM_EV_REQ_START, NULL);
		osmo_fsm_inst_state_chg(fi, MODEM_ST_GET_MODEL, 0, 0);
		break;
	case MODEM_EV_RX_FAILED:
		uqmid_modem_set_last_error(modem, "Modem does not answer");
		osmo_fsm_inst_state_chg(fi, MODEM_ST_UNRESPONSIVE, T_UNRESPONSIVE_RETRY_S, N_RESYNC);
		break;
	}
}

static void get_manuf_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;

	struct qmi_dms_get_manufacturer_response res = {};
	ret = msg ? qmi_parse_dms_get_manufacturer_response(msg, &res) : req->ret;

	if (ret) {
		/* not needed to connect: dump shows it empty */
		modem_log(modem, LOGL_ERROR, "Failed to get a manufacturer.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MANUFACTURER, NULL);
		return;
	}

	if (!res.data.manufacturer) {
		modem_log(modem, LOGL_ERROR, "Got empty manufacturer.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MANUFACTURER, NULL);
		return;
	}

	if (modem->manuf)
		talloc_free(modem->manuf);

	modem->manuf = talloc_strdup(modem, res.data.manufacturer);
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MANUFACTURER, NULL);
}

static void get_model_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;

	struct qmi_dms_get_model_response res = {};
	ret = msg ? qmi_parse_dms_get_model_response(msg, &res) : req->ret;

	if (ret) {
		/* not needed to connect: dump shows it empty */
		modem_log(modem, LOGL_ERROR, "Failed to get a model.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MODEL, NULL);
		return;
	}

	if (!res.data.model) {
		modem_log(modem, LOGL_ERROR, "Got empty model.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MODEL, NULL);
		return;
	}

	if (modem->model)
		talloc_free(modem->model);

	modem->model = talloc_strdup(modem, res.data.model);
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MODEL, NULL);
}

static void get_revision_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;

	struct qmi_dms_get_revision_response res = {};
	ret = msg ? qmi_parse_dms_get_revision_response(msg, &res) : req->ret;

	if (ret) {
		/* not needed to connect: dump shows it empty */
		modem_log(modem, LOGL_ERROR, "Failed to get a revision.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_REVISION, NULL);
		return;
	}

	if (!res.data.revision) {
		modem_log(modem, LOGL_ERROR, "Got empty revision.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_REVISION, NULL);
		return;
	}

	if (modem->rev)
		talloc_free(modem->rev);

	modem->rev = talloc_strdup(modem, res.data.revision);
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_REVISION, NULL);
}

static void get_ids_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;

	struct qmi_dms_get_ids_response res = {};
	ret = msg ? qmi_parse_dms_get_ids_response(msg, &res) : req->ret;

	if (ret) {
		/* not needed to connect: dump shows them empty */
		modem_log(modem, LOGL_ERROR, "Failed to get a IMEI.");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_IMEI, NULL);
		return;
	}

	TALLOC_FREE(modem->meid);
	TALLOC_FREE(modem->imei);
	TALLOC_FREE(modem->imeisv);

	if (res.data.meid)
		modem->meid = talloc_strdup(modem, res.data.meid);

	if (res.data.imei)
		modem->imei = talloc_strdup(modem, res.data.imei);

	if (res.data.imei_software_version)
		modem->imeisv = talloc_strdup(modem, res.data.imei_software_version);

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_IMEI, NULL);
}

static void modem_st_get_model_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *service = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);

	/* without DMS uqmid can neither identify nor power the modem */
	if (!service) {
		modem_log(modem, LOGL_ERROR, "DMS service unavailable");
		uqmid_modem_set_last_error(modem, "Modem has no DMS service");
		osmo_fsm_inst_state_chg(fi, MODEM_ST_FAILED, 0, 0);
		return;
	}

	uqmi_service_send_simple(service, qmi_set_dms_get_model_request, get_model_cb, modem);
}

static void modem_st_get_model(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;
	struct qmi_service *service = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);

	/* Each answer, or its failure or timeout, moves on to the next
	 * question: model, manufacturer, revision and ids are information
	 * only, none of them is required. */

	switch (event) {
	case MODEM_EV_RX_MODEL:
		uqmi_service_send_simple(service, qmi_set_dms_get_manufacturer_request, get_manuf_cb, modem);
		break;
	case MODEM_EV_RX_MANUFACTURER:
		uqmi_service_send_simple(service, qmi_set_dms_get_revision_request, get_revision_cb, modem);
		break;
	case MODEM_EV_RX_REVISION:
		uqmi_service_send_simple(service, qmi_set_dms_get_ids_request, get_ids_cb, modem);
		break;
	case MODEM_EV_RX_IMEI:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_POWEROFF, 3, 0);
		break;
	}
}

static void dms_get_operating_mode_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;
	struct qmi_dms_get_operating_mode_response res = {};

	/* a resync or removal fails the request after the state was left */
	if (modem->fi->state != MODEM_ST_POWEROFF && modem->fi->state != MODEM_ST_POWERON)
		return;

	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Failed to get operating mode. Status %d/%s.", req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	ret = qmi_parse_dms_get_operating_mode_response(msg, &res);
	if (ret) {
		modem_log(modem, LOGL_INFO, "Failed to get operating mode. Failed to parse message");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	if (!res.set.mode) {
		modem_log(modem, LOGL_INFO, "Failed to get operating mode. Failed to parse message");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	modem_log(modem, LOGL_INFO, "Current in operating mode %d", res.data.mode);
	switch (res.data.mode) {
	case QMI_DMS_OPERATING_MODE_ONLINE:
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_POWERON, (void *)(long)res.data.mode);
		break;
	case QMI_DMS_OPERATING_MODE_LOW_POWER:
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_POWEROFF, (void *)(long)res.data.mode);
		break;
	default:
		modem_log(modem, LOGL_ERROR, "Unhandled power mode! (%d) Trying to power off", res.data.mode);
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_POWERON, (void *)(long)res.data.mode);
	}
}

static void dms_set_operating_mode_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Failed to set operating mode. Status %d/%s.", req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	/* POWERON reads the mode back before it goes on */
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_POWERSET, 0);
}

static void modem_st_poweroff_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *dms = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);

	/* GET_MODEL checked that DMS exists */
	uqmi_service_send_simple(dms, qmi_set_dms_get_operating_mode_request, dms_get_operating_mode_cb, modem);
}
static void modem_st_poweroff(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;
	struct qmi_service *dms = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);

	switch (event) {
	case MODEM_EV_RX_POWERON:
		tx_dms_set_operating_mode(modem, dms, QMI_DMS_OPERATING_MODE_LOW_POWER, dms_set_operating_mode_cb);
		break;
	case MODEM_EV_RX_POWERSET:
		uqmi_service_send_simple(dms, qmi_set_dms_get_operating_mode_request, dms_get_operating_mode_cb, modem);
		break;
	case MODEM_EV_RX_POWEROFF:
		/* the radio is off: go on once up asks for a session */
		if ((modem->want_up || modem->rereg_radio) && modem->config.configured)
			osmo_fsm_inst_state_chg(fi, MODEM_ST_WAIT_UIM, 0, 0);
		else
			osmo_timer_del(&fi->timer);
		break;
	case MODEM_EV_RX_FAILED:
		/* ask again; timeouts in a row lead to a resync */
		fi->T = N_RESEND;
		osmo_timer_schedule(&fi->timer, T_RETRY_S, 0);
		break;
	}
}

static void modem_st_wait_uim_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	const char *error = sim_fsm_error(modem);

	if (modem->sim.fi->state == SIM_ST_READY) {
		osmo_fsm_inst_state_chg(fi, MODEM_ST_CONFIGURE_MODEM, 0, 0);
		return;
	}
	/* say why we wait, see docs/ubus-api.md */
	if (error) {
		uqmid_modem_set_last_error(modem, error);
		modem->sim.error_set = true;
	}
}

static void modem_st_wait_uim(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	switch (event) {
	case MODEM_EV_REQ_SIM_READY:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_CONFIGURE_MODEM, 0, 0);
		break;
	default:
		break;
	}
}

static void wds_modify_profile_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_wds_modify_profile_response res = {};
	long err = 1;
	int ret;
	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Failed to modify profile list. Status %d/%s.", req->ret,
			  uqmid_error_str(req->ret));
		/* go on with the profile as it is: start network then names the error */
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MODIFIED_PROFILE, (void *)err);
		return;
	}

	ret = qmi_parse_wds_modify_profile_response(msg, &res);
	if (ret) {
		modem_log(modem, LOGL_INFO, "Failed to modify profile list. Failed to parse message");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MODIFIED_PROFILE, (void *)err);
		return;
	}

	err = 0;
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_MODIFIED_PROFILE, (void *)err);
}

static void wds_get_profile_list_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_wds_get_profile_list_response res = {};
	long err = 1;
	int ret;
	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Failed to get profile list. Status %d/%s.", req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	ret = qmi_parse_wds_get_profile_list_response(msg, &res);
	if (ret) {
		modem_log(modem, LOGL_INFO, "Failed to get operating mode. Failed to parse message");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	for (int i = 0; i < res.data.profile_list_n; i++) {
		uint8_t type = res.data.profile_list[i].profile_type;
		uint8_t idx = res.data.profile_list[i].profile_index;
		/* const char *name = res.data.profile_list[i].profile_name; */
		if (type != QMI_WDS_PROFILE_TYPE_3GPP)
			continue;

		/* the first one; the loop used to keep the last */
		err = 0;
		modem_log(modem, LOGL_INFO, "Found profile id %d", idx);
		modem->qmi->wds.profile_id = idx;
		modem->qmi->wds.valid = 1;
		break;
	}

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_GET_PROFILE_LIST, (void *)err);
}

/* the configured pdptype asks for this family */
static bool family_wanted(struct modem *modem, int idx)
{
	uint8_t pdp = modem->config.pdp_type;

	if (idx == MODEM_BEARER_IPV4)
		return pdp != QMI_WDS_PDP_TYPE_IPV6;
	return pdp == QMI_WDS_PDP_TYPE_IPV6 || pdp == QMI_WDS_PDP_TYPE_IPV4_OR_IPV6;
}

/* configure's profile of a family, 0 when none is configured */
static uint8_t family_profile(struct modem *modem, int idx)
{
	if (idx == MODEM_BEARER_IPV6 && modem->config.v6profile)
		return modem->config.v6profile;
	return modem->config.profile;
}

static const char *family_apn(struct modem *modem, int idx)
{
	if (idx == MODEM_BEARER_IPV6 && modem->config.v6apn)
		return modem->config.v6apn;
	return modem->config.apn;
}

#define APN_MAX 100

/* the APN a session of this family asks for: the configured one, or its full
 * name after a renew */
static const char *start_apn(struct modem *modem, int idx, char *buf, size_t len)
{
	const char *apn = family_apn(modem, idx);

	if (!modem->apn_full || !apn || !*apn)
		return apn;
	snprintf(buf, len, "%s%s", apn, modem->apn_oi);
	return buf;
}

/* the first wanted family without a configured profile: it uses the modem's
 * first 3GPP profile, which uqmid writes; -1 when there is none */
static int family_of_modified_profile(struct modem *modem)
{
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++)
		if (family_wanted(modem, idx) && !family_profile(modem, idx))
			return idx;
	return -1;
}

/* the APN the config puts into that profile, "" for none; NULL when uqmid
 * writes no profile */
const char *modem_fsm_profile_apn(struct modem *modem)
{
	int idx = family_of_modified_profile(modem);
	const char *apn;

	if (idx < 0)
		return NULL;
	apn = family_apn(modem, idx);
	return apn ? apn : "";
}

/* Write the config into the modem's first 3GPP profile. Stale again when
 * the answer is an error, or configure changes it while this is on its way. */
static int write_profile(struct modem *modem, struct qmi_service *wds)
{
	modem->profile_stale = false;
	if (!tx_wds_modify_profile(modem, wds, wds_modify_profile_cb, modem->qmi->wds.profile_id,
				   family_apn(modem, family_of_modified_profile(modem)),
				   modem->config.pdp_type,
				   modem->config.username, modem->config.password))
		return 0;
	modem->profile_stale = true;
	return 1;
}

static void modem_st_configure_modem_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *wds = uqmi_service_find(modem->qmi, QMI_SERVICE_WDS);

	/* maybe another card: its network is asked for the configured APN */
	modem_fsm_forget_full_name(modem);
	modem->renewing = false;

	/* configured profiles are used as the modem keeps them */
	if (family_of_modified_profile(modem) < 0) {
		modem->profile_stale = false;
		modem->attach_stale = false;
		osmo_fsm_inst_state_chg(fi, MODEM_ST_CONFIGURE_KERNEL, T_DEFAULT_S, 0);
		return;
	}

	/* the IP family of each session is set on its client in START_IFACE */
	tx_wds_get_profile_list(modem, wds, wds_get_profile_list_cb);
}

static void modem_st_configure_modem(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;
	struct qmi_service *wds = uqmi_service_find(modem->qmi, QMI_SERVICE_WDS);

	/* get Profile list, if no Profile,
	 * create one ()
	 * modify profile () */

	switch (event) {
	case MODEM_EV_RX_GET_PROFILE_LIST:
		if (data) {
			/* qmi.sh creates no profile either; see docs/status.md */
			modem_log(modem, LOGL_ERROR, "No 3GPP profile to put the APN in");
			uqmid_modem_set_last_error(modem, "Modem has no 3GPP profile");
			osmo_fsm_inst_state_chg(fi, MODEM_ST_FAILED, 0, 0);
		} else {
			/* the radio is off: the modem attaches with this profile */
			modem->attach_stale = false;
			write_profile(modem, wds);
		}
		break;
	case MODEM_EV_RX_MODIFIED_PROFILE:
		if (data)
			modem->profile_stale = true;
		/* configure the physical kernel interface */
		osmo_fsm_inst_state_chg(fi, MODEM_ST_CONFIGURE_KERNEL, T_DEFAULT_S, 0);
		break;
	}
	/* start network names the profile index, so it need not be the default */
}

static void wda_set_data_format_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret = 0;
	struct qmi_wda_set_data_format_response res = {};

	if (req->ret) {
		modem_log(modem, LOGL_ERROR, "Failed to set data format. Status %d/%s.", req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	ret = qmi_parse_wda_set_data_format_response(msg, &res);
	if (ret) {
		modem_log(modem, LOGL_ERROR, "Failed to set data format. Failed to parse message");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	if (!res.set.link_layer_protocol) {
		modem_log(modem, LOGL_ERROR, "Failed to set data format. Link layer protocol TLV missing");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	/* uqmid only uses raw-ip, see docs/status.md */
	if (res.data.link_layer_protocol != QMI_WDA_LINK_LAYER_PROTOCOL_RAW_IP) {
		modem_log(modem, LOGL_ERROR, "Failed to set data format. The modem chose link layer protocol %d, not raw-ip",
			  res.data.link_layer_protocol);
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SUCCEED, (void *)(long)le16_to_cpu(msg->svc.message));
}

/* the kernel interface or the data format could not be set: give up */
static void modem_kernel_failed(struct osmo_fsm_inst *fi, const char *reason, int err)
{
	struct modem *modem = fi->priv;

	modem_log(modem, LOGL_ERROR, "%s. err %d", reason, err);
	uqmid_modem_set_last_error(modem, reason);
	osmo_fsm_inst_state_chg(fi, MODEM_ST_FAILED, 0, 0);
}

/* Configure the kernel network interface */
static void modem_st_configure_kernel_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *wda = uqmi_service_find(modem->qmi, QMI_SERVICE_WDA);

	if (modem->wwan.skip_configuration) {
		tx_wda_set_data_format(modem, wda, wda_set_data_format_cb);
		return;
	}

	int ret = wwan_refresh_device(modem);
	if (ret) {
		modem_kernel_failed(fi, "Failed to find the network interface", ret);
		return;
	}

	ret = wwan_ifupdown(modem->wwan.dev, 0);
	if (ret) {
		modem_kernel_failed(fi, "Failed to bring the network interface down", ret);
		return;
	}

	modem->wwan.config.pass_through = false;
	modem->wwan.config.raw_ip = false;
	ret = wwan_set_configuration(modem->wwan.sysfs, &modem->wwan.config);
	if (ret) {
		modem_kernel_failed(fi, "Failed to set the qmi_wwan configuration", ret);
		return;
	}

	ret = wwan_set_mtu(modem->wwan.dev, 1500);
	if (ret) {
		modem_kernel_failed(fi, "Failed to set the MTU", ret);
		return;
	}

	modem->wwan.config.pass_through = false;
	modem->wwan.config.raw_ip = true;
	ret = wwan_set_configuration(modem->wwan.sysfs, &modem->wwan.config);
	if (ret) {
		modem_kernel_failed(fi, "Failed to set raw-ip on the network interface", ret);
		return;
	}

	ret = wwan_ifupdown(modem->wwan.dev, 1);
	if (ret) {
		modem_kernel_failed(fi, "Failed to bring the network interface up", ret);
		return;
	}

	tx_wda_set_data_format(modem, wda, wda_set_data_format_cb);
}


static void modem_st_configure_kernel(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	long msg = (long) data;

	switch (event) {
	case MODEM_EV_RX_SUCCEED:
		/* only the set data format answer moves on */
		if (msg != QMI_WDA_SET_DATA_FORMAT)
			break;

		osmo_fsm_inst_state_chg(fi, MODEM_ST_POWERON, 0, 0);
		break;
	case MODEM_EV_RX_FAILED:
		modem_kernel_failed(fi, "Failed to set the data format", 0);
		break;
	}
}

/* POWERON: configure's network modes, then its PLMN, then the radio on */
static void poweron_opmode(struct modem *modem)
{
	struct qmi_service *dms = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);

	/* GET_MODEL checked that DMS exists */
	uqmi_service_send_simple(dms, qmi_set_dms_get_operating_mode_request, dms_get_operating_mode_cb, modem);
}

/* the set system selection request POWERON sends; one at a time */
static struct qmi_nas_set_system_selection_preference_request poweron_sel;

static int poweron_sel_encode(struct qmi_msg *msg)
{
	return qmi_set_nas_set_system_selection_preference_request(msg, &poweron_sel);
}

/* to NAS; false when no answer comes (not sent and no callback) */
static bool poweron_send(struct modem *modem, int (*encoder)(struct qmi_msg *msg), request_cb cb)
{
	int ret = uqmi_service_send_simple(uqmi_service_find_or_init(modem->qmi, QMI_SERVICE_NAS), encoder, cb,
					   modem);

	return ret != -1 && ret != -EINVAL;
}

static void nas_set_plmn_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;

	if (modem->fi->state != MODEM_ST_POWERON)
		return;
	if (req->ret || !msg) {
		/* qmi.sh gives up too (PLMN_FAILED) */
		uqmid_modem_set_last_error(modem, "Unable to set PLMN");
		osmo_fsm_inst_state_chg(modem->fi, MODEM_ST_FAILED, 0, 0);
		return;
	}
	poweron_opmode(modem);
}

/* as qmi.sh: the PLMN is set only when the modem has another one */
static void nas_get_plmn_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct modem_config *cfg = &modem->config;
	struct qmi_nas_get_system_selection_preference_response res = {};
	bool manual = cfg->plmn == MODEM_PLMN_MANUAL;

	if (modem->fi->state != MODEM_ST_POWERON)
		return;

	if (!req->ret && msg && !qmi_parse_nas_get_system_selection_preference_response(msg, &res) &&
	    res.set.network_selection_preference && res.data.network_selection_preference == manual &&
	    (!manual || (res.set.manual_network_selection && res.data.manual_network_selection.mcc == cfg->mcc &&
			 res.data.manual_network_selection.mnc == cfg->mnc &&
			 res.data.manual_network_selection.includes_pcs_digit == cfg->plmn_3digit_mnc))) {
		poweron_opmode(modem);
		return;
	}

	/* the modes are sent */
	poweron_sel.set.mode_preference = 0;
	poweron_sel.set.network_selection_preference = 1;
	poweron_sel.data.network_selection_preference.mode = manual;
	if (manual) {
		poweron_sel.data.network_selection_preference.mcc = cfg->mcc;
		poweron_sel.data.network_selection_preference.mnc = cfg->mnc;
		if (cfg->plmn_3digit_mnc)
			qmi_set(&poweron_sel, mnc_pcs_digit_include_status, true);
	}
	if (!poweron_send(modem, poweron_sel_encode, nas_set_plmn_cb))
		poweron_opmode(modem);
}

static void poweron_plmn(struct modem *modem)
{
	if (modem->config.plmn == MODEM_PLMN_KEEP ||
	    !poweron_send(modem, qmi_set_nas_get_system_selection_preference_request, nas_get_plmn_cb))
		poweron_opmode(modem);
}

static void nas_set_modes_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;

	if (modem->fi->state != MODEM_ST_POWERON)
		return;
	/* qmi.sh goes on too */
	if (req->ret || !msg)
		modem_log(modem, LOGL_ERROR, "Unable to set network modes");
	poweron_plmn(modem);
}

static void modem_st_poweron_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;

	memset(&poweron_sel, 0, sizeof(poweron_sel));
	qmi_set(&poweron_sel, mode_preference, modem->config.modes);
	if (!modem->config.modes || !poweron_send(modem, poweron_sel_encode, nas_set_modes_cb))
		poweron_plmn(modem);
}
static void modem_st_poweron(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;
	struct qmi_service *dms = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);

	switch (event) {
	case MODEM_EV_RX_POWEROFF:
		tx_dms_set_operating_mode(modem, dms, QMI_DMS_OPERATING_MODE_ONLINE, dms_set_operating_mode_cb);
		break;
	case MODEM_EV_RX_POWERSET:
	case MODEM_EV_RX_POWERON:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_NETSEARCH, NAS_SERVICE_POLL_TIMEOUT_S, 0);
		break;
	}
}

static void subscribe_result_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Service %d: Subscribe check failed with %d/%s", service->service, req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SUBSCRIBE_FAILED,
				       (void *)(long)le16_to_cpu(req->msg->svc.message));
		return;
	}

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SUBSCRIBED, (void *)(long)le16_to_cpu(req->msg->svc.message));
}

static void modem_check_soon(struct modem *modem);

/* the registration state of a serving system answer or indication */
static void nas_registration_state(struct modem *modem, uint8_t state)
{
	modem_log(modem, LOGL_INFO, "Network registration state %d", state);

	switch (state) {
	case QMI_NAS_REGISTRATION_STATE_REGISTERED:
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_REGISTERED, NULL);
		return;
	case QMI_NAS_REGISTRATION_STATE_NOT_REGISTERED:
	case QMI_NAS_REGISTRATION_STATE_UNKNOWN:
	case QMI_NAS_REGISTRATION_STATE_REGISTRATION_DENIED:
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_UNREGISTERED, NULL);
		return;
	case QMI_NAS_REGISTRATION_STATE_NOT_REGISTERED_SEARCHING:
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_SEARCHING, NULL);
		return;
	}
}

/* REREGISTER: the modem is attached again. A modem that does not say whether
 * it is attached (unknown) is, when it is registered. */
static void nas_attach_state(struct modem *modem, int state, uint8_t ps_attach)
{
	if (modem->rereg_attaching && state == QMI_NAS_REGISTRATION_STATE_REGISTERED &&
	    ps_attach != QMI_NAS_ATTACH_STATE_DETACHED)
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_REGISTERED, NULL);
}

static void get_serving_system_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_nas_get_serving_system_response res = {};

	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Failed to get system info. Status %d/%s", req->ret,
			  uqmid_error_str(req->ret));
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, (void *)(long)1);
		return;
	}

	int ret = qmi_parse_nas_get_serving_system_response(msg, &res);
	if (ret) {
		modem_log(modem, LOGL_ERROR, "Failed to decode serving system response");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, (void *)(long)1);
		return;
	}

	if (!res.set.serving_system) {
		modem_log(modem, LOGL_ERROR, "No serving system in get serving system");
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, (void *)(long)1);
		return;
	}

	nas_registration_state(modem, res.data.serving_system.registration_state);
}

/* the answer to REREGISTER's question */
static void nas_attach_poll_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_nas_get_serving_system_response res = {};

	if (modem->fi->state != MODEM_ST_REREGISTER || req->ret || !msg ||
	    qmi_parse_nas_get_serving_system_response(msg, &res) || !res.set.serving_system)
		return;
	nas_attach_state(modem, res.data.serving_system.registration_state, res.data.serving_system.ps_attach_state);
}

#define QMI_NAS_IND_SERVING_SYSTEM 0x0024

/* NAS serving system indication: the serving_system event, and while the
 * modem searches a network, its registration state (no wait for the poll) */
static void nas_serving_system_ind_cb(struct qmi_service *service, struct qmi_msg *msg, void *data)
{
	struct modem *modem = data;
	uint8_t ps_attach;
	int state = uqmid_events_serving_system(modem, msg, &ps_attach);
	bool detached = ps_attach == QMI_NAS_ATTACH_STATE_DETACHED;

	if (modem->fi->state == MODEM_ST_NETSEARCH && state >= 0)
		nas_registration_state(modem, state);
	if (modem->fi->state == MODEM_ST_REREGISTER) {
		nas_attach_state(modem, state, ps_attach);
		return;
	}
	/* a network that detaches the modem leaves it registered */
	if (state >= 0 && (state != QMI_NAS_REGISTRATION_STATE_REGISTERED || detached))
		modem->service_lost = true;
	/* back in coverage (or the radio back on) while a reconnect waits for
	 * its backoff: start now, the wait was for the network, which is back */
	if (state == QMI_NAS_REGISTRATION_STATE_REGISTERED && !detached &&
	    (modem->service_lost || modem->start_no_service) &&
	    modem->fi->state == MODEM_ST_REGISTERED && modem->reconnect_pending && modem->want_up) {
		modem_log(modem, LOGL_INFO, "Registered again, reconnecting now");
		if (modem->service_lost)
			modem->backoff = 0;
		modem->service_lost = false;
		modem->start_no_service = false;
		modem->reconnect_pending = false;
		osmo_fsm_inst_state_chg(modem->fi, MODEM_ST_START_IFACE, 0, 0);
		return;
	}
	/* a new radio or network can come with a new session (bug 1 of the
	 * first hardware test: a mode change gave a new address) */
	if (modem->fi->state == MODEM_ST_LIVE)
		modem_check_soon(modem);
}

static void nas_force_search_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	if (req->ret) {
		modem_log(modem, LOGL_INFO, "Failed to force a network search. Status %d/%s", req->ret,
			  uqmid_error_str(req->ret));
		/* NETSEARCH asks again in 5 s */
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_FAILED, NULL);
		return;
	}
}

static void modem_st_netsearch_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);

	modem->netsearch_waited = 0;

	/* no NAS: the poll in the timer says so */
	if (!nas)
		return;

	/* the serving_system event and the subscribed ones (docs/ubus-api.md) */
	uqmi_service_remove_indication(nas, QMI_NAS_IND_SERVING_SYSTEM, nas_serving_system_ind_cb, modem);
	uqmi_service_register_indication(nas, QMI_NAS_IND_SERVING_SYSTEM, nas_serving_system_ind_cb, modem);
	uqmid_events_modem_ready(modem, nas, subscribe_result_cb);
}

static void modem_st_netsearch(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	/* polls serving system every 5 s; a serving system indication
	 * (nas_serving_system_ind_cb) does not wait for the poll */
	struct modem *modem = fi->priv;
	struct qmi_service *nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);

	switch (event) {
	case MODEM_EV_RX_REGISTERED:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
		break;
	case MODEM_EV_RX_FAILED:
		osmo_timer_schedule(&fi->timer, 5, 0);
		break;
	case MODEM_EV_RX_SUBSCRIBED:
	case MODEM_EV_RX_SUBSCRIBE_FAILED:
		uqmi_service_send_simple(nas, qmi_set_nas_get_serving_system_request, get_serving_system_cb, modem);
		break;
	case MODEM_EV_RX_UNREGISTERED:
		modem_log(modem, LOGL_INFO, "Start network search.");
		uqmi_service_send_simple(nas, qmi_set_nas_force_network_search_request, nas_force_search_cb, modem);
		break;
	}
}

/* Registered without a session: start one when up asked for it, unless a
 * reconnect waits for its timer. */
static void modem_st_registered_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;

	modem->rereg_radio = false;
	if (modem->want_up && !modem->reconnect_pending)
		osmo_fsm_inst_state_chg(fi, MODEM_ST_START_IFACE, 0, 0);
}

/* The WDS client of a bearer: IPv4 uses the main client; IPv6 uses it too
 * when it is the only family, otherwise a second client. */
static struct qmi_service *bearer_wds(struct modem *modem, int idx)
{
	struct qmi_service *wds;

	if (!modem->qmi)
		return NULL;
	if (idx == MODEM_BEARER_IPV4 || !modem->bearer[MODEM_BEARER_IPV4].wanted)
		return uqmi_service_find_or_init(modem->qmi, QMI_SERVICE_WDS);

	wds = uqmi_service_find_extra(modem->qmi, QMI_SERVICE_WDS);
	return wds ? wds : uqmi_service_create_extra(modem->qmi, QMI_SERVICE_WDS);
}

/* the bearer a WDS answer or indication belongs to, -1 if none */
static int bearer_of(struct modem *modem, struct qmi_service *service)
{
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		if (modem->bearer[idx].wanted && bearer_wds(modem, idx) == service)
			return idx;
	}
	return -1;
}

static const char *bearer_name(int idx)
{
	return idx == MODEM_BEARER_IPV6 ? "IPv6" : "IPv4";
}

static void modem_bearer_clear(struct modem *modem)
{
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++)
		memset(&modem->bearer[idx], 0, sizeof(modem->bearer[idx]));
	modem->stops_pending = 0;
}

static void wds_stop_network_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg);

/* Stop every started bearer. With count, LIVE waits for the answers. */
static void modem_stop_session(struct modem *modem, bool count)
{
	bool disable_autoconnect = false;
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		struct modem_bearer *bearer = &modem->bearer[idx];

		if (!bearer->up)
			continue;
		bearer->up = false;
		if (tx_wds_stop_network(modem, bearer_wds(modem, idx), wds_stop_network_cb, bearer->handle,
					&disable_autoconnect))
			continue;
		if (count)
			modem->stops_pending++;
	}
}

/* down: stop the session, STOP_IFACE waits for the answers. Until they
 * came, status does not say live, so an up right after it (ifup on a live
 * interface) waits for the new session, not the old one. */
static void modem_stop_iface(struct osmo_fsm_inst *fi)
{
	struct modem *modem = fi->priv;

	modem_stop_session(modem, true);
	if (modem->stops_pending) {
		osmo_fsm_inst_state_chg(fi, MODEM_ST_STOP_IFACE, T_STOP_IFACE_S, 0);
		return;
	}
	modem_bearer_clear(modem);
	osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
}

static void modem_st_stop_iface(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;

	switch (event) {
	case MODEM_EV_RX_STOPPED:
		if (modem->stops_pending && --modem->stops_pending == 0) {
			modem_bearer_clear(modem);
			osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
		}
		break;
	default:
		/* the indications of our own stop */
		break;
	}
}

/* The session failed to start or the network dropped it. With autoconnect
 * try again after a growing wait, otherwise give up until the next up. */
static void modem_session_lost(struct osmo_fsm_inst *fi, const char *reason)
{
	struct modem *modem = fi->priv;

	/* a family that is still up goes down with the other one */
	modem_stop_session(modem, false);
	modem_bearer_clear(modem);
	uqmid_modem_set_last_error(modem, reason);

	if (!modem->want_up || (!modem->config.autoconnect && !modem->rereg_detaching && !modem->renewing)) {
		modem->want_up = false;
		osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
		return;
	}

	modem->backoff = modem->backoff ? modem->backoff * 2 : 1;
	if (modem->backoff > T_RECONNECT_MAX_S)
		modem->backoff = T_RECONNECT_MAX_S;
	modem_log(modem, LOGL_INFO, "Reconnecting in %u seconds", modem->backoff);
	modem->reconnect_pending = true;
	osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, modem->backoff, N_RECONNECT);
}

static void modem_st_registered(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	/* nothing to do: every event here is a late answer */
}

static void wds_start_network_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_wds_start_network_response res = {};
	int idx = bearer_of(modem, service);
	struct modem_bearer *bearer;
	int ret;

	if (idx < 0 || modem->fi->state != MODEM_ST_START_IFACE)
		return;
	bearer = &modem->bearer[idx];

	ret = req->ret;
	if (msg && qmi_parse_wds_start_network_response(msg, &res) && !ret)
		ret = QMI_ERROR_INVALID_DATA;
	if (!ret && !res.set.packet_data_handle) {
		modem_log(modem, LOGL_ERROR, "%s: start network gave no packet data handle", bearer_name(idx));
		ret = QMI_ERROR_INVALID_DATA;
	}

	if (ret) {
		modem_log(modem, LOGL_INFO, "%s: start network failed: %d/%s", bearer_name(idx), ret,
			  uqmid_error_str(ret));
		if (res.set.call_end_reason)
			modem_log(modem, LOGL_INFO, "Call end reason %d", res.data.call_end_reason);
		if (res.set.verbose_call_end_reason)
			modem_log(modem, LOGL_INFO, "Verbose call end reason type %d/reason %d",
				  res.data.verbose_call_end_reason.type, res.data.verbose_call_end_reason.reason);
	} else {
		bearer->handle = res.data.packet_data_handle;
	}

	bearer->start_err = ret;
	bearer->no_service = ret && res.set.verbose_call_end_reason &&
			     res.data.verbose_call_end_reason.type == QMI_WDS_VERBOSE_CALL_END_REASON_TYPE_CM &&
			     res.data.verbose_call_end_reason.reason == QMI_WDS_VERBOSE_CALL_END_REASON_CM_NO_SERVICE;
	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_STARTED, (void *)(long)idx);
}

static void wds_stop_network_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int ret;

	ret = req->ret ? req->ret : (msg ? qmi_parse_wds_stop_network_response(msg) : 0);
	/* NO_EFFECT and INVALID_HANDLE: there is no such session any more */
	if (ret && ret != QMI_PROTOCOL_ERROR_NO_EFFECT && ret != QMI_PROTOCOL_ERROR_INVALID_HANDLE) {
		modem_log(modem, LOGL_ERROR, "Failed to stop network. %d/%s", ret, uqmid_error_str(ret));
		uqmid_modem_set_last_error(modem, "Stop network failed");
	}

	osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_STOPPED, (void *)(long)bearer_of(modem, service));
}

static void wds_start_bearer(struct modem *modem, int idx)
{
	uint8_t family = idx == MODEM_BEARER_IPV6 ? QMI_WDS_IP_FAMILY_IPV6 : QMI_WDS_IP_FAMILY_IPV4;
	uint8_t profile = family_profile(modem, idx);
	char apn[APN_MAX + 1];

	if (tx_wds_start_network(modem, bearer_wds(modem, idx), wds_start_network_cb,
				 profile ? profile : modem->qmi->wds.profile_id, family,
				 start_apn(modem, idx, apn, sizeof(apn)))) {
		modem->bearer[idx].start_err = QMI_ERROR_INVALID_DATA;
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_STARTED, (void *)(long)idx);
	}
}

static void wds_set_ip_family_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	int idx = bearer_of(modem, service);

	if (idx < 0 || modem->fi->state != MODEM_ST_START_IFACE)
		return;

	/* some modems refuse it and still start the family asked for */
	if (req->ret)
		modem_log(modem, LOGL_INFO, "%s: set IP family failed: %d/%s", bearer_name(idx), req->ret,
			  uqmid_error_str(req->ret));
	wds_start_bearer(modem, idx);
}

/* WDS packet service status indication */
#define QMI_WDS_IND_PACKET_SERVICE_STATUS 0x0022

static void wds_packet_service_ind_cb(struct qmi_service *service, struct qmi_msg *msg, void *data)
{
	struct modem *modem = data;
	struct qmi_wds_packet_service_status_indication res = {};
	int idx = bearer_of(modem, service);
	bool connected;
	int reason = 0, vtype = 0, vreason = 0;

	if (idx < 0)
		return;
	if (qmi_parse_wds_packet_service_status_indication(msg, &res) || !res.set.connection_status)
		return;

	connected = res.data.connection_status.status == QMI_WDS_CONNECTION_STATUS_CONNECTED;
	if (!connected && res.set.call_end_reason)
		reason = res.data.call_end_reason;
	if (!connected && res.set.verbose_call_end_reason) {
		vtype = res.data.verbose_call_end_reason.type;
		vreason = res.data.verbose_call_end_reason.reason;
	}

	modem_log(modem, LOGL_INFO, "%s: packet service %s (call end reason %d, verbose %d/%d)", bearer_name(idx),
		  connected ? "connected" : "disconnected", reason, vtype, vreason);
	uqmid_ubus_packet_service_event(modem, connected, idx == MODEM_BEARER_IPV6 ? 6 : 4, reason, vtype, vreason);

	if (!connected)
		osmo_fsm_inst_dispatch(modem->fi, MODEM_EV_RX_PACKET_DISCONNECTED, (void *)(long)idx);
	else if (modem->fi->state == MODEM_ST_LIVE)
		/* connected again or reconfigured: the addresses may be new */
		modem_check_soon(modem);
}

/* start the session of every wanted family */
static void start_bearers(struct modem *modem)
{
	struct qmi_wds_set_ip_family_request family_req = {};
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		struct qmi_service *wds;

		if (!modem->bearer[idx].wanted)
			continue;

		modem->starts_pending++;
		wds = bearer_wds(modem, idx);
		/* the indication goes to the client that started the session */
		uqmi_service_remove_indication(wds, QMI_WDS_IND_PACKET_SERVICE_STATUS, wds_packet_service_ind_cb, modem);
		uqmi_service_register_indication(wds, QMI_WDS_IND_PACKET_SERVICE_STATUS, wds_packet_service_ind_cb, modem);

		/* bind the client to its family before starting it */
		qmi_set(&family_req, preference, idx == MODEM_BEARER_IPV6 ? QMI_WDS_IP_FAMILY_IPV6 : QMI_WDS_IP_FAMILY_IPV4);
		if (tx_wds_set_ip_family(modem, wds, &family_req, wds_set_ip_family_cb))
			wds_start_bearer(modem, idx);
	}
}

static void modem_st_start_iface_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	struct qmi_service *wds = uqmi_service_find_or_init(modem->qmi, QMI_SERVICE_WDS);
	int idx;

	modem_bearer_clear(modem);
	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++)
		modem->bearer[idx].wanted = family_wanted(modem, idx);
	modem->starts_pending = 0;

	/* CONFIGURE_MODEM wrote the profile before this config (qmi.sh writes
	 * it on every setup): the modem refuses a family the profile lacks,
	 * and a session without an APN uses the profile's */
	if (modem->profile_stale && family_of_modified_profile(modem) >= 0) {
		/* DW5821E, 2026-12-26: with the APN taken out of the profile and
		 * the modem still attached, every start network was refused
		 * (verbose 2/242, null APN disallowed); with the radio off and on
		 * the network gave its own. The bring-up from POWEROFF does that
		 * and writes the profile on its way. */
		if (modem->attach_stale) {
			modem_log(modem, LOGL_INFO, "The APN was removed: radio off and on for the network's own");
			osmo_fsm_inst_state_chg(fi, MODEM_ST_POWEROFF, 3, 0);
			return;
		}
		if (!modem->qmi->wds.profile_id) {
			tx_wds_get_profile_list(modem, wds, wds_get_profile_list_cb);
			return;
		}
		if (!write_profile(modem, wds))
			return;
	}

	start_bearers(modem);
}

/* start the families again that had no service; false when there is none
 * with tries left */
static bool start_again(struct modem *modem)
{
	bool again[__MODEM_BEARER_MAX] = {};
	int idx, n = 0;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		struct modem_bearer *bearer = &modem->bearer[idx];

		if (!bearer->wanted || bearer->up || !bearer->no_service || bearer->retries >= START_RETRIES_MAX)
			continue;
		again[idx] = true;
		n++;
	}

	/* counted first: a start that can't be sent is answered at once */
	modem->starts_pending = n;
	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		if (!again[idx])
			continue;
		modem_log(modem, LOGL_INFO, "%s: there was no service yet, starting it again", bearer_name(idx));
		modem->bearer[idx].retries++;
		modem->bearer[idx].no_service = false;
		wds_start_bearer(modem, idx);
	}
	return n > 0;
}

/* The session was asked for under the APN's full name, and the network does
 * not know that one: nothing came up, or a renew lost a family that the
 * session before had. Ask for the configured APN at once. True when that was
 * started. */
static bool full_name_back(struct osmo_fsm_inst *fi, bool up, bool no_service)
{
	struct modem *modem = fi->priv;
	bool lost = false, refused = false;
	int idx;

	if (!modem->apn_full || !modem->want_up)
		return false;
	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		struct modem_bearer *bearer = &modem->bearer[idx];

		if (!bearer->wanted || bearer->up)
			continue;
		lost |= modem->renewing ? modem->renew_had[idx] : !up && !no_service;
		refused |= bearer->start_err == QMI_PROTOCOL_ERROR_CALL_FAILED && !bearer->no_service;
	}
	if (!lost)
		return false;

	modem_log(modem, LOGL_NOTICE, "The APN's full name did not work, back to the configured one");
	/* without service, an answer or a registration it was not the name's fault */
	modem->apn_full_refused = refused && !modem->rereg_detaching;
	modem->apn_full = false;
	modem_stop_session(modem, false);
	modem_bearer_clear(modem);
	/* a renew goes on until there is a session: "renewing" stays */
	osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
	return true;
}

/* every wanted family answered: go LIVE with what came up */
static void modem_start_done(struct osmo_fsm_inst *fi)
{
	struct modem *modem = fi->priv;
	int idx, err = 0, failed = -1;
	bool up = false, no_service = false;
	char *reason;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		if (modem->bearer[idx].up) {
			up = true;
		} else if (modem->bearer[idx].wanted) {
			no_service |= modem->bearer[idx].no_service;
			if (failed < 0) {
				failed = idx;
				err = modem->bearer[idx].start_err;
			}
		}
	}

	/* one family was refused because the modem was not attached yet, and
	 * the other one waited for that and is up now: start the first again */
	if (up && no_service && start_again(modem))
		return;
	if (full_name_back(fi, up, no_service))
		return;
	/* the next "registered" starts the next try, before the backoff ends;
	 * a modem that goes on refusing is left to the backoff */
	modem->start_no_service = !up && no_service && modem->backoff < T_NO_SERVICE_BACKOFF_S;

	if (failed < 0) {
		uqmid_modem_set_last_error(modem, NULL);
		osmo_fsm_inst_state_chg(fi, MODEM_ST_LIVE, 0, 0);
		return;
	}

	/* a family that did not start stays down until the next start */
	reason = talloc_asprintf(modem, "%s: %s", bearer_name(failed),
				 err > 0 ? uqmid_error_str(err) : "start network failed");
	if (up) {
		uqmid_modem_set_last_error(modem, reason);
		osmo_fsm_inst_state_chg(fi, MODEM_ST_LIVE, 0, 0);
	} else {
		modem_session_lost(fi, reason);
	}
	talloc_free(reason);
}

static void wds_first_settings_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg);

static void modem_st_start_iface(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;
	int idx = (long) data;
	struct modem_bearer *bearer;
	bool disable_autoconnect = true;

	/* the profile is written before the sessions start; data is the error */
	switch (event) {
	case MODEM_EV_RX_GET_PROFILE_LIST:
		if (data) {
			modem_log(modem, LOGL_ERROR, "No 3GPP profile to put the APN in");
			uqmid_modem_set_last_error(modem, "Modem has no 3GPP profile");
			osmo_fsm_inst_state_chg(fi, MODEM_ST_FAILED, 0, 0);
		} else if (write_profile(modem, uqmi_service_find_or_init(modem->qmi, QMI_SERVICE_WDS))) {
			start_bearers(modem);
		}
		return;
	case MODEM_EV_RX_MODIFIED_PROFILE:
		/* go on with the profile as it is: start network names the error */
		if (data)
			modem->profile_stale = true;
		start_bearers(modem);
		return;
	}

	if (idx < 0 || idx >= __MODEM_BEARER_MAX)
		return;
	bearer = &modem->bearer[idx];

	switch (event) {
	case MODEM_EV_RX_STARTED:
		if (bearer->start_err == QMI_PROTOCOL_ERROR_NO_EFFECT && !bearer->restart) {
			/* the client still has a session from before: stop it
			 * ("this client's session" handle) and start once more */
			modem_log(modem, LOGL_INFO, "%s: a session is already up, restarting it", bearer_name(idx));
			bearer->restart = true;
			if (!tx_wds_stop_network(modem, bearer_wds(modem, idx), wds_stop_network_cb, 0xffffffff,
						 &disable_autoconnect))
				break;
		}

		if (!bearer->start_err) {
			bearer->up = true;
			modem_log(modem, LOGL_INFO, "%s: session started", bearer_name(idx));
		}

		if (modem->starts_pending && --modem->starts_pending == 0)
			modem_start_done(fi);
		/* the other family is still starting: tell of this one */
		if (fi->state == MODEM_ST_START_IFACE && modem->starts_pending && bearer->up)
			tx_wds_get_current_settings(modem, bearer_wds(modem, idx), wds_first_settings_cb);
		break;
	case MODEM_EV_RX_STOPPED:
		if (bearer->restart && bearer->start_err == QMI_PROTOCOL_ERROR_NO_EFFECT) {
			bearer->start_err = 0;
			wds_start_bearer(modem, idx);
		}
		break;
	default:
		/* late answers and indications of the session before */
		break;
	}
}

static void ipv4_to_sockaddr(const uint32_t wds_ip, struct sockaddr_in *addr)
{
	memset(addr, 0, sizeof(*addr));
	addr->sin_family = AF_INET;
	addr->sin_addr.s_addr = htonl(wds_ip);
}

static void ipv6_to_sockaddr(const uint16_t *wds_ip6, struct sockaddr_in6 *addr)
{
	int i;

	memset(addr, 0, sizeof(*addr));
	addr->sin6_family = AF_INET6;
	/* the parser gives 8 u16 in host order */
	for (i = 0; i < 8; i++) {
		addr->sin6_addr.s6_addr[2 * i] = wds_ip6[i] >> 8;
		addr->sin6_addr.s6_addr[2 * i + 1] = wds_ip6[i] & 0xff;
	}
}

static int netmask_to_prefix(uint32_t mask)
{
	int prefix = 0;

	while (mask & 0x80000000) {
		prefix++;
		mask <<= 1;
	}
	return prefix;
}

/* the IPv6 prefix of two addresses, masked to prefix_length bits, is the same */
static bool ipv6_prefix_equal(const struct sockaddr_storage *a, const struct sockaddr_storage *b,
			      unsigned int prefix_length)
{
	const uint8_t *pa = ((const struct sockaddr_in6 *)a)->sin6_addr.s6_addr;
	const uint8_t *pb = ((const struct sockaddr_in6 *)b)->sin6_addr.s6_addr;
	unsigned int bytes, bits;

	if (prefix_length > 128)
		prefix_length = 128;
	bytes = prefix_length / 8;
	bits = prefix_length % 8;
	if (memcmp(pa, pb, bytes))
		return false;
	return !bits || !((pa[bytes] ^ pb[bytes]) & (0xff << (8 - bits)));
}

/* the settings that netifd uses: a change of these is a new session for it.
 * IPv6: only the prefix and its length. Some modems (DW5821E) give the same
 * prefix with a new interface identifier and gateway in every answer;
 * netifd keeps the address of the session's start. */
static bool bearer_settings_differ(int idx, const struct modem_bearer *a, const struct modem_bearer *b)
{
	if (idx == MODEM_BEARER_IPV6)
		return a->addr.ss_family != b->addr.ss_family || a->prefix != b->prefix ||
		       !ipv6_prefix_equal(&a->addr, &b->addr, a->prefix);

	return memcmp(&a->addr, &b->addr, sizeof(a->addr)) || a->prefix != b->prefix ||
	       memcmp(&a->gateway, &b->gateway, sizeof(a->gateway)) ||
	       memcmp(&a->dns1, &b->dns1, sizeof(a->dns1)) || memcmp(&a->dns2, &b->dns2, sizeof(a->dns2));
}

static const char *bearer_addr_str(const struct modem_bearer *bearer, char *buf, size_t len)
{
	const struct sockaddr_storage *ss = &bearer->addr;
	const void *addr = ss->ss_family == AF_INET6 ? (const void *)&((const struct sockaddr_in6 *)ss)->sin6_addr
						     : (const void *)&((const struct sockaddr_in *)ss)->sin_addr;

	if (!ss->ss_family || !inet_ntop(ss->ss_family, addr, buf, len))
		return "none";
	return buf;
}

/* a family is up while the other one is still starting: the address event
 * lets the protocol handler ask for its lease already. LIVE reads the
 * settings again for status. */
static void wds_first_settings_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_wds_get_current_settings_response res = {};
	int idx = bearer_of(modem, service);
	struct sockaddr_storage addr = {};
	char buf[INET6_ADDRSTRLEN];
	const void *ip;

	if (idx < 0 || modem->fi->state != MODEM_ST_START_IFACE || !modem->bearer[idx].up || req->ret || !msg ||
	    qmi_parse_wds_get_current_settings_response(msg, &res))
		return;

	if (idx == MODEM_BEARER_IPV4 && res.set.ipv4_address) {
		ipv4_to_sockaddr(res.data.ipv4_address, (struct sockaddr_in *)&addr);
		ip = &((struct sockaddr_in *)&addr)->sin_addr;
	} else if (idx == MODEM_BEARER_IPV6 && res.set.ipv6_address) {
		ipv6_to_sockaddr(res.data.ipv6_address.address, (struct sockaddr_in6 *)&addr);
		ip = &((struct sockaddr_in6 *)&addr)->sin6_addr;
	} else {
		return;
	}
	if (inet_ntop(addr.ss_family, ip, buf, sizeof(buf)))
		uqmid_ubus_address_event(modem, idx == MODEM_BEARER_IPV6 ? 6 : 4, buf);
}

/* every get current settings of a check answered */
static void modem_settings_done(struct modem *modem)
{
	bool first = !modem->session_ready;

	modem->session_ready = true;
	if (!first && !modem->settings_changed)
		return;
	modem->settings_changed = false;
	if (!first)
		modem->session_start = time(NULL);
	modem->session++;
	uqmid_ubus_session_event(modem, first ? "started" : "changed");
}

static void modem_settings_answered(struct modem *modem)
{
	if (modem->settings_pending && --modem->settings_pending == 0)
		modem_settings_done(modem);
}

static void wds_get_current_settings_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;
	struct qmi_wds_get_current_settings_response res = {};
	int idx = bearer_of(modem, service);
	struct modem_bearer *bearer, now = {};
	char old_buf[INET6_ADDRSTRLEN], new_buf[INET6_ADDRSTRLEN];
	int ret;

	if (idx < 0 || modem->fi->state != MODEM_ST_LIVE)
		return;
	bearer = &modem->bearer[idx];

	/* req->ret: the modem's error, or < 0 without answer; without message
	 * and without ret the request was not sent */
	ret = req->ret ? req->ret : msg ? qmi_parse_wds_get_current_settings_response(msg, &res) : -1;
	if (ret < 0 && modem->session_ready) {
		/* no answer to a check: the next one asks again */
		modem_log(modem, LOGL_NOTICE, "%s: no answer to get current settings", bearer_name(idx));
		modem_settings_answered(modem);
		return;
	}
	if (ret) {
		/* without addresses netifd can't use the session, and a modem
		 * that refuses them has no session: start it again */
		modem_log(modem, LOGL_ERROR, "%s: failed to get the current settings: %d/%s", bearer_name(idx), ret,
			  uqmid_error_str(ret));
		modem->settings_pending = 0;
		modem_session_lost(modem->fi, "Failed to get the current settings");
		return;
	}

	now.mtu = res.set.mtu ? res.data.mtu : 0;
	if (idx == MODEM_BEARER_IPV4) {
		if (!res.set.ipv4_address) {
			modem_log(modem, LOGL_ERROR, "IPv4: the modem gave no address");
			modem_settings_answered(modem);
			return;
		}
		ipv4_to_sockaddr(res.data.ipv4_address, (struct sockaddr_in *)&now.addr);
		now.prefix = res.set.ipv4_gateway_subnet_mask ?
			     netmask_to_prefix(res.data.ipv4_gateway_subnet_mask) : 32;
		if (res.set.ipv4_gateway_address)
			ipv4_to_sockaddr(res.data.ipv4_gateway_address, (struct sockaddr_in *)&now.gateway);
		if (res.set.primary_ipv4_dns_address)
			ipv4_to_sockaddr(res.data.primary_ipv4_dns_address, (struct sockaddr_in *)&now.dns1);
		if (res.set.secondary_ipv4_dns_address)
			ipv4_to_sockaddr(res.data.secondary_ipv4_dns_address, (struct sockaddr_in *)&now.dns2);
	} else {
		if (!res.set.ipv6_address) {
			modem_log(modem, LOGL_ERROR, "IPv6: the modem gave no address");
			modem_settings_answered(modem);
			return;
		}
		ipv6_to_sockaddr(res.data.ipv6_address.address, (struct sockaddr_in6 *)&now.addr);
		now.prefix = res.data.ipv6_address.prefix_length;
		if (res.set.ipv6_gateway_address)
			ipv6_to_sockaddr(res.data.ipv6_gateway_address.address, (struct sockaddr_in6 *)&now.gateway);
		if (res.set.ipv6_primary_dns_address)
			ipv6_to_sockaddr(res.data.ipv6_primary_dns_address, (struct sockaddr_in6 *)&now.dns1);
		if (res.set.ipv6_secondary_dns_address)
			ipv6_to_sockaddr(res.data.ipv6_secondary_dns_address, (struct sockaddr_in6 *)&now.dns2);
	}

	if (!bearer->addr.ss_family) {
		modem_log(modem, LOGL_INFO, "%s: got the current settings, address %s", bearer_name(idx),
			  bearer_addr_str(&now, new_buf, sizeof(new_buf)));
	} else if (bearer_settings_differ(idx, bearer, &now)) {
		/* the modem set the session up again on its own */
		modem_log(modem, LOGL_NOTICE, "%s: the modem changed the session settings, address %s -> %s",
			  bearer_name(idx), bearer_addr_str(bearer, old_buf, sizeof(old_buf)),
			  bearer_addr_str(&now, new_buf, sizeof(new_buf)));
		modem->settings_changed = true;
	} else if (idx == MODEM_BEARER_IPV6) {
		/* same prefix: keep the address, gateway and DNS of the
		 * session's start, as on the interface */
		bearer->mtu = now.mtu;
		modem_settings_answered(modem);
		return;
	}

	bearer->addr = now.addr;
	bearer->prefix = now.prefix;
	bearer->gateway = now.gateway;
	bearer->dns1 = now.dns1;
	bearer->dns2 = now.dns2;
	bearer->mtu = now.mtu;
	modem_settings_answered(modem);
}

/* read the current settings of every family that is up */
static void modem_check_settings(struct modem *modem)
{
	int idx, n = 0;

	if (modem->settings_pending)
		return;
	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++)
		n += modem->bearer[idx].up;
	if (!n) {
		modem_settings_done(modem);
		return;
	}

	/* a request that can't be sent is answered at once, without message */
	modem->settings_pending = n;
	for (idx = 0; idx < __MODEM_BEARER_MAX && modem->fi->state == MODEM_ST_LIVE; idx++) {
		if (modem->bearer[idx].up)
			tx_wds_get_current_settings(modem, bearer_wds(modem, idx), wds_get_current_settings_cb);
	}
}

static void modem_check_soon(struct modem *modem)
{
	if (modem->check_soon)
		return;
	modem->check_soon = true;
	osmo_timer_schedule(&modem->fi->timer, T_CHECK_SOON_S, 0);
}

static void modem_st_live_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;

	modem->backoff = 0;
	modem->renewing = false;
	modem->service_lost = false;
	modem->session_start = time(NULL);
	modem->session_ready = false;
	modem->settings_changed = false;
	modem->settings_pending = 0;
	modem->check_soon = false;

	/* down came while the session was starting */
	if (!modem->want_up) {
		modem_stop_iface(fi);
		return;
	}

	osmo_timer_schedule(&fi->timer, T_SESSION_CHECK_S, 0);
	modem_check_settings(modem);
}

static void modem_st_live(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;
	int idx = (long) data;

	switch (event) {
	case MODEM_EV_RX_PACKET_DISCONNECTED:
		/* the indication of our own stop: wait for the stop answers */
		if (!modem->want_up || modem->stops_pending)
			break;
		if (idx >= 0 && idx < __MODEM_BEARER_MAX)
			modem->bearer[idx].up = false;
		modem_session_lost(fi, "Connection lost");
		break;
	default:
		break;
	}
}

/* --- REREGISTER: detached, attaching again with the radio on -------------- */

static void nas_attach_cb(struct qmi_service *service, struct qmi_request *req, struct qmi_msg *msg)
{
	struct modem *modem = req->cb_data;

	if (modem->fi->state != MODEM_ST_REREGISTER)
		return;
	/* NO_EFFECT: attached already, or on the way */
	if (req->ret && req->ret != QMI_PROTOCOL_ERROR_NO_EFFECT) {
		modem_log(modem, LOGL_ERROR, "Attach failed: %d/%s", req->ret, uqmid_error_str(req->ret));
		modem->rereg_refused = true;
		return;
	}
	modem->rereg_attaching = true;
}

static void modem_attach(struct modem *modem)
{
	struct qmi_service *nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);

	modem->rereg_refused = false;
	if (nas)
		tx_nas_attach_detach(modem, nas, nas_attach_cb, QMI_NAS_PS_ATTACH_ACTION_ATTACH, modem);
}

/* The starts of before the detach get no callback any more: START_IFACE would
 * take a late answer for the one of the new start. */
static void forget_starts(struct modem *modem)
{
	struct qmi_service *wds;
	struct qmi_request *req;
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		wds = modem->bearer[idx].wanted ? bearer_wds(modem, idx) : NULL;
		if (!wds)
			continue;
		list_for_each_entry(req, &wds->reqs, list)
			if (req->cb == wds_start_network_cb || req->cb == wds_set_ip_family_cb ||
			    req->cb == wds_stop_network_cb || req->cb == wds_first_settings_cb)
				req->cb = NULL;
	}
}

/* the detach ended the sessions */
static void modem_st_reregister_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;
	int idx;

	forget_starts(modem);
	modem_bearer_clear(modem);
	/* still ours: the packet_service events of the detach come after its
	 * answer on some modems, before it on others */
	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++)
		modem->bearer[idx].wanted = family_wanted(modem, idx);
	modem->start_no_service = false;
	modem->backoff = 0;
	modem->reconnect_pending = false;
	modem->service_lost = false;
	modem->rereg_waited = 0;
	modem->rereg_attaching = false;
	modem_attach(modem);
}

static void modem_st_reregister(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	switch (event) {
	case MODEM_EV_RX_REGISTERED:
		/* REGISTERED starts the session when up asked for one */
		osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
		break;
	default:
		/* late answers and indications of the session that ended */
		break;
	}
}

static void modem_reregister_timer(struct osmo_fsm_inst *fi)
{
	struct modem *modem = fi->priv;
	struct qmi_service *nas = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);

	modem->rereg_waited += T_REREGISTER_POLL_S;
	if (modem->rereg_waited >= T_REREGISTER_MAX_S) {
		/* never leave the modem detached: it does not come back alone */
		modem_log(modem, LOGL_ERROR, "Not attached after %d seconds: radio off and on", T_REREGISTER_MAX_S);
		modem->rereg_radio = true;
		osmo_fsm_inst_state_chg(fi, MODEM_ST_POWEROFF, 3, 0);
		return;
	}
	osmo_timer_schedule(&fi->timer, T_REREGISTER_POLL_S, 0);
	if (modem->rereg_waited == T_REREGISTER_AGAIN_S || modem->rereg_refused)
		modem_attach(modem);
	else if (nas)
		uqmi_service_send_simple(nas, qmi_set_nas_get_serving_system_request, nas_attach_poll_cb, modem);
}

bool modem_fsm_can_reregister(struct modem *modem)
{
	switch (modem->fi->state) {
	case MODEM_ST_REGISTERED:
	case MODEM_ST_START_IFACE:
	case MODEM_ST_LIVE:
		return true;
	default:
		return false;
	}
}

/* the modem took the detach of reregister */
void modem_fsm_detached(struct modem *modem)
{
	/* a down or up meanwhile may be stopping the session */
	if (modem_fsm_can_reregister(modem) || modem->fi->state == MODEM_ST_STOP_IFACE)
		osmo_fsm_inst_state_chg(modem->fi, MODEM_ST_REREGISTER, T_REREGISTER_POLL_S, 0);
}

/* --- renew: a new data connection without registering again --------------- */

/* A modem keeps the data connection it registered with when the session stops
 * and hands the same one, with the same addresses, to the next session that
 * asks for the same APN. An APN has two names: the configured one and the one
 * with the operator identifier behind it (internet.mnc001.mcc001.gprs, 3GPP TS
 * 23.003, 9.1). To the network they are one APN, to the modem two. The modem
 * registers with the configured one (the profile keeps it), so a session under
 * the full name has a connection of its own, which ends with the session: each
 * renew asks for the full name. Going back to the configured name would give
 * the connection of the registration again, as old as that is. */

bool modem_fsm_can_renew(struct modem *modem)
{
	return modem->fi->state == MODEM_ST_LIVE && modem->want_up && !modem->renewing &&
	       !modem->rereg_detaching;
}

/* every family has an APN that can take apn_oi behind it */
bool modem_fsm_apn_has_full_name(struct modem *modem)
{
	int idx;

	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++) {
		const char *apn = family_apn(modem, idx);
		size_t len = apn ? strlen(apn) : 0;

		if (!family_wanted(modem, idx))
			continue;
		if (!len || len + strlen(modem->apn_oi) > APN_MAX)
			return false;
		/* it is the full name already */
		if (len > 5 && !strcasecmp(apn + len - 5, ".gprs"))
			return false;
	}
	return true;
}

/* the next session start asks for the configured APN */
void modem_fsm_forget_full_name(struct modem *modem)
{
	modem->apn_full_refused = false;
	modem->apn_full = false;
}

/* stop the session and start the next one under the APN's full name */
void modem_fsm_renew(struct modem *modem)
{
	int idx;

	modem->apn_full = true;
	modem->renewing = true;
	for (idx = 0; idx < __MODEM_BEARER_MAX; idx++)
		modem->renew_had[idx] = modem->bearer[idx].up;
	modem_stop_iface(modem->fi);
}

static void modem_st_failed(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
}

static void modem_st_destroy_onenter(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;

	/* Removing the modem leaves the radio and a running data session as
	 * they are (like uqmi did); ifdown stops the session first. Only the
	 * client ids are released. */
	if (modem->qmi)
		qmi_device_close(modem->qmi, 5000);
}
static void modem_st_destroy(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
}

static int modem_fsm_timer_cb(struct osmo_fsm_inst *fi)
{
	struct modem *modem = fi->priv;
	struct qmi_service *service;

	switch (fi->state) {
	case MODEM_ST_GONE: {
		char driver[64];

		/* back as another kind of node (the modem moved to MBIM): QMI
		 * requests there would starve the MBIM client, so stay gone
		 * until it is a QMI node again */
		if (!uqmid_modem_node_is_qmi(modem, driver, sizeof(driver))) {
			if (!modem->gone_other_driver) {
				modem_log(modem, LOGL_INFO, "Device is back with driver %s, not qmi_wwan: waiting",
					  driver);
				modem->gone_other_driver = true;
			}
			osmo_timer_schedule(&fi->timer, T_GONE_POLL_S, 0);
			break;
		}
		if (uqmid_modem_open(modem)) {
			osmo_timer_schedule(&fi->timer, T_GONE_POLL_S, 0);
			break;
		}
		modem->gone_other_driver = false;
		modem_log(modem, LOGL_INFO, "Device is back");
		osmo_fsm_inst_state_chg(fi, MODEM_ST_RESYNC, T_SYNC_S, N_FAILURE);
		break;
	}
	case MODEM_ST_UNRESPONSIVE:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_RESYNC, T_SYNC_S, N_FAILURE);
		break;
	case MODEM_ST_RESYNC:
		/* the CTL sync request did not even fail: same as no answer */
		osmo_fsm_inst_dispatch(fi, MODEM_EV_RX_SYNC_FAILED, NULL);
		break;
	case MODEM_ST_POWEROFF:
		service = uqmi_service_find(modem->qmi, QMI_SERVICE_DMS);
		uqmi_service_send_simple(service, qmi_set_dms_get_operating_mode_request, dms_get_operating_mode_cb,
					 modem);
		break;
	case MODEM_ST_NETSEARCH:
		/* configure's timeout, counted at each poll while up asks for a
		 * session, as qmi.sh counts from ifup */
		modem->netsearch_waited = modem->want_up ? modem->netsearch_waited + NAS_SERVICE_POLL_TIMEOUT_S : 0;
		if (modem->config.timeout && modem->netsearch_waited >= modem->config.timeout) {
			uqmid_modem_set_last_error(modem, "Network registration failed");
			osmo_fsm_inst_state_chg(fi, MODEM_ST_FAILED, 0, 0);
			break;
		}
		service = uqmi_service_find(modem->qmi, QMI_SERVICE_NAS);
		if (!service) {
			modem_log(modem, LOGL_ERROR, "NAS service doesn't exist");
			return 1;
		}
		uqmi_service_send_simple(service, qmi_set_nas_get_serving_system_request, get_serving_system_cb, modem);
		osmo_timer_schedule(&fi->timer, NAS_SERVICE_POLL_TIMEOUT_S, 0);
		break;
	case MODEM_ST_LIVE:
		modem->check_soon = false;
		osmo_timer_schedule(&fi->timer, T_SESSION_CHECK_S, 0);
		modem_check_settings(modem);
		break;
	case MODEM_ST_STOP_IFACE:
		modem_log(modem, LOGL_ERROR, "No answer to stop network, the session is taken as stopped");
		modem_bearer_clear(modem);
		osmo_fsm_inst_state_chg(fi, MODEM_ST_REGISTERED, 0, 0);
		break;
	case MODEM_ST_REREGISTER:
		modem_reregister_timer(fi);
		break;
	case MODEM_ST_REGISTERED:
		/* the reconnect wait is over */
		modem->reconnect_pending = false;
		if (modem->want_up)
			osmo_fsm_inst_state_chg(fi, MODEM_ST_START_IFACE, 0, 0);
		break;
	default:
		switch (fi->T) {
		case N_FAILURE:
			modem_log(modem, LOGL_ERROR, "State timedout. Entering failure state");
			osmo_fsm_inst_state_chg(fi, MODEM_ST_FAILED, 0, 0);
			break;
		}

		break;
	}

	return 0;
}

static void modem_fsm_allstate_action(struct osmo_fsm_inst *fi, uint32_t event, void *data)
{
	struct modem *modem = fi->priv;

	switch (event) {
	case MODEM_EV_REQ_DESTROY:
		osmo_fsm_inst_state_chg(fi, MODEM_ST_DESTROY, 0, 0);
		break;
	case MODEM_EV_REQ_GONE:
		if (fi->state == MODEM_ST_DESTROY || fi->state == MODEM_ST_GONE)
			break;
		/* set before the state change: the state event carries it */
		uqmid_modem_set_last_error(modem, "Device removed");
		osmo_fsm_inst_state_chg(fi, MODEM_ST_GONE, T_GONE_POLL_S, N_REOPEN);
		break;
	case MODEM_EV_REQ_UP:
		switch (fi->state) {
		case MODEM_ST_POWEROFF:
			osmo_fsm_inst_state_chg(fi, MODEM_ST_WAIT_UIM, 0, 0);
			break;
		case MODEM_ST_REGISTERED:
			osmo_timer_del(&fi->timer);
			modem->reconnect_pending = false;
			osmo_fsm_inst_state_chg(fi, MODEM_ST_START_IFACE, 0, 0);
			break;
		case MODEM_ST_FAILED:
			/* start over, as an ifup runs qmi.sh from the start */
			osmo_fsm_inst_state_chg(fi, MODEM_ST_RESYNC, T_SYNC_S, N_FAILURE);
			break;
		default:
			/* the states on the way to REGISTERED look at want_up */
			break;
		}
		break;
	case MODEM_EV_REQ_DOWN:
		switch (fi->state) {
		case MODEM_ST_LIVE:
			modem_stop_iface(fi);
			break;
		case MODEM_ST_REGISTERED:
			osmo_timer_del(&fi->timer);
			modem->reconnect_pending = false;
			break;
		default:
			/* START_IFACE stops the session once it is up */
			break;
		}
		break;
	case MODEM_EV_REQ_RESYNC:
		switch (fi->state) {
		case MODEM_ST_IDLE:
		case MODEM_ST_RESYNC:
		case MODEM_ST_GONE:
		case MODEM_ST_UNRESPONSIVE:
		case MODEM_ST_DESTROY:
			break;
		default:
			osmo_fsm_inst_state_chg(fi, MODEM_ST_RESYNC, T_SYNC_S, N_FAILURE);
			break;
		}
		break;
	}
}

static void modem_fsm_state_chg_cb(struct osmo_fsm_inst *fi, uint32_t old_state)
{
	struct modem *modem = fi->priv;

	/* LIVE sets or clears last_error itself (see modem_start_done) */
	uqmid_ubus_modem_state_event(modem, osmo_fsm_state_name(fi->fsm, old_state));
}

static const struct osmo_fsm_state modem_states[] = {
	[MODEM_ST_IDLE] = {
		.in_event_mask = S(MODEM_EV_REQ_START),
		.out_state_mask = S(MODEM_ST_RESYNC) | LIFECYCLE_STATES,
		.name = "UNCONFIGURED",
		.action = modem_st_unconfigured,
	},
	[MODEM_ST_RESYNC] = {
		.in_event_mask = S(MODEM_EV_RX_SYNC) | S(MODEM_EV_RX_SYNC_FAILED),
		.out_state_mask = S(MODEM_ST_GET_VERSION)
				  | S(MODEM_ST_FAILED)
				  | LIFECYCLE_STATES,
		.name = "RESYNC",
		.action = modem_st_resync,
		.onenter = modem_st_resync_onenter,
	},
	[MODEM_ST_GET_VERSION] = {
		.in_event_mask = S(MODEM_EV_RX_VERSION) | S(MODEM_EV_RX_FAILED),
		.out_state_mask = S(MODEM_ST_GET_MODEL) | LIFECYCLE_STATES,
		.name = "GET_VERSION",
		.action = modem_st_get_version,
		.onenter = modem_st_get_version_onenter,
	},
	[MODEM_ST_GET_MODEL] = {
		.in_event_mask = S(MODEM_EV_RX_MODEL) |
				 S(MODEM_EV_RX_MANUFACTURER) |
				 S(MODEM_EV_RX_REVISION) |
				 S(MODEM_EV_RX_IMEI),
		.out_state_mask = S(MODEM_ST_POWEROFF) | S(MODEM_ST_FAILED) | LIFECYCLE_STATES,
		.name = "GET_MODEL",
		.action = modem_st_get_model,
		.onenter = modem_st_get_model_onenter,
	},
	[MODEM_ST_POWEROFF] = {
		.in_event_mask = S(MODEM_EV_RX_POWEROFF)
				 | S(MODEM_EV_RX_POWERON)
				 | S(MODEM_EV_RX_POWERSET)
				 | S(MODEM_EV_RX_FAILED),
		.out_state_mask = S(MODEM_ST_CONFIGURE_MODEM)
				  | LIFECYCLE_STATES
				  | S(MODEM_ST_WAIT_UIM),
		.name = "POWEROFF",
		.action = modem_st_poweroff,
		.onenter = modem_st_poweroff_onenter,
	},
	[MODEM_ST_WAIT_UIM] = {
		.in_event_mask = S(MODEM_EV_REQ_SIM_READY),
		.out_state_mask = S(MODEM_ST_CONFIGURE_MODEM) | LIFECYCLE_STATES,
		.name = "WAIT_UIM",
		.action = modem_st_wait_uim,
		.onenter = modem_st_wait_uim_onenter,
	},
	[MODEM_ST_CONFIGURE_MODEM] = {
		.in_event_mask = S(MODEM_EV_RX_GET_PROFILE_LIST)
				 | S(MODEM_EV_RX_MODIFIED_PROFILE),
		.out_state_mask = S(MODEM_ST_CONFIGURE_KERNEL) | S(MODEM_ST_FAILED) | LIFECYCLE_STATES,
		.name = "CONFIGURE_MODEM",
		.action = modem_st_configure_modem,
		.onenter = modem_st_configure_modem_onenter,
	},
	[MODEM_ST_CONFIGURE_KERNEL] = {
		.in_event_mask = S(MODEM_EV_RX_SUCCEED) | S(MODEM_EV_RX_FAILED),
		.out_state_mask = S(MODEM_ST_POWERON) | S(MODEM_ST_FAILED) | LIFECYCLE_STATES,
		.name = "CONFIGURE_KERNEL",
		.action = modem_st_configure_kernel,
		.onenter = modem_st_configure_kernel_onenter,
	},
	[MODEM_ST_POWERON] = {
		.in_event_mask = S(MODEM_EV_RX_POWEROFF)
				 | S(MODEM_EV_RX_POWERON)
				 | S(MODEM_EV_RX_POWERSET),
		.out_state_mask = S(MODEM_ST_NETSEARCH) | S(MODEM_ST_FAILED) | LIFECYCLE_STATES,
		.name = "POWERON",
		.action = modem_st_poweron,
		.onenter = modem_st_poweron_onenter,
	},
	[MODEM_ST_NETSEARCH] = {
		.in_event_mask = S(MODEM_EV_RX_REGISTERED)
				 | S(MODEM_EV_RX_UNREGISTERED)
				 | S(MODEM_EV_RX_SEARCHING)
				 | S(MODEM_EV_RX_FAILED)
				 | S(MODEM_EV_RX_SUBSCRIBED)
				 | S(MODEM_EV_RX_SUBSCRIBE_FAILED),
		.out_state_mask = S(MODEM_ST_REGISTERED) | S(MODEM_ST_FAILED) | LIFECYCLE_STATES,
		.name = "NETSEARCH",
		.action = modem_st_netsearch,
		.onenter = modem_st_netsearch_onenter,
	},
	[MODEM_ST_REGISTERED] = {
		/* late answers from the session that just ended */
		.in_event_mask = S(MODEM_EV_RX_SUCCEED)
				 | S(MODEM_EV_RX_FAILED)
				 | S(MODEM_EV_RX_STARTED)
				 | S(MODEM_EV_RX_STOPPED)
				 | S(MODEM_EV_RX_PACKET_DISCONNECTED),
		.out_state_mask = S(MODEM_ST_START_IFACE) | S(MODEM_ST_REREGISTER) | LIFECYCLE_STATES,
		.name = "REGISTERED",
		.action = modem_st_registered,
		.onenter = modem_st_registered_onenter,
	},
	[MODEM_ST_START_IFACE] = {
		.in_event_mask = S(MODEM_EV_RX_SUCCEED)
				 | S(MODEM_EV_RX_FAILED)
				 | S(MODEM_EV_RX_GET_PROFILE_LIST)
				 | S(MODEM_EV_RX_MODIFIED_PROFILE)
				 | S(MODEM_EV_RX_STARTED)
				 | S(MODEM_EV_RX_STOPPED)
				 | S(MODEM_EV_RX_PACKET_DISCONNECTED),
		.out_state_mask = S(MODEM_ST_LIVE) | S(MODEM_ST_REGISTERED) | S(MODEM_ST_POWEROFF) |
				  S(MODEM_ST_FAILED) | S(MODEM_ST_REREGISTER) | LIFECYCLE_STATES,
		.name = "START_IFACE",
		.action = modem_st_start_iface,
		.onenter = modem_st_start_iface_onenter,
	},
	[MODEM_ST_LIVE] = {
		.in_event_mask = S(MODEM_EV_RX_SUCCEED) | S(MODEM_EV_RX_FAILED)
				 | S(MODEM_EV_RX_STARTED)
				 | S(MODEM_EV_RX_STOPPED)
				 | S(MODEM_EV_RX_PACKET_DISCONNECTED),
		.out_state_mask = S(MODEM_ST_REGISTERED) | S(MODEM_ST_STOP_IFACE) | S(MODEM_ST_REREGISTER)
				  | LIFECYCLE_STATES,
		.name = "LIVE",
		.action = modem_st_live,
		.onenter = modem_st_live_onenter,
	},
	[MODEM_ST_FAILED] = {
		.in_event_mask = 0,
		.out_state_mask = LIFECYCLE_STATES,
		.name = "FAILED",
		.action = modem_st_failed,
		// .onenter = modem_st_live_onenter,s
	},
	[MODEM_ST_DESTROY] = {
		.in_event_mask = 0,
		.out_state_mask = 0,
		.name = "DESTROY",
		.action = modem_st_destroy,
		.onenter = modem_st_destroy_onenter,
	},
	[MODEM_ST_GONE] = {
		.in_event_mask = 0,
		.out_state_mask = S(MODEM_ST_RESYNC) | S(MODEM_ST_DESTROY),
		.name = "GONE",
		.action = modem_st_gone,
		.onenter = modem_st_gone_onenter,
	},
	[MODEM_ST_UNRESPONSIVE] = {
		.in_event_mask = 0,
		.out_state_mask = S(MODEM_ST_RESYNC) | S(MODEM_ST_GONE) | S(MODEM_ST_DESTROY),
		.name = "UNRESPONSIVE",
		.action = modem_st_unresponsive,
	},
	[MODEM_ST_STOP_IFACE] = {
		/* late answers and the indications of the stop */
		.in_event_mask = S(MODEM_EV_RX_SUCCEED)
				 | S(MODEM_EV_RX_FAILED)
				 | S(MODEM_EV_RX_STARTED)
				 | S(MODEM_EV_RX_STOPPED)
				 | S(MODEM_EV_RX_PACKET_DISCONNECTED),
		.out_state_mask = S(MODEM_ST_REGISTERED) | S(MODEM_ST_REREGISTER) | LIFECYCLE_STATES,
		.name = "STOP_IFACE",
		.action = modem_st_stop_iface,
	},
	[MODEM_ST_REREGISTER] = {
		.in_event_mask = S(MODEM_EV_RX_SUCCEED)
				 | S(MODEM_EV_RX_FAILED)
				 | S(MODEM_EV_RX_REGISTERED)
				 | S(MODEM_EV_RX_STARTED)
				 | S(MODEM_EV_RX_STOPPED)
				 | S(MODEM_EV_RX_PACKET_DISCONNECTED),
		.out_state_mask = S(MODEM_ST_REGISTERED) | S(MODEM_ST_POWEROFF) | LIFECYCLE_STATES,
		.name = "REREGISTER",
		.action = modem_st_reregister,
		.onenter = modem_st_reregister_onenter,
	},
};

static struct osmo_fsm modem_fsm = {
	.name = "MODEM",
	.states = modem_states,
	.num_states = ARRAY_SIZE(modem_states),
	.allstate_event_mask = S(MODEM_EV_REQ_DESTROY) | S(MODEM_EV_REQ_GONE) | S(MODEM_EV_REQ_RESYNC)
			       | S(MODEM_EV_REQ_UP) | S(MODEM_EV_REQ_DOWN),
	.allstate_action = modem_fsm_allstate_action,
	//    .cleanup = modem_fsm_cleanup,
	.timer_cb = modem_fsm_timer_cb,
	.event_names = modem_event_names,
	.pre_term = NULL,
	.state_chg_cb = modem_fsm_state_chg_cb,
};

struct osmo_fsm_inst *modem_fsm_alloc(struct modem *modem)
{
	return osmo_fsm_inst_alloc(&modem_fsm, modem, modem, LOGL_DEBUG, modem->name);
}

static __attribute__((constructor)) void on_dso_load_ctx(void)
{
	OSMO_ASSERT(osmo_fsm_register(&modem_fsm) == 0);
}
