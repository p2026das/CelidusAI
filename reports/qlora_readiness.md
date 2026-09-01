# QLoRA Readiness (Phase M)

Sequence budget, code coverage and class mix for the cleaned expanded_v2 dataset.

| Split | N | instr mean/max (tok) | output mean/max (tok) | combined mean/max (tok) | code%% | A/B/C |
|---|---|---|---|---|---|---|
| train | 527 | 30/54 | 103/1597 | 133/1623 | 17.5% | 91/369/67 |
| validation | 33 | 26/48 | 139/989 | 166/1037 | 69.7% | 23/6/4 |
| test | 28 | 12/35 | 150/670 | 163/674 | 60.7% | 17/3/8 |

## Sequence budget

- Max combined instruction+output across every split: **1623 tokens**
- Sequence length 2048: **fits** (margin 425 tokens)

## Sources (train)

```
{
 "synthetic": 70,
 "user_build": 4,
 "freecad_fcstd": 434,
 "build123d": 19
}
```

## Difficulty (train)

```
{
 "0": 2,
 "1": 26,
 "2": 30,
 "3": 7,
 "4": 72,
 "5": 178,
 "6": 212
}
```
