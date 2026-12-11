/*
 * uqmi -- tiny QMI support implementation
 *
 * LOC (location, GNSS) commands, added for uqmid (docs/ubus-api.md,
 * service note "loc"). Upstream uqmi has no LOC commands.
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

/*
 * LOC is built only once data/qmi-service-loc.json is there (QMI_HAVE_LOC,
 * CMakeLists.txt). Each entry ends in a comma, so commands.h lists these
 * without one and the list stays valid when they are left out.
 */
#ifdef QMI_HAVE_LOC
#define __uqmi_loc_commands \
	__uqmi_command(loc_interval_ms, interval-ms, required, CMD_TYPE_OPTION), \
	__uqmi_command(loc_start, loc-start, no, QMI_SERVICE_LOC), \
	__uqmi_command(loc_stop, loc-stop, no, QMI_SERVICE_LOC),
#else
#define __uqmi_loc_commands
#endif

#define loc_helptext \
		"  --loc-start:                      Start GNSS; NMEA arrives as the uqmid nmea event\n" \
		"    --interval-ms <ms>:             Time between position reports (100-3600000, default 1000)\n" \
		"  --loc-stop:                       Stop GNSS\n" \

