/*
 * uqmid
 * Copyright (C) 2023 Alexander Couzens <lynxis@fe80.eu>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License version 2
 * as published by the Free Software Foundation
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 */
#ifndef __UQMID_UBUS_H
#define __UQMID_UBUS_H

#include <stddef.h>

struct modem;
struct ubus_context;
struct blob_attr;

extern struct ubus_context *ubus_ctx;
int uqmid_ubus_init(const char *path);

int uqmid_ubus_modem_add(struct modem *modem);
void uqmid_ubus_modem_destroy(struct modem *modem);
void uqmid_ubus_modem_state_event(struct modem *modem, const char *previous);
void uqmid_ubus_modem_event(struct modem *modem, const char *event, struct blob_attr *fields);
void uqmid_ubus_sim_event(struct modem *modem, const char *state);
void uqmid_ubus_packet_service_event(struct modem *modem, bool connected, int ip_family, int reason,
				     int verbose_type, int verbose_reason);
void uqmid_ubus_address_event(struct modem *modem, int ip_family, const char *address);
void uqmid_ubus_session_event(struct modem *modem, const char *reason);
const char *uqmid_state_str(const char *fsm_name, char *buf, size_t len);

#endif /* __UQMID_UBUS_H */
