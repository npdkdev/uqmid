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

int uqmid_cmd_init(void);
/* the <service>_<command> methods and the uqmi method of a modem object */
int uqmid_cmd_methods(const struct ubus_method **methods);
/* the modem is being removed: fail its calls */
void uqmid_cmd_modem_gone(struct modem *modem);

#endif /* __UQMID_CMD_H */
