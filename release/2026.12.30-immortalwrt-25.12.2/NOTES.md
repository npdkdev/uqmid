# uqmid 2026.12.30-r1 for ImmortalWrt 25.12.2 (aarch64_generic)

The two `.bin` files are the `.apk` packages as built, copied unchanged.
Rename them to `.apk` before use.

| File | Package | Size (bytes) | sha256 |
|---|---|---|---|
| `uqmid-2026.12.30-r1.bin` | `uqmid-2026.12.30-r1.apk` | 111565 | `3a279bb8647266fb81fc3a07f515ed2df5296615dd5d8e8c272d71c2ca7f0671` |
| `uqmi-2026.12.30-r1.bin` | `uqmi-2026.12.30-r1.apk` | 9368 | `2c448ba54278e5db910836545ddfcb25173b6f48bb483d6fb1da4d3c46bc4ac6` |

## Changes since 2026.12.29 (PR 24)

- **`renew`**: `ubus call uqmid.modem.<name> renew` gives a new data
  connection, with new addresses, while the modem stays registered. A
  network that refuses it keeps the session it had asked for with the
  configured APN, and later calls fail with `NOT_SUPPORTED`: use
  `reregister` there.
- **The lease**: the watch lets the old one go while the next session is
  being started, and asks for the new one when the session is up.
- **`reregister`** also goes on when a session was just being stopped.

## Measured on a DW5821E (IM3, ImmortalWrt 25.12.2)

Requests every 100 ms over the modem; the longest gap between two answers.
The packages of this release:

| `renew` | IPv4 out | address |
|---|---|---|
| 1 | 1.01 s | new |
| 2 | 1.00 s | new |
| 3 | 1.11 s | new |
| 4 | 1.10 s | new |
| 5 | 1.02 s | new |
| 6 | 0.99 s | new |

0.65 to 0.8 s of that is the modem and the network. `reregister` takes 3 s.
Not measured with an XL card.

## Build

- Source commit: `ce4c35dcdca2f61a90cb98ae374b8ca7ffae78d2` (branch
  `uqmid-2026.12.30`: `master` at `e7990f10c1eb7c9a27e76431b95ca7013f4deb4b`
  plus the version line in `openwrt/uqmid/Makefile`)
- SDK: `immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`,
  sha256 `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98`
- `scripts/build-sdk.sh <sdk dir>` once, then
  `make package/uqmid/clean package/uqmid/compile` for this source, as a
  normal user on x86_64 (Debian 13); no compiler warning in uqmid
- Feeds, as pinned by the SDK: base `4fc16f2985a358bd43bb522e43f05395fcbd6ed5`,
  packages `84bd86384928955b568988ca0e09e2c78c75173d`

The runtime dependencies are the same as in 2026.12.29.

## Checks

| Check | Result |
|---|---|
| `check-package-size.sh uqmid usr/sbin/uqmid 307200` | passed: 246333 bytes, 244253 loaded |
| `check-package-size.sh uqmi sbin/uqmi 40960` | passed: 28635 bytes, 24915 loaded |
| `check-install.sh --static` | passed: 16 PASS, 0 failed, 0 missing |
| installed on the router (upgrade with `apk add`) | the session came back by itself |

## Tests

x86_64, Debian 13, native build, with `UQMID_REQUIRE_ALL=1`.

- Whole suite with an earlier build of `renew`: 869 run, 869 passed.
- After the last change (`renew` stays with the full name, and the lease let
  go earlier) the modules it touches ran again: 191 run, 191 passed.
