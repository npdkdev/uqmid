# SPDX-License-Identifier: GPL-2.0-or-later
#
# OpenWrt packages built from this repository (the source is copied from
# the repository this file is in, see Build/Prepare):
#
#   uqmid  the daemon, netifd's "proto uqmid", the hotplug entry and the
#          init script
#   uqmi   the uqmi command as a client of uqmid, and a "proto qmi" handler
#          that hands old configs to uqmid; it replaces upstream uqmi
#
# Replacing upstream uqmi: upstream's package is also called "uqmi" and
# installs the same two files (/sbin/uqmi, /lib/netifd/proto/qmi.sh). This
# one keeps the name and has a higher version, which both opkg and apk take
# as an upgrade: the files change owner and nothing is left of the old uqmi
# that opens the device. PKG_VERSION is the date of this source and must
# stay above upstream's PKG_SOURCE_DATE (2025-07-30 in OpenWrt 24.10 and
# 25.12, version 2025.07.30~7914da43-r2). scripts/check-install.sh checks
# the replacement with the package manager of each release, and
# docs/migration.md says how to keep it (hold or pin) and how to go back.

include $(TOPDIR)/rules.mk

PKG_NAME:=uqmid
PKG_VERSION:=2026.12.26
PKG_RELEASE:=1

PKG_LICENSE:=GPL-2.0-or-later
PKG_MAINTAINER:=

PKG_BUILD_DEPENDS:=perl/host

include $(INCLUDE_DIR)/package.mk
include $(INCLUDE_DIR)/cmake.mk

SOURCE_TOP:=$(abspath $(CURDIR)/../..)

define Package/uqmid
  SECTION:=net
  CATEGORY:=Network
  SUBMENU:=WWAN
  DEPENDS:=+libubox +libblobmsg-json +libjson-c +libubus +libtalloc \
	+kmod-usb-net +kmod-usb-net-qmi-wwan +wwan
  TITLE:=QMI modem daemon
endef

define Package/uqmid/description
  uqmid keeps QMI modems connected, exports every uqmi command on ubus and
  brings the modem up for netifd's "proto uqmid".
endef

define Package/uqmi
  SECTION:=net
  CATEGORY:=Network
  SUBMENU:=WWAN
  DEPENDS:=+uqmid +libubox +libblobmsg-json +libjson-c +libubus \
	+kmod-usb-net +kmod-usb-net-qmi-wwan +wwan
  TITLE:=uqmi command line, as a client of uqmid
endef

# The kernel modules and wwan are upstream uqmi's dependencies. uqmi keeps
# them, not only uqmid: opkg upgrades uqmi before it installs uqmid, and
# removes upstream's dependencies as orphans if the new uqmi does not have
# them (scripts/check-install.sh, migrate).
define Package/uqmi/description
  The uqmi command, with uqmi's options and output, sent to uqmid on ubus
  instead of opening the modem. Old "proto qmi" interfaces are handed to
  uqmid. Replaces the upstream uqmi package.
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	$(CP) $(SOURCE_TOP)/CMakeLists.txt $(SOURCE_TOP)/qmi-errors.h \
		$(SOURCE_TOP)/common $(SOURCE_TOP)/data $(SOURCE_TOP)/uqmi \
		$(SOURCE_TOP)/uqmid $(PKG_BUILD_DIR)/
endef

TARGET_CFLAGS += -I$(STAGING_DIR)/usr/include
CMAKE_OPTIONS += -DBUILD_UQMID=ON

# cdc-wdm devices come with SUBSYSTEM=usbmisc, so the hotplug entry goes
# under usbmisc (as the script's own header says), not usb.
define Package/uqmid/install
	$(INSTALL_DIR) $(1)/usr/sbin
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmid/uqmid $(1)/usr/sbin/
	$(INSTALL_DIR) $(1)/lib/netifd/proto
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmid/uqmid.proto.sh \
		$(1)/lib/netifd/proto/uqmid.sh
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmid/uqmid.watch.sh \
		$(1)/lib/netifd/uqmid-watch.sh
	$(INSTALL_DIR) $(1)/etc/hotplug.d/usbmisc
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/uqmid/uqmid.hotplug.sh \
		$(1)/etc/hotplug.d/usbmisc/01-uqmid
	$(INSTALL_DIR) $(1)/etc/init.d
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmid/uqmid.init.sh \
		$(1)/etc/init.d/uqmid
endef

# An upgrade replaces /usr/sbin/uqmid but not the daemon procd runs:
# default_postinst only "start"s the init script, and procd leaves a running
# instance with the same command alone, so the old daemon goes on from the
# deleted file ("/usr/sbin/uqmid (deleted)" in /proc/<pid>/exe). If a uqmid
# runs a binary that is no longer /usr/sbin/uqmid, note the qmi and uqmid
# interfaces that are up, restart uqmid and bring those interfaces up again
# (a short data gap). The process is checked, not only whether one runs,
# because with apk this runs after default_postinst, which has already
# started a uqmid that was not running (on a fresh install, or after it was
# stopped): that one runs the new file and is left alone. Only on a live
# system, not when the package goes into an image.
define Package/uqmid/postinst
#!/bin/sh
if [ -z "$${IPKG_INSTROOT}" ]; then
	uqmid_old=
	for uqmid_pid in $$(pidof uqmid); do
		[ "$$(readlink "/proc/$$uqmid_pid/exe")" = /usr/sbin/uqmid ] || uqmid_old=1
	done
	if [ -n "$$uqmid_old" ]; then
		uqmid_ifaces=$$(ubus call network.interface dump 2>/dev/null | jsonfilter \
			-e "@.interface[@.up=true && @.proto='qmi'].interface" \
			-e "@.interface[@.up=true && @.proto='uqmid'].interface")
		logger -t uqmid "upgrade: restarting uqmid, then ifup $${uqmid_ifaces:-(no interface up)}"
		/etc/init.d/uqmid restart
		for uqmid_iface in $$uqmid_ifaces; do
			ifup "$$uqmid_iface"
		done
	fi
fi
endef

define Package/uqmi/install
	$(INSTALL_DIR) $(1)/sbin
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmi/uqmi $(1)/sbin/
	$(INSTALL_DIR) $(1)/lib/netifd/proto
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmid/qmi.proto.sh \
		$(1)/lib/netifd/proto/qmi.sh
endef

$(eval $(call BuildPackage,uqmid))
$(eval $(call BuildPackage,uqmi))
