# Validated `bp_fe` Results

These results were produced with the Open3DBench offline release dated
2026-09-15 and evaluator revision `20260914`. Both runs completed the official
legality check, detailed routing, DRC analysis, parasitic extraction, and STA.

| Variant | Legal | DRC | DRT wirelength (um) | Evaluator runtime (s) | TNS (ns) | WNS (ns) | HBT count | HBT excess |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | yes | 4257 | 1,378,685.12 | 617 | -8,828.74 | -4.00944 | 1149 | 0 |
| `timing1c` | yes | 4075 | 1,377,267.71 | 648 | -8,593.07 | -3.54118 | 1151 | 0 |

Relative to the baseline, `timing1c` changes the measured metrics by:

- DRC: -182 (-4.28%)
- DRT wirelength: -1,417.41 um (-0.103%)
- TNS: +235.67 ns (2.67% smaller negative magnitude)
- WNS: +0.46826 ns (11.68% smaller negative magnitude)
- Evaluator runtime: +31 s (+5.02%)
- HBT count: +2, still below the free limit of 1729

The algorithm splits `net1388` into three die-local subnets:

```text
net1388__MLS__S0__BOT
net1388__MLS__S1__TOP
net1388__MLS__S2__BOT
```

The upper subnet connects two new HBT instances, `LS_HBT_0` and `LS_HBT_1`.
The final HBT count is 1151, so the HBT excess term remains zero.

Only `bp_fe` has been fully developed and evaluated. These numbers do not
claim correctness or improvement on the other public or hidden cases.
