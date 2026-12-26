# uqmid 2026.12.28-r1 for ImmortalWrt 25.12.2 (aarch64_generic)

The two `.bin` files are the `.apk` packages as built, copied unchanged.
Rename them to `.apk` before use.

| File | Package | Size (bytes) | sha256 |
|---|---|---|---|
| `uqmid-2026.12.28-r1.bin` | `uqmid-2026.12.28-r1.apk` | 108232 | `7064b1cbe81a359eb7c1b99770c9f3e44a708f368612f8dd67f135b599b5321a` |
| `uqmi-2026.12.28-r1.bin` | `uqmi-2026.12.28-r1.apk` | 9362 | `e456a3644a4bff855f4feac2acea26d05b54580d266e3fea091ced2dbbf0d692` |

## Changes since 2026.12.27

- **One QMI frame per write to the device** (PR 20, `2b6b124`). cdc-wdm
  takes one `write()` as one command. With three requests in the same tick
  the second and third went out in one `write()`, and the modem answered
  neither: both ended as "Request timed out" after 5 s, on every session
  start (DW5821E, 2026-12-26). Frames now wait in a queue of the device, so
  a `write()` never carries more than one. Test: `tests/test_wdm.py` with
  `tests/wdmshim.c`.
- `scripts/test-builder.sh` (PR 20, `528d4a3`): runs the test suite on a
  Linux machine over ssh. A development script; it is not in the packages.

Nothing else changed in the sources. The files in the `uqmi` package are
the same as in 2026.12.27, byte for byte; in the `uqmid` package only
`/usr/sbin/uqmid` differs (see Checks).

## Build

- Source commit: `fc27890ddc3f394becde5f1f5909ad9227114683` (branch
  `uqmid-2026.12.28`: `master` at `70be6d904c02ad27537588b3d9863bbe65c76029`
  plus the version line in `openwrt/uqmid/Makefile`), no other source file
  changed
- SDK: `immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`
- SDK sha256: `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98`
  (checked, and the same as in the directory's `sha256sums`)
- Command: `scripts/build-sdk.sh <sdk dir>`, as a normal user, on x86_64
  (Ubuntu 24.04); exit code 0, no compiler warning in uqmid
- Feeds, as pinned by the SDK: base `4fc16f2985a358bd43bb522e43f05395fcbd6ed5`,
  packages `84bd86384928955b568988ca0e09e2c78c75173d`

Two things differed from a plain run on this machine, neither in the
sources or in `scripts/build-sdk.sh`:

- The `tar` of this machine does not unpack links that point outside the
  archive: the 20 links to host tools in `staging_dir/host/bin` (`awk`,
  `gcc`, `git`, `python3`, `xxd`, ...) came out as text files. They were
  deleted before the build, and the SDK's own prerequisite check made them
  again as links to this machine's tools, as it does on any host.
- The network of this machine refuses some download hosts
  (`mirror.immortalwrt.org`, `mirror2.immortalwrt.org`, `www.samba.org` and
  others). The SDK took each source from the next address in its list and
  checked it against the hash in the package's Makefile. The log has two
  make errors, both marked "(ignored)" by make and neither in uqmid (the
  clean step of host Python, and the packaging step of the kernel modules).

## Runtime dependencies as built

Read from the packages with `apk adbdump`; both have arch `aarch64_generic`.
The same as 2026.12.27.

- uqmid: kmod-usb-net, kmod-usb-net-qmi-wwan, libblobmsg-json20260213, libc,
  libjson-c5, libtalloc, libubox20260213, libubus20251202, wwan
- uqmi: kmod-usb-net, kmod-usb-net-qmi-wwan, libblobmsg-json20260213, libc,
  libjson-c5, libubox20260213, libubus20251202, uqmid, wwan

## Checks

| Check | Result |
|---|---|
| `check-package-size.sh uqmid usr/sbin/uqmid 307200` | passed: 242141 bytes, 238789 loaded |
| `check-package-size.sh uqmi sbin/uqmi 40960` | passed: 28635 bytes, 24915 loaded |
| `check-install.sh --static` | passed: 16 PASS, 0 failed, 0 missing |
| `uqmid` binary is aarch64 musl | yes: ELF64 AArch64, interpreter `/lib/ld-musl-aarch64.so.1` |
| `uqmid` binary contains `The APN was removed` | yes |
| `lib/netifd/proto/uqmid.sh` identical to `uqmid/uqmid.proto.sh` | yes |
| `lib/netifd/uqmid-watch.sh` identical to `uqmid/uqmid.watch.sh` | yes |
| files compared with the 2026.12.27 packages | uqmi: all identical; uqmid: only `/usr/sbin/uqmid` differs |

The fix of PR 20 adds no text to the binary, so no string shows it. What
the package shows: `/usr/sbin/uqmid` loads 576 bytes more than in
2026.12.27 (238213); the file size is the same (242141) because of the
64 KB segment alignment.

## Tests

The whole suite on the build machine (x86_64, Ubuntu 24.04, gcc 13.3.0,
Python 3.13.18), native build of the source commit with the reference uqmi
built, as in `docs/status.md`:

```
cd tests && UQMID_REQUIRE_ALL=1 python3 -m unittest discover
```

| | |
|---|---|
| Result | 837 run, 837 passed, 0 failed, 0 errors, 0 skipped (959 s) |
| `test_wdm` (the test of PR 20) | passed |
| `test_client.Client.test_stripped_size` | passed: 35024 bytes (budget 40960) |
| stripped uqmid, native | 265480 bytes (budget 307200) |
| uqmid anonymous memory, idle | 240 KB without libc (280 KB total), budget 300 KB |
| uqmid anonymous memory, live | 244 KB without libc, also with `signal` and `sms_new` subscribed |

`test_stripped_size` failed on an aarch64 machine only because of the
64 KB segment alignment there; on x86_64 it passes.

Not checked here: installing on a router, the fix on a real modem (the
tests use the fake device and the `write()` shim), and the full (rootfs)
mode of `check-install.sh`, which needs x86_64 packages.
