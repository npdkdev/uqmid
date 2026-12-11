/*
 * uqmi -- tiny QMI support implementation
 *
 * SAR (0x11): the RF SAR state, see docs/ubus-api.md, "Service `sar`".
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

#define __uqmi_sar_commands \
	__uqmi_command(sar_get_state, sar-rf-get-state, no, QMI_SERVICE_SAR), \
	__uqmi_command(sar_set_state, sar-rf-set-state, required, QMI_SERVICE_SAR)

#define sar_helptext \
		"  --sar-rf-get-state:                         Get the RF SAR state\n" \
		"  --sar-rf-set-state <state>:                 Set the RF SAR state (state: 0-8, 0 is the default)\n" \

