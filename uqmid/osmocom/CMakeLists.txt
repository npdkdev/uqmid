ADD_LIBRARY(osmofsm fsm.c utils.c timer.c logging.c)
TARGET_INCLUDE_DIRECTORIES(osmofsm PRIVATE ${ubox_include_dir})
