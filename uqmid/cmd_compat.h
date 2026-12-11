/*
 * Included before uqmi/commands.c when it is built into uqmid (see
 * uqmid/CMakeLists.txt): what the handlers write to stderr is kept for the
 * caller instead of going to uqmid's log. uqmi prints it on stderr.
 */
#ifndef __UQMID_CMD_COMPAT_H
#define __UQMID_CMD_COMPAT_H

#include <stdio.h>

int uqmid_cmd_fprintf(FILE *f, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
#define fprintf uqmid_cmd_fprintf

#endif
