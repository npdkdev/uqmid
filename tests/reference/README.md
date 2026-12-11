# Upstream uqmi, reference for golden tests

`uqmi-7914da4/` is upstream uqmi as of commit 7914da4
("uqmi: extend wda-get-data-format"), unchanged, limited to what the `uqmi`
binary needs. It is built only inside the test tree by
`tests/build-reference.sh` and is never installed or packaged.

Golden tests run this binary and the new `uqmi` client against the same fake
device and require identical output. Do not edit these files; refresh them
with `tests/reference/update.sh` if the reference commit ever changes.
