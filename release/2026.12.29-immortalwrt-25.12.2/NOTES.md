# uqmid 2026.12.29-r1 for ImmortalWrt 25.12.2 (aarch64_generic)

The two `.bin` files are the `.apk` packages as built, copied unchanged.
Rename them to `.apk` before use.

| File | Package | Size (bytes) | sha256 |
|---|---|---|---|
| `uqmid-2026.12.29-r1.bin` | `uqmid-2026.12.29-r1.apk` | 110242 | `8734c9bb685bf7a5e0965159e98fd8532baa522da0e32ff78c395d749eb905b5` |
| `uqmi-2026.12.29-r1.bin` | `uqmi-2026.12.29-r1.apk` | 9364 | `1902682ec7255cd5229d936699a5024b445e5e19c93c49ef6e96f886b3f3c43f` |

## Changes since 2026.12.28 (PR 22, `f2499f7`)

- **`reregister`**: `ubus call uqmid.modem.<name> reregister` registers with
  the network again over QMI while the radio stays on, then starts the
  session at once. When the modem is not attached after 16 seconds uqmid
  takes the radio off and on.
- **IPv4 is started again after "no service"**: a family that was refused
  because the modem was not attached yet, while the other one came up,
  stayed down until the next start.
- **Reconnect on "attached"**: a network that detaches the modem leaves it
  registered; the reconnect no longer waits for the end of its backoff.
- **IPv4 does not wait for IPv6**: new event `address`, and the watch asks
  for the lease when IPv4 is up.

## Measured on a DW5821E (XL, ImmortalWrt 25.12.2)

Requests every 150 ms over the modem, from the first failure to the first
answer. The packages of this release:

| `reregister` | IPv4 out | IPv6 out |
|---|---|---|
| 1 | 3.1 s | 3.3 s |
| 2 | 3.0 s | 3.3 s |

Three runs with the build before the last change gave 3.0, 3.0 and 3.1 s.
About 2.1 s is the modem attaching again. The same two messages sent by hand
through `request` with 2026.12.28 took 3.6 and 3.7 s.

## Build

- Source commit: `71b2cf354cf44f810d97055a54505b5e1c566048` (branch
  `uqmid-2026.12.29`: `master` at `6699ea5f640b0afb5b70ea6f444925220e00b4cf`
  plus the version line in `openwrt/uqmid/Makefile`)
- SDK: `immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`,
  sha256 `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98`
- `scripts/build-sdk.sh <sdk dir>` once, then
  `make package/uqmid/clean package/uqmid/compile` for this source, as a
  normal user on x86_64 (Debian 13); no compiler warning in uqmid
- Feeds, as pinned by the SDK: base `4fc16f2985a358bd43bb522e43f05395fcbd6ed5`,
  packages `84bd86384928955b568988ca0e09e2c78c75173d`

The runtime dependencies are the same as in 2026.12.28.

## Checks

| Check | Result |
|---|---|
| `check-package-size.sh uqmid usr/sbin/uqmid 307200` | passed: 246285 bytes, 242509 loaded |
| `check-package-size.sh uqmi sbin/uqmi 40960` | passed: 28635 bytes, 24915 loaded |
| `check-install.sh --static` | passed: 16 PASS, 0 failed, 0 missing |
| files compared with 2026.12.28 | uqmi: all identical; uqmid: `/usr/sbin/uqmid` and `/lib/netifd/uqmid-watch.sh` differ |
| installed on the router (upgrade with `apk add`) | the session came back by itself |

## Tests

x86_64, Debian 13, gcc 14, Python 3.13.5, native build, with
`UQMID_REQUIRE_ALL=1`; the modules and classes ran as separate processes, 4
at a time.

- Whole suite: 854 run, 854 passed. One change came after it (the
  `packet_service` events of the detach); the classes it touches ran again
  with one test more: 21 run, 21 passed.
- Stripped uqmid, native: 254008 bytes (budget 307200)
- uqmid anonymous memory, live: 260 KB without libc (budget 300 KB)
