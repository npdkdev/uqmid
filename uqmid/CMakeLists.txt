
SET(UQMID_LIBS ${talloc_library} ${ubus_library})

SET(UQMID uqmid.c ddev.c ubus.c modem.c modem_fsm.c modem_tx.c services.c sim.c sim_fsm.c ctrl.c wwan.c gsmtap_util.c
	cmd.c cmd_table.c loc.c ${CMAKE_SOURCE_DIR}/uqmi/commands.c
	request.c events.c)

# uqmi's command handlers, built into uqmid; their stderr output goes to the
# caller (cmd_compat.h)
SET_SOURCE_FILES_PROPERTIES(${CMAKE_SOURCE_DIR}/uqmi/commands.c PROPERTIES
	COMPILE_FLAGS "-include ${CMAKE_CURRENT_SOURCE_DIR}/cmd_compat.h")

ADD_SUBDIRECTORY(osmocom)
ADD_EXECUTABLE(uqmid ${UQMID})
ADD_DEPENDENCIES(uqmid gen-headers gen-errors)

TARGET_LINK_LIBRARIES(uqmid osmofsm ${UQMID_LIBS} ${LIBS} common qmigen)
TARGET_INCLUDE_DIRECTORIES(uqmid PRIVATE ${ubus_include_dir} ${ubox_include_dir} ${blobmsg_json_include_dir} ${json_include_dir} ${talloc_include_dir} ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/uqmi)
INSTALL(TARGETS uqmid
	RUNTIME DESTINATION sbin
)


ADD_EXECUTABLE(testgsmtap gsmtap_util.c utils/test_gsmtap.c)
TARGET_LINK_LIBRARIES(testgsmtap ${LIBS} ${UQMID_LIBS})
TARGET_INCLUDE_DIRECTORIES(testgsmtap PRIVATE ${ubus_include_dir} ${ubox_include_dir} ${blobmsg_json_include_dir} ${json_include_dir} ${talloc_include_dir} ${CMAKE_SOURCE_DIR})

ADD_EXECUTABLE(test_sim test_sim.c sim.c)
TARGET_LINK_LIBRARIES(test_sim osmofsm)
ADD_TEST(NAME TestInstantiator
         COMMAND TestInstantiator)

