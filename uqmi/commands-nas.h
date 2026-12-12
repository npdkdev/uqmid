/*
 * uqmi -- tiny QMI support implementation
 *
 * Copyright (C) 2014-2015 Felix Fietkau <nbd@openwrt.org>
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

#define __uqmi_nas_commands \
	__uqmi_command(nas_do_set_system_selection, __set-system-selection, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_set_network_modes, set-network-modes, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_initiate_network_register, network-register, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_set_plmn, set-plmn, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_plmn, get-plmn, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_set_mcc, mcc, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_set_mnc, mnc, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_network_scan, network-scan, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_signal_info, get-signal-info, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_serving_system, get-serving-system, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_set_network_preference, set-network-preference, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_set_roaming, set-network-roaming, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_get_system_info, get-system-info, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_lte_cphy_ca_info, get-lte-cphy-ca-info, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_cell_location_info, get-cell-location-info, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_tx_rx_info, get-tx-rx-info, required, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_home_network, get-home-network, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_network_time, get-network-time, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_operator_name, get-operator-name, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_rf_band_info, get-rf-band-info, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_get_system_selection, get-system-selection, no, QMI_SERVICE_NAS), \
	__uqmi_command(nas_set_band_preference, band-preference, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_set_lte_bands, lte-bands, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_set_nr5g_sa_bands, nr5g-sa-bands, required, CMD_TYPE_OPTION), \
	__uqmi_command(nas_set_nr5g_nsa_bands, nr5g-nsa-bands, required, CMD_TYPE_OPTION) \

#define nas_helptext \
		"  --set-network-modes <modes>:      Set usable network modes (Syntax: <mode1>[,<mode2>,...])\n" \
		"                                    Available modes: all, lte, umts, gsm, cdma, td-scdma, 5gnr\n" \
		"  --set-network-preference <mode>:  Set preferred network mode to <mode>\n" \
		"                                    Available modes: auto, gsm, wcdma\n" \
		"  --set-network-roaming <mode>:     Set roaming preference:\n" \
		"                                    Available modes: any, off, only\n" \
		"  --network-scan:                   Initiate network scan\n" \
		"  --network-register:               Initiate network register\n" \
		"  --set-plmn:                       Register at specified network\n" \
		"    --mcc <mcc>:                    Mobile Country Code (0 - auto)\n" \
		"    --mnc <mnc>:                    Mobile Network Code\n" \
		"  --get-plmn:                       Get preferred network selection info\n" \
		"  --get-signal-info:                Get signal strength info\n" \
		"  --get-serving-system:             Get serving system info\n" \
		"  --get-system-info:                Get system info\n" \
		"  --get-lte-cphy-ca-info:           Get LTE Cphy CA Info\n" \
		"  --get-cell-location-info:         Get Cell Location Info\n" \
		"  --get-tx-rx-info <radio>:         Get TX/RX Info (gsm, umts, lte, 5gnr)\n" \
		"  --get-home-network:               Get home network\n" \
		"  --get-network-time:               Get the time the network sent (NITZ, UTC)\n" \
		"  --get-operator-name:              Get operator name\n" \
		"  --get-rf-band-info:               Get RF band information\n" \
		"  --get-system-selection:           Get system selection preference\n" \
		"  --band-preference <hex>:          Set band preference (64 bit mask)\n" \
		"  --lte-bands <bands>:              Set LTE bands (Syntax: <band1>[,<band2>,...])\n" \
		"  --nr5g-sa-bands <bands>:          Set 5G NR SA bands (Syntax: <band1>[,<band2>,...])\n" \
		"  --nr5g-nsa-bands <bands>:         Set 5G NR NSA bands (Syntax: <band1>[,<band2>,...])\n" \

