
#ifndef _UQMID_LOGGING_H__
#define _UQMID_LOGGING_H__

#include "osmocom/logging.h"

/* uqmid logs to stdout (info and debug) and stderr (notice and up); procd
 * passes both on to the system log. Debug is left out unless uqmid runs
 * with -d (osmocom/logging.c). */
#define modem_log(modem, level, fmt, args...) \
	do { \
		if ((level) >= uqmid_log_level) \
			uqmid_log(level, "%s:%d " fmt "\n", (modem)->name, level, ## args); \
	} while (0)
#define service_log(service, level, fmt, args...) \
	do { \
		if ((level) >= uqmid_log_level) \
			uqmid_log(level, "%s:svc/%d:%d " fmt "\n", (service)->qmi->modem->name, \
				  (service)->service, level, ## args); \
	} while (0)

#define uqmid_log_at(level, fmt, args...) \
	do { \
		if ((level) >= uqmid_log_level) \
			uqmid_log(level, fmt, ## args); \
	} while (0)
#define LOG_ERROR(fmt, args...) uqmid_log_at(LOGL_ERROR, fmt, ## args)
#define LOG_INFO(fmt, args...) uqmid_log_at(LOGL_INFO, fmt, ## args)
#define LOG_DEBUG(fmt, args...) uqmid_log_at(LOGL_DEBUG, fmt, ## args)

#endif /* _UQMID_LOGGING_H__ */
