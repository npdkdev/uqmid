# Fake device fixtures

`tests/fakeqmi.py` answers CTL requests itself and answers every other
service request from a fixture file passed with `--fixtures` (or added at
run time with the `respond` control command).

All values in fixtures are made up. Never put a real IMSI, ICCID, IMEI,
MSISDN, cell id or location here.

```json
{
  "versions": [[0, 1, 5], [1, 1, 67]],
  "replies": [
    {
      "service": 2,
      "message": 37,
      "tlvs": [[17, "3335303030303030303030303030303030"]],
      "result": 0,
      "error": 0,
      "match": {"1": "01"},
      "replace": false
    }
  ]
}
```

- `versions`: optional list of `[service, major, minor]` returned by CTL
  "get version info". Defaults to a modern modem.
- `replies`: answers for `service`/`message`. `tlvs` are `[type, hex]`
  pairs added after the result TLV. `result`/`error` fill the result TLV
  (QMI error numbers as in `common/qmi-errors.h`). `match` restricts the
  entry to requests carrying these TLV values. Several entries for the same
  message are used in order; the last one stays.

A request with no matching entry gets `QMI_ERR_NOT_SUPPORTED`.

A service module in `tests/fake/<service>.py` is asked before the fixtures
and answers what needs state kept between requests (e.g. the WDA data
format, `tests/fake/wda.py`). Golden test fixtures, one file per service,
are in `golden/`.

Control socket commands (one JSON object per line, reply is one line):
`log`, `clear_log`, `mute`, `drop`, `delay`, `respond`, `indicate`,
`vanish`, `appear`, `cids`, `fake` (to a service module), `quit`. See the
top of `fakeqmi.py`.
