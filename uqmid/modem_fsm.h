#ifndef __UQMID_MODEM_FSM_H
#define __UQMID_MODEM_FSM_H

enum modem_fsm_state {
	MODEM_ST_IDLE,
	MODEM_ST_RESYNC,
	MODEM_ST_GET_VERSION,
	MODEM_ST_GET_MODEL,
	MODEM_ST_POWEROFF,
	MODEM_ST_WAIT_UIM,
	MODEM_ST_CONFIGURE_MODEM,
	MODEM_ST_CONFIGURE_KERNEL,
	MODEM_ST_POWERON,
	MODEM_ST_NETSEARCH,
	MODEM_ST_REGISTERED,
	MODEM_ST_START_IFACE,
	MODEM_ST_LIVE,
	MODEM_ST_FAILED,
	MODEM_ST_DESTROY,
	/* new states go last: dump reports the state number */
	MODEM_ST_GONE,
	MODEM_ST_UNRESPONSIVE,
	MODEM_ST_STOP_IFACE,
	MODEM_ST_REREGISTER,
};

enum modem_fsm_event {
	MODEM_EV_REQ_START,

	MODEM_EV_REQ_SIM_READY,
	MODEM_EV_REQ_SIM_TERM,

	MODEM_EV_RX_SYNC,
	MODEM_EV_RX_VERSION,

	MODEM_EV_RX_MODEL,
	MODEM_EV_RX_MANUFACTURER,
	MODEM_EV_RX_REVISION,
	MODEM_EV_RX_IMEI,

	MODEM_EV_RX_POWEROFF,
	MODEM_EV_RX_POWERON,
	MODEM_EV_RX_POWERSET,

	MODEM_EV_RX_GET_PROFILE_LIST,
	MODEM_EV_RX_MODIFIED_PROFILE,

	MODEM_EV_RX_REGISTERED,
	MODEM_EV_RX_UNREGISTERED,
	MODEM_EV_RX_SEARCHING,

	MODEM_EV_RX_SUBSCRIBED,
	MODEM_EV_RX_SUBSCRIBE_FAILED,

	MODEM_EV_RX_STOPPED, /* stop network answered, data: bearer */

	MODEM_EV_RX_FAILED,
	MODEM_EV_RX_SUCCEED, /* a generic callback succeeded */
	MODEM_EV_REQ_DESTROY,

	MODEM_EV_REQ_GONE, /* the device node failed or went away */
	MODEM_EV_REQ_RESYNC, /* requests time out: forget the clients, CTL sync */
	MODEM_EV_RX_SYNC_FAILED,
	MODEM_EV_REQ_UP, /* the protocol handler wants a data session */
	MODEM_EV_REQ_DOWN, /* ... and no longer */
	MODEM_EV_RX_PACKET_DISCONNECTED, /* a session ended (indication), data: bearer */
	MODEM_EV_RX_STARTED, /* start network answered, data: bearer */
	_MODEM_EV_MAX
};

/* event masks are 32 bits wide */
_Static_assert(_MODEM_EV_MAX <= 32, "too many modem FSM events");


struct modem;
void modem_fsm_start(struct modem *modem);
struct osmo_fsm_inst *modem_fsm_alloc(struct modem *modem);
const char *modem_fsm_profile_apn(struct modem *modem);
bool modem_fsm_can_reregister(struct modem *modem);
void modem_fsm_detached(struct modem *modem);
bool modem_fsm_can_renew(struct modem *modem);
bool modem_fsm_apn_has_full_name(struct modem *modem);
void modem_fsm_renew(struct modem *modem);
void modem_fsm_forget_full_name(struct modem *modem);

#endif /* __UQMID_MODEM_FSM_H */
