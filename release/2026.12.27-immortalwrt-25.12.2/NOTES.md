# uqmid 2026.12.27-r1 for ImmortalWrt 25.12.2 (aarch64_generic)

The two `.bin` files are the `.apk` packages as built, copied unchanged.
Rename them to `.apk` before use.

| File | Package | Size (bytes) | sha256 |
|---|---|---|---|
| `uqmid-2026.12.27-r1.bin` | `uqmid-2026.12.27-r1.apk` | 107954 | `5817447c18c9dc34a45dc71173b79d0e9c1bde271a44ec163b34787f3eced93f` |
| `uqmi-2026.12.27-r1.bin` | `uqmi-2026.12.27-r1.apk` | 9362 | `e1968d7d35214f52976708abeb98b8a298e86a15433a24841905f04d8f9b6d57` |

## Build

- Source commit: `297713187074d292d58391c1f012d9b2137b3500` (branch
  `uqmid-2026.12.27`: `master` at `577aa45884740fc1e062e41c2dc5fa387a765e8f`
  plus the version line in `openwrt/uqmid/Makefile`), no other source file
  changed
- SDK: `immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`
- SDK sha256: `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98`
  (checked, and the same as in the directory's `sha256sums`)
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
| `check-package-size.sh uqmid usr/sbin/uqmid 307200` | passed: 242141 bytes, 238213 loaded |
| `check-install.sh --static` | passed: 16 PASS, 0 failed, 0 missing |
| `uqmid` binary is aarch64 musl | yes: ELF64 AArch64, interpreter `/lib/ld-musl-aarch64.so.1` |
| `uqmid` binary contains `The APN was removed` | yes |
| `lib/netifd/proto/uqmid.sh` identical to `uqmid/uqmid.proto.sh` | yes |
| `lib/netifd/uqmid-watch.sh` identical to `uqmid/uqmid.watch.sh` | yes |

Not checked here: installing on a router, and the full (rootfs) mode of
`check-install.sh`, which needs x86_64 packages.
