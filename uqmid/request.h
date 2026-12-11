/*
 * uqmid -- tiny QMI support implementation
 *
 * The raw request method (uqmid/request.c).
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version.
 */

#ifndef __UQMID_REQUEST_H
#define __UQMID_REQUEST_H

#include <libubus.h>

/* ubus call uqmid.modem.<name> request {...} (docs/ubus-api.md, "request") */
extern const struct blobmsg_policy uqmid_request_policy[4];
int uqmid_request_handler(struct ubus_context *ctx, struct ubus_object *obj,
			  struct ubus_request_data *req, const char *method,
			  struct blob_attr *msg);

#endif /* __UQMID_REQUEST_H */
