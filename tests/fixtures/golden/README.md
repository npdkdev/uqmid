# Golden test fixtures

One file per service, `<service>.json`, in the format of
`tests/fixtures/README.md`. A golden test loads `default-modem.json`
first and then the files named in its `fixtures` list, on both fake
devices (the reference and the one uqmid uses).

Entries here add to or replace (`"replace": true`) the default answers.
All values are made up: never put a real IMSI, ICCID, IMEI, MSISDN, cell
id or location here.

Behaviour that a reply list can't express (state kept between requests)
goes in a service module, `tests/fake/<service>.py`, instead.
