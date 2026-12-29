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

#ifndef __UQMID_MODEM_H
#define __UQMID_MODEM_H

#include "sim.h"
#include <libubus.h>
#include <netinet/in.h>
#include <time.h>

#define PATH_LEN 128

// try to get osmocom fsm into here?
struct modem_config {
	bool configured;
	char *apn;
	char *username;
	char *password;
	char *pin;
	char *puk;
	bool roaming;
	uint8_t pdp_type;
	/* reconnect with backoff when the network drops the session */
	bool autoconnect;
	/* 0: keep the MTU the modem reports */
	uint32_t mtu;
	/* NULL: the IPv6 session uses apn */
	char *v6apn;
	/* QmiWdsAuthentication, valid with auth_set */
	bool auth_set;
	uint8_t auth;
	/* 3GPP profile index, 0: not configured (v6profile 0: profile) */
	uint8_t profile;
	uint8_t v6profile;
	/* QmiNasRatModePreference mask, 0: leave the modem's modes */
	uint16_t modes;
	/* enum modem_plmn; mcc and mnc for MODEM_PLMN_MANUAL */
	uint8_t plmn;
	bool plmn_3digit_mnc;
	uint16_t mcc;
	uint16_t mnc;
	/* seconds in NETSEARCH before FAILED, 0: no limit */
	uint32_t timeout;
};

enum modem_plmn {
	/* leave the network selection as it is */
	MODEM_PLMN_KEEP,
	MODEM_PLMN_AUTOMATIC,
	MODEM_PLMN_MANUAL,
};

enum modem_bearer_family {
	MODEM_BEARER_IPV4,
	MODEM_BEARER_IPV6,
	__MODEM_BEARER_MAX
};

struct modem_bearer {
	/* the configured pdptype asks for this family */
	bool wanted;
	/* start network gave a packet data handle */
	bool up;
	/* restarting a session the WDS client still had */
	bool restart;
	/* QMI error of the last start network, 0 on success */
	int start_err;
	/* ... which was refused because the modem had no service yet */
	bool no_service;
	/* starts again after such a refusal, see modem_start_done */
	uint8_t retries;
	uint32_t handle;
	/* from get current settings; ss_family is 0 until they arrived */
	struct sockaddr_storage addr;
	uint8_t prefix;
	struct sockaddr_storage gateway;
	struct sockaddr_storage dns1;
	struct sockaddr_storage dns2;
	uint32_t mtu;
};

struct wwan_conf {
	bool raw_ip;
	bool pass_through;
};


/* the longest modem name add_modem takes */
#define UQMID_MODEM_NAME_MAX 64

struct modem {
	char *name;
	/*! path to the device. /dev/cdc-wdm */
	char *device;
	/*! gone, and the node came back bound to another driver (logged once) */
	bool gone_other_driver;
	/*! IMEI including LUN check digit */
	char *imei;
	/*! 2 digit software version */
	char *imeisv;
	/*! CDMA MEID id - hopefully we never need this */
	char *meid;
	char path[PATH_LEN];

	/* Either usb or usbmisc of cdc-wdm0 */
	char *subsystem_name;
	struct {
		/* network device name. e.g. wwan0 */
		char *dev;
		char *sysfs;
		struct wwan_conf config;

		/* uqmid won't do any sysfs/kernel configuration */
		bool skip_configuration;
	} wwan;

	char *manuf;
	char *model;
	char *rev;

	/* unsure if iccid should be here */
	char *iccid; /* up to 20 digits (ITU-T E.118) */
	char imsi[16];

	struct modem_config config;
	struct {
		/* Radio Access Technology */
		int rat;
		/* Mobile Country Code */
		int mcc;
		/* Mobile Network Code */
		int mnc;
		/* len can be 2 or 3 */
		int mnc_len;
		/* Operator name, can be from Sim or network. */
		char *operator_name;
		/* attached to Circuit Switch/Voice */
		bool cs;
		/* attached to Packet Switch/Data */
		bool ps;
		/* if an error happened and the modem should stay off */
		char *error;
	} state;

	/* one data session per IP family, see docs/ubus-api.md */
	struct modem_bearer bearer[__MODEM_BEARER_MAX];
	/* when the session came up, for status' uptime */
	time_t session_start;
	/* start network answers LIVE waits for */
	unsigned int starts_pending;
	/* stop network answers down waits for */
	unsigned int stops_pending;
	/* get current settings answers the session check waits for */
	unsigned int settings_pending;
	/* the first settings of the session arrived: status reports it */
	bool session_ready;
	/* the session check found other settings than before */
	bool settings_changed;
	/* a session check is due soon (after an indication) */
	bool check_soon;
	/* counts the sessions and their address changes, see status */
	uint32_t session;

