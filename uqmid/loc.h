/*
 * uqmid -- tiny QMI support implementation
 *
 * LOC: NMEA indications as the nmea event (docs/ubus-api.md, service
 * note "loc").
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

#ifndef __UQMID_LOC_H
#define __UQMID_LOC_H

/*
 * Listen for NMEA indications on uqmid's main LOC client of every modem
 * that has one. Called by the uqmi LOC commands (uqmi/commands-loc.c)
 * before they register for the events; uses no type of either side.
 */
void uqmid_loc_attach(void);

#endif /* __UQMID_LOC_H */
