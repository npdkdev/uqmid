/*
 * uqmi -- tiny QMI support implementation
 *
 * Thermal Mitigation Device service (TMD, 0x18). The messages are defined
 * by hand in data/qmi-service-tmd.json (libqmi has no TMD data file).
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

#define __uqmi_tmd_commands \
	__uqmi_command(tmd_get_devices, tmd-get-devices, no, QMI_SERVICE_TMD), \
	__uqmi_command(tmd_get_level, tmd-get-level, required, QMI_SERVICE_TMD)

#define tmd_helptext \
		"  --tmd-get-devices:                Get the thermal mitigation devices\n" \
		"  --tmd-get-level <device>:         Get the mitigation level of a device\n" \