	/* the protocol handler asked for a data session (up), see docs/ubus-api.md */
	bool want_up;
	/* seconds to wait before the next reconnect, doubles up to a limit */
	unsigned int backoff;
	/* a reconnect timer runs in REGISTERED */
	bool reconnect_pending;
	/* configure changed what the modem's profile holds since it was
	 * written: the next session start writes it first */
	bool profile_stale;
	/* configure took the APN out of that profile while the radio was on.
	 * Without one the network gives its own, and it does that when the
	 * modem attaches: the next session start has the radio off and on
	 * around the profile */
	bool attach_stale;
	/* the modem said it is not registered since the last session: when
	 * it registers again, a waiting reconnect starts at once */
	bool service_lost;
	/* seconds REREGISTER has waited for the attach */
	unsigned int rereg_waited;
	/* the modem took the attach: from now on "attached" is the new one */
	bool rereg_attaching;
	/* the modem refused the attach, the timer asks again */
	bool rereg_refused;
	/* reregister sent its detach: a session that ends now starts again,
	 * also without autoconnect */
	bool rereg_detaching;
	/* reregister took the radio off: it goes on again without up, too */
	bool rereg_radio;
	/* renew: the operator identifier of the card's home network, which
	 * makes an APN its full name (3GPP TS 23.003, 9.1) */
	char apn_oi[24];
	/* the sessions ask for the full name now, see modem_fsm_renew */
	bool apn_full;
	/* the network refused the full name: renew does not try it again */
	bool apn_full_refused;
	/* a renew started the session that is coming up, and the families the
	 * session before it had */
	bool renewing;
	bool renew_had[__MODEM_BEARER_MAX];
	/* the last start failed without service: the next "registered" starts
	 * again, but not over and over, see modem_start_done */
	bool start_no_service;
	/* seconds NETSEARCH has polled while up asked, for config.timeout */
	uint32_t netsearch_waited;

	struct {
		/*! sim_fsm instance */
		struct osmo_fsm_inst *fi;
		/* Do we found a valid simcard */
		bool init;
		/* Certain modems (and maybe simcards) support either unlocking the sim via pin1 or upin. */
		enum uqmi_sim_state state;
		bool use_upin;
		bool use_uim;
		bool requires_unlock;
		/* when we tried the configured pin once */
		bool pin_tried;
		bool puk_tried;
		/* the slot was powered off and on during this check */
		bool power_cycled;
		/* the card is in error or its application is illegal, not absent */
		bool card_error;
		/* the state the last sim event sent */
		const char *event_state;
		/* last_error holds a SIM reason */
		bool error_set;
		int pin_retries;
		int puk_retries;
	} sim;

	/* NULL while the device is gone */
	struct qmi_dev *qmi;

	/* last QMI error text or uqmid reason, see docs/ubus-api.md */
	char *last_error;

	struct list_head list;
	struct ubus_object ubus;

	/*! modem_fsm instance */
	struct osmo_fsm_inst *fi;
};

extern struct list_head uqmid_modems;

int uqmid_modem_add(const char *name, const char *device, bool qmi_over_mbim);
bool uqmid_modem_node_is_qmi(const struct modem *modem, char *driver, size_t len);
int uqmid_modem_reachable(struct modem *modem);
int uqmid_modem_up(struct modem *modem);
int uqmid_modem_down(struct modem *modem);
/* ret: 0, or the modem's error or < 0 without an answer */
typedef void (*uqmid_modem_reregister_cb)(void *data, int ret);
int uqmid_modem_reregister(struct modem *modem, uqmid_modem_reregister_cb cb, void *cb_data);
int uqmid_modem_renew(struct modem *modem, uqmid_modem_reregister_cb cb, void *cb_data);
int uqmid_modem_open(struct modem *modem);
void uqmid_modem_close(struct modem *modem);
void uqmid_modem_set_last_error(struct modem *modem, const char *error);
int uqmid_modem_remove(struct modem *modem);
int uqmid_modem_start(struct modem *modem);
int uqmid_modem_configured(struct modem *modem, bool new_secret);
void uqmid_modem_set_error(struct modem *modem, const char *error);

typedef void (*uqmid_modem_get_opmode_cb)(void *data, int opmode_err, int opmode);
int uqmid_modem_get_opmode(struct modem *modem, uqmid_modem_get_opmode_cb cb, void *cb_data);
int uqmid_modem_networkstatus(struct modem *modem);
struct modem *uqmid_modem_find_by_device(const char *device);
struct modem *uqmid_modem_find_by_name(const char *name);

#endif /* __UQMID_MODEM_H */
