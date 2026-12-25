# uqmid 2026.12.26-r1 for ImmortalWrt 25.12.2 (aarch64_generic)

The two `.bin` files are the `.apk` packages as built, copied unchanged.
Rename them to `.apk` before use.

| File | Package | Size (bytes) | sha256 |
|---|---|---|---|
| `uqmid-2026.12.26-r1.bin` | `uqmid-2026.12.26-r1.apk` | 107417 | `0f068ec1bf7c92ba35f7c1f23d676d4eaf4fdce058bfd424af8628271444ffd0` |
| `uqmi-2026.12.26-r1.bin` | `uqmi-2026.12.26-r1.apk` | 9368 | `a754ea8567b0d61c404316a14ec59834cab0568e047c653622f5411438f4dbdf` |

## Build

- Source commit: `ebcc06664e3c09fa6a22a7a90ec8bf45dd0754e1` (`master`), no source file changed
- SDK: `immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`
- SDK sha256: `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98` (checked)
- Command: `scripts/build-sdk.sh <sdk dir>`, as a normal user
- Feeds, as pinned by the SDK: base `4fc16f2985a358bd43bb522e43f05395fcbd6ed5`,
  packages `84bd86384928955b568988ca0e09e2c78c75173d`

## Runtime dependencies as built

Read from the packages with `apk adbdump`; both have arch `aarch64_generic`.

- uqmid: kmod-usb-net, kmod-usb-net-qmi-wwan, libblobmsg-json20260213, libc,
  libjson-c5, libtalloc, libubox20260213, libubus20251202, wwan
- uqmi: kmod-usb-net, kmod-usb-net-qmi-wwan, libblobmsg-json20260213, libc,
  libjson-c5, libubox20260213, libubus20251202, uqmid, wwan

## Checks

| Check | Result |
|---|---|
| `check-package-size.sh uqmid usr/sbin/uqmid 307200` | passed: 238045 bytes, 237221 loaded |
| `check-install.sh --static` | passed: 16 PASS, 0 failed, 0 missing |
| `uqmid` binary is aarch64 musl | yes: ELF64 AArch64, interpreter `/lib/ld-musl-aarch64.so.1` |
| `uqmid` binary contains `verbose_reason` | yes |
| `lib/netifd/proto/uqmid.sh` identical to `uqmid/uqmid.proto.sh` | yes |
| `lib/netifd/uqmid-watch.sh` identical to `uqmid/uqmid.watch.sh` | yes |

Not checked here: installing on a router, and the full (rootfs) mode of
`check-install.sh`, which needs x86_64 packages.
