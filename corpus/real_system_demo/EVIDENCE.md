# Evidence pack

1 runs · contract 1.2.0 · gates: PASS_WITH_WARNINGS=1

Provenance breakdown (claims below apply ONLY to the provenance they were earned on): `real_system_demo`=1

| run | source | provenance | gate | rows | quarantined | control totals | failed checks | input |
|---|---|---|---|---:|---:|---|---|---|
| xero_demo_gl | tb | real_system_demo | PASS_WITH_WARNINGS | 465 | 0 | 1/1 | no_duplicate_entries | `122090ec6d48` |

## How to read this

- `PASS_WITH_WARNINGS` is a real outcome: something was surfaced for a human (sign mix, unmatched total, identity near-duplicate, duplicate import). It is never rounded up to PASS.
- A number is only quotable together with its provenance label. `synthetic` proves the engine's logic against known truth; it does not prove behaviour on a client's books.
- Re-run any row: the input hash pins the exact file; the manifest pins engine, CoA and recipe versions.
