# Phase 2 in parallel: one branch per QMI service

Phase 2 makes every uqmi command available over ubus with the same JSON as
`uqmi -s`. The shared part is on the branch `phase2-base`; the services are
finished on their own branches, so several people (or sessions) can work at
the same time without touching the same lines:

| branch | service | owner |
|---|---|---|
| `phase2-base` | engine, harness, `ctl`, `wda` (the worked example) | main thread, also merges |
| `phase2-dms` | `dms` | |
| `phase2-nas` | `nas` | |
| `phase2-uim` | `uim` | |
| `phase2-wds` | `wds` | |
| `phase2-wms` | `wms` | |

Each service branch starts from `phase2-base` and is merged back into it by
the main thread. Push only to the fork (`npdkdev/uqmid`).

## What is already there

The engine (`uqmid/cmd.c`, `uqmid/cmd_table.c`) already exports every
uqmi command as a method `<service>_<command>` of `uqmid.modem.<name>`,
plus the `uqmi` method for whole command lines. It runs uqmi's own
handlers from `uqmi/commands-*.c`, so most commands already work. The work
on a service branch is to prove that, command by command, with golden
tests, and to fix what differs.

Read first: `docs/ubus-api.md` ("Conventions", "Per-command methods",
`uqmi`, "Service notes") and `tests/golden.py`.

## Rules for a service branch

1. Touch only:
   - `tests/test_golden_<svc>.py` (new),
   - `tests/fixtures/golden/<svc>.json` (new),
   - `tests/fake/<svc>.py` (new, only if the fake device needs state),
   - `uqmi/commands-<svc>.c` and `uqmi/commands-<svc>.h`,
   - the subsection "Service `<svc>`" under "Service notes" in
     `docs/ubus-api.md`,
   - `docs/hardware-test.md`: only lines under a heading
     "Phase 2: `<svc>`" that you add at the end.
2. Anything else (engine, harness, `fakeqmi.py`, `default-modem.json`,
   conventions in `docs/ubus-api.md`) is a change to the base: ask the main
   thread to put it on `phase2-base`, then merge `phase2-base` into your
   branch. Do not change it on your branch.
3. `docs/ubus-api.md` first, then code, in the same commit or before.
4. The JSON of a command must be what upstream uqmi prints. A difference is
   allowed only for a documented refusal or for a bug in uqmi that makes
   its output undefined (uninitialized memory, a crash); write such a fix
   in your service subsection, keep uqmi's error text, and test it without
   a golden compare.
5. A static that a handler writes (option values, request structs) must be
   tagged `UQMI_CMD_STATE` (`uqmi/commands.h`). `tests/test_cmd_state.py`
   fails otherwise. Constant tables stay `const`.
6. A command that changes the state of the QMI client it is sent on (IP
   family, mux binding, a client reset, indication registration) must run
   on a client of its own, as in uqmi. The list is `own_client` in
   `uqmid/cmd_table.c` (`wds_set_ip_family`, `wds_bind_mux`, `wds_reset`,
   `dms_reset`, `uim_open_logical_channel`); ask the main thread to add
   to it on `phase2-base`.
   A request or an answer that does not fit uqmi's message buffers fails
   in the engine for every service (`"Invalid argument"`, `"Answer too
   large"`) instead of aborting; arguments are capped at 4096 bytes. A
   field with a smaller limit, such as a string with a one byte length,
   is checked in the service's handler.
7. Fixtures use made-up values only: no real IMSI, ICCID, IMEI, MSISDN,
   cell id or location.
8. Commits: `uqmid: <area>: <change>` (or `tests: ...`, `docs: ...`),
   small, each with `Signed-off-by`. Never rewrite `phase2-base` or
   upstream history.
9. There is no modem here: say "tested against the fake device", never
   that something works on hardware, and add hardware cases for the owner.

## Build and test

```
scripts/build-deps.sh                 # once: libubox, ubus, talloc
cmake -S . -B build -DBUILD_UQMID=ON -DCMAKE_PREFIX_PATH=$PWD/.deps/install
cmake --build build
tests/build-reference.sh              # once: upstream uqmi, the reference
cd tests && UQMID_REQUIRE_ALL=1 python3 -m unittest discover
```

One service only: `cd tests && python3 -m unittest test_golden_dms`.
The whole suite must pass before a branch is handed back for merging.

## Adding the golden tests of one command

Find the command in `scripts/uqmi-commands.py --markdown` (or the table in
`docs/ubus-api.md`): uqmi option, method name, value, parameter options.

1. Fixture: if the default answers in `tests/fixtures/default-modem.json`
   don't cover the request, add the reply to
   `tests/fixtures/golden/<svc>.json` (format in
   `tests/fixtures/README.md`). Several replies for one message are used in
   order; `"match"` picks a reply by request TLVs.
2. Test: in `tests/test_golden_<svc>.py`:

   ```python
   from golden import GoldenTestCase

   class Dms(GoldenTestCase):
       fixtures = ["dms.json"]

       def test_get_imei(self):
           self.golden("--get-imei")              # the uqmi method
           self.golden_method("dms_get_imei")     # the per-command method

       def test_change_pin1(self):
           self.golden_method("dms_change_pin1", {"pin": "1111", "new_pin": "2222"})
   ```

   `golden(*args)` runs `uqmi -s <args>` on the reference device and the
   `uqmi` method on uqmid, and compares output, ok/exit code, stderr and
   the QMI requests sent. `golden_method(method, params)` builds the uqmi
   command line from the method and its arguments and compares the reply
   (`{"value": ...}`, `{name: value}` or the object) or `{"error": text}`.
   Both return the uqmid reply for extra checks.
3. Cover, per command: the normal answer, an error answer from the modem
   (a fixture with `"result": 1, "error": <QMI error>`), every parameter
   option, and invalid values that uqmi checks itself.
4. A command the fake device can't answer from a reply list (state kept
   between requests): write `tests/fake/<svc>.py`. It defines `SERVICE`,
   `init(dev)`, `handle(dev, client, message, req, ok, fail)` and
   optionally `control(dev, req)`, reached with
   `dev.cmd(cmd="fake", service=<n>, ...)`. See `tests/fake/wda.py`.

## Adding a method that uqmi does not have

Not in phase 2. Methods beyond uqmi are phase 4 (docs/ubus-api.md,
"Methods beyond uqmi").

## Handing a branch back

Push the branch to the fork, then tell the main thread: the branch, the
last commit, the test result (`Ran N tests ... OK`), which commands are
covered, what differed from uqmi and how it was resolved, and the hardware
cases added. The main thread merges `phase2-base` into the branch if
needed, runs the whole suite and merges.
