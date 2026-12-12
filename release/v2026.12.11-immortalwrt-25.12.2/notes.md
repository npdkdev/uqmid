uqmid and uqmi packages for **ImmortalWrt 25.12.2** (`r38135-0c4cd0f9920a`), target `rockchip/armv8`, package arch `aarch64_generic`, package manager **apk**.

**The packages are not signed** with the ImmortalWrt release key: install them with `apk add --allow-untrusted`.

## Build

- Source: commit [`7a15239811776c07dec45e977322e22f13db6b7b`](https://github.com/npdkdev/uqmid/commit/7a15239811776c07dec45e977322e22f13db6b7b) (`master`)
- SDK: `immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`
  sha256 `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98` (matches the `sha256sums` in `downloads.immortalwrt.org/releases/25.12.2/targets/rockchip/armv8/`)
- Built with `scripts/build-sdk.sh`, on the SDK's own `base` and `packages` feeds (immortalwrt/immortalwrt `4fc16f29`, immortalwrt/packages `84bd8638`)

| file | sha256 |
|---|---|
| `uqmid-2026.12.11-r1.apk` | `df016ed089cfd465c2ea9588dfd795fa81a930544643db0955d72ac28a29ae7d` |
| `uqmi-2026.12.11-r1.apk` | `163785acabb8cc3f75765611c8a7f5a168406e46d0a7c20d14a9dfe21d5e360a` |

Dependencies:
- `uqmid`: `kmod-usb-net kmod-usb-net-qmi-wwan libblobmsg-json20260213 libc libjson-c5 libtalloc libubox20260213 libubus20251202 wwan`
- `uqmi`: the same without `libtalloc`, plus `uqmid`

All of them are in the ImmortalWrt 25.12.2 feeds for `aarch64_generic` and `rockchip/armv8`. `libtalloc` (2.4.2-r1) is not yet on the router, so `apk add` fetches it after `apk update`.

## Checks

`scripts/check-package-size.sh`:

| file | size | loaded | budget | result |
|---|---|---|---|---|
| `/usr/sbin/uqmid` | 233949 bytes | 230061 | 307200 | pass |
| `/sbin/uqmi` | 28635 bytes | 24787 | 40960 | pass |

`scripts/check-install.sh --static`: 9 pass, 0 fail. Both packages have the right files, `uqmi` depends on `uqmid`, `/sbin/uqmi` is the ubus client, and the init script starts `/usr/sbin/uqmid`.

The full install check (migrate, back, fresh in a chroot) was **not run**:
- ImmortalWrt publishes no rootfs tarball for `rockchip/armv8` (its `sha256sums` lists only images, the imagebuilder, the SDK and the toolchain);
- the check runs apk in a chroot, so it needs packages built for the host (x86_64).

Instead, the feed indexes of 25.12.2 (`base`, `packages`, target packages and kmods) were checked: every dependency is there, and the feed's `uqmi` is `2025.07.30~7914da43-r2`, lower than `2026.12.11-r1`.

Not tested on the router or with a modem yet; see `docs/hardware-test.md`.

## Install (from `docs/migration.md`)

Copy both `.apk` files to `/tmp` on the router, then:

```
apk update
apk add --allow-untrusted /tmp/uqmid-*.apk /tmp/uqmi-*.apk
```

`apk update` first, because the dependencies come from the release's feeds. uqmid starts when it is installed. Bring the modem's interface up again so that netifd runs the new handler:

```
ifup wwan
```

(`wwan` being the interface's name in `/etc/config/network`.)

Installing from a file ties `uqmi` to that file in `/etc/apk/world` (`uqmi><Q1...`), so `apk upgrade` keeps it. Keep that entry as it is.

## Rollback to upstream uqmi

```
apk update
apk add 'uqmi<2026'
apk del uqmid
```

`uqmi<2026` takes the highest uqmi older than this source, which is upstream's. It stays in `/etc/apk/world` as a limit on uqmi; `apk add uqmi` lifts it.

Then `ifup wwan` again. Interfaces that were changed to `option proto 'uqmid'` must be set back to `option proto 'qmi'`; the option names are the same.

Check the files with `sha256sum -c SHA256SUMS`.
