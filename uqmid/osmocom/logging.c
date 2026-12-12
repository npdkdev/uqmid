/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdarg.h>
#include <stdio.h>

#include "logging.h"

/* messages below this level are left out; uqmid -d sets LOGL_DEBUG */
int uqmid_log_level = LOGL_INFO;

/* info goes to stdout and the rest to stderr, so that procd logs them as
 * daemon.info and daemon.err */
void uqmid_log(int level, const char *fmt, ...)
{
	FILE *out = level >= LOGL_NOTICE ? stderr : stdout;
	va_list ap;

	va_start(ap, fmt);
	vfprintf(out, fmt, ap);
	va_end(ap);
}
