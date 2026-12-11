# uqmi: a client of uqmid over ubus (docs/ubus-api.md, "The uqmi client").
# It keeps uqmi's command line but never opens the device: upstream's
# dev.c and run.c are gone, and common/mbim.c and the command handlers
# are not linked. uqmid builds the
# handlers (uqmi/commands.c) itself, see uqmid/CMakeLists.txt.

FIND_PATH(ubus_include_dir libubus.h)
IF(BUILD_STATIC)
	FIND_LIBRARY(ubus_library NAMES libubus.a)
ELSE(BUILD_STATIC)
	FIND_LIBRARY(ubus_library NAMES ubus)
ENDIF(BUILD_STATIC)

ADD_EXECUTABLE(uqmi uqmi.c client.c)
# commands.h needs the generated message headers (for the option table)
ADD_DEPENDENCIES(uqmi gen-headers)

TARGET_LINK_LIBRARIES(uqmi ${ubus_library} ${LIBS})
TARGET_INCLUDE_DIRECTORIES(uqmi PRIVATE ${ubus_include_dir} ${ubox_include_dir} ${blobmsg_json_include_dir} ${json_include_dir} ${CMAKE_SOURCE_DIR})

INSTALL(TARGETS uqmi
	RUNTIME DESTINATION sbin
)
