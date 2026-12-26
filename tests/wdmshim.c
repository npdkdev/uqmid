/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * LD_PRELOAD shim for tests/test_wdm.py: the fake device is a pty, which
 * takes any number of bytes at any time. This makes writes to it behave
 * like writes to the kernel's cdc-wdm (drivers/usb/class/cdc-wdm.c):
 *
 *   - one write() is one encapsulated command, whatever is in it;
 *   - while a command is on its way (WDM_IN_USE) a non-blocking write()
 *     fails with EAGAIN. Here that lasts WDMSHIM_BUSY_MS after a write.
 *
 * A command with anything but one QMUX frame is taken and never answered,
 * as a Dell DW5821E did (2026-12-26). WDMSHIM_LOG gets a line per call:
 * "write <bytes> <frames>" or "busy".
 *
 * The device is every terminal above stderr, which in a test is the fake
 * device alone.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static ssize_t (*real_write)(int fd, const void *buf, size_t count);
static long long busy_until;
static int log_fd = -1;

static long long now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

static void note(const char *line, int len)
{
	const char *path = getenv("WDMSHIM_LOG");

	if (log_fd < 0 && path)
		log_fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0644);
	if (log_fd >= 0 && real_write(log_fd, line, len) < 0)
		log_fd = -1;
}

/* the QMUX frames in buf: marker 0x01, then the length of the rest */
static int frames(const unsigned char *buf, size_t count)
{
	int n = 0;

	while (count >= 3 && buf[0] == 0x01) {
		size_t len = (buf[1] | buf[2] << 8) + 1;

		if (len > count)
			break;
		buf += len;
		count -= len;
		n++;
	}

	return count ? -1 : n;
}

ssize_t write(int fd, const void *buf, size_t count)
{
	const char *ms = getenv("WDMSHIM_BUSY_MS");
	char line[64];
	long long now;
	int n;

	if (!real_write)
		real_write = dlsym(RTLD_NEXT, "write");
	if (fd <= STDERR_FILENO || !isatty(fd))
		return real_write(fd, buf, count);

	now = now_ms();
	if (now < busy_until) {
		note("busy\n", 5);
		errno = EAGAIN;
		return -1;
	}
	busy_until = now + (ms ? atoi(ms) : 20);

	n = frames(buf, count);
	note(line, snprintf(line, sizeof(line), "write %zu %d\n", count, n));
	if (n != 1)
		return count;

	return real_write(fd, buf, count);
}
