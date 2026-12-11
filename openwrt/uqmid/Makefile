# SPDX-License-Identifier: GPL-2.0-or-later
#
# OpenWrt package for building uqmid from this repository with the OpenWrt
# SDK (used by CI). The source is copied from the repository this file is in.
#
# Phase 0: builds uqmid only. The packages that replace upstream uqmi
# (uqmid and the client-only uqmi) come in phase 3, see docs/status.md.

include $(TOPDIR)/rules.mk

PKG_NAME:=uqmid
PKG_VERSION:=0.0.1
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
  DEPENDS:=+libubox +libblobmsg-json +libjson-c +libubus +libtalloc
  TITLE:=QMI modem daemon
endef

define Package/uqmid/description
  uqmid keeps QMI modems connected and exports every uqmi command on ubus.
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	$(CP) $(SOURCE_TOP)/CMakeLists.txt $(SOURCE_TOP)/qmi-errors.h \
		$(SOURCE_TOP)/common $(SOURCE_TOP)/data $(SOURCE_TOP)/uqmi \
		$(SOURCE_TOP)/uqmid $(PKG_BUILD_DIR)/
endef

TARGET_CFLAGS += -I$(STAGING_DIR)/usr/include
CMAKE_OPTIONS += -DBUILD_UQMID=ON

define Package/uqmid/install
	$(INSTALL_DIR) $(1)/usr/sbin
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/uqmid/uqmid $(1)/usr/sbin/
endef

$(eval $(call BuildPackage,uqmid))
