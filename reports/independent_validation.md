# Independent FreeCAD Validation (100 examples)
Executed every generated script in real headless FreeCAD 1.1.1. PASS = script runs, shape valid, volume within 1%%, bbox within 0.5 mm.
## Summary
| Result | Count |
|---|---|
| PASS | 100 |
| FAIL | 0 |
| ERROR | 0 |

## Per-example

| Split | Part | Exec | Valid | Vol%%err | BBox | Result | Detail |
|---|---|---|---|---|---|---|---|
| train | mounting_plate_000 | OK | OK | 0.0 | OK | PASS | vol=27069.93 bbox=78.00x33.00x11.00 solids=1 |
| train | mounting_plate_001 | OK | OK | 0.0 | OK | PASS | vol=71529.20 bbox=85.00x43.00x20.00 solids=1 |
| train | mounting_plate_002 | OK | OK | 0.0 | OK | PASS | vol=15965.20 bbox=158.00x34.00x3.00 solids=1 |
| train | mounting_plate_003 | OK | OK | 0.0 | OK | PASS | vol=26968.09 bbox=109.00x94.00x3.00 solids=5 |
| train | mounting_plate_004 | OK | OK | 0.0 | OK | PASS | vol=147790.80 bbox=189.00x83.00x10.00 solids=1 |
| train | mounting_plate_005 | OK | OK | 0.0 | OK | PASS | vol=27431.50 bbox=121.00x30.00x8.00 solids=1 |
| train | mounting_plate_006 | OK | OK | 0.0 | OK | PASS | vol=60553.72 bbox=137.00x65.00x7.00 solids=1 |
| train | flange_000 | OK | OK | 0.0 | OK | PASS | vol=78476.98 bbox=112.00x112.00x8.00 solids=1 |
| train | flange_001 | OK | OK | 0.0 | OK | PASS | vol=232523.41 bbox=126.00x126.00x19.00 solids=1 |
| train | flange_002 | OK | OK | 0.0 | OK | PASS | vol=437648.99 bbox=172.00x172.00x19.00 solids=1 |
| train | flange_003 | OK | OK | 0.0 | OK | PASS | vol=128334.06 bbox=92.00x92.00x20.00 solids=1 |
| train | flange_004 | OK | OK | 0.0 | OK | PASS | vol=45592.36 bbox=66.00x66.00x15.00 solids=1 |
| train | flange_005 | OK | OK | 0.0 | OK | PASS | vol=580726.54 bbox=198.00x198.00x19.00 solids=1 |
| train | flange_006 | OK | OK | 0.0 | OK | PASS | vol=145669.37 bbox=102.00x102.00x18.00 solids=1 |
| train | shaft_000 | OK | OK | 0.0 | OK | PASS | vol=92381.67 bbox=26.00x26.00x174.00 solids=1 |
| train | shaft_001 | OK | OK | 0.0 | OK | PASS | vol=65778.67 bbox=38.00x38.00x58.00 solids=1 |
| train | shaft_002 | OK | OK | 0.0 | OK | PASS | vol=22280.18 bbox=12.00x12.00x197.00 solids=1 |
| train | shaft_003 | OK | OK | 0.0 | OK | PASS | vol=5598.32 bbox=6.00x6.00x198.00 solids=1 |
| train | shaft_004 | OK | OK | 0.0 | OK | PASS | vol=45553.09 bbox=20.00x20.00x145.00 solids=1 |
| train | shaft_005 | OK | OK | 0.0 | OK | PASS | vol=215481.84 bbox=38.00x38.00x190.00 solids=1 |
| train | shaft_006 | OK | OK | 0.0 | OK | PASS | vol=100936.23 bbox=38.00x38.00x89.00 solids=1 |
| train | pipe_000 | OK | OK | 0.0 | OK | PASS | vol=572489.29 bbox=80.00x80.00x139.00 solids=1 |
| train | pipe_001 | OK | OK | 0.0 | OK | PASS | vol=230153.08 bbox=64.00x64.00x148.00 solids=1 |
| train | pipe_002 | OK | OK | 0.0 | OK | PASS | vol=332082.05 bbox=90.00x90.00x145.00 solids=1 |
| train | pipe_003 | OK | OK | 0.0 | OK | PASS | vol=257384.40 bbox=90.00x90.00x77.00 solids=1 |
| train | pipe_004 | OK | OK | 0.0 | OK | PASS | vol=700524.90 bbox=94.00x94.00x163.00 solids=1 |
| train | pipe_005 | OK | OK | 0.0 | OK | PASS | vol=1396978.29 bbox=100.00x100.00x193.00 solids=1 |
| train | pipe_006 | OK | OK | 0.0 | OK | PASS | vol=116150.96 bbox=92.00x92.00x36.00 solids=1 |
| train | hollow_box_000 | OK | OK | 0.0 | OK | PASS | vol=407520.00 bbox=112.00x45.00x84.00 solids=1 |
| train | hollow_box_001 | OK | OK | 0.0 | OK | PASS | vol=61132.00 bbox=131.00x63.00x41.00 solids=1 |
| train | hollow_box_002 | OK | OK | 0.0 | OK | PASS | vol=672924.00 bbox=112.00x129.00x73.00 solids=1 |
| train | hollow_box_003 | OK | OK | 0.0 | OK | PASS | vol=816192.00 bbox=74.00x130.00x85.00 solids=1 |
| train | hollow_box_004 | OK | OK | 0.0 | OK | PASS | vol=207120.00 bbox=72.00x55.00x54.00 solids=1 |
| train | hollow_box_005 | OK | OK | 0.0 | OK | PASS | vol=59820.00 bbox=65.00x42.00x23.00 solids=1 |
| train | hollow_box_006 | OK | OK | 0.0 | OK | PASS | vol=1551060.00 bbox=135.00x118.00x98.00 solids=1 |
| train | dumbbell_000 | OK | OK | 0.0 | OK | PASS | vol=59087.95 bbox=163.00x28.00x28.00 solids=1 |
| train | dumbbell_001 | OK | OK | 0.0 | OK | PASS | vol=23528.83 bbox=76.00x24.00x24.00 solids=1 |
| train | dumbbell_002 | OK | OK | 0.0 | OK | PASS | vol=11306.90 bbox=89.00x16.00x16.00 solids=1 |
| train | dumbbell_003 | OK | OK | 0.0 | OK | PASS | vol=28726.33 bbox=169.00x28.00x28.00 solids=1 |
| train | dumbbell_004 | OK | OK | 0.0 | OK | PASS | vol=44344.87 bbox=161.00x30.00x30.00 solids=1 |
| train | dumbbell_005 | OK | OK | 0.0 | OK | PASS | vol=24686.64 bbox=130.00x26.00x26.00 solids=1 |
| train | dumbbell_006 | OK | OK | 0.0 | OK | PASS | vol=41223.98 bbox=162.00x18.00x18.00 solids=1 |
| train | table_000 | OK | OK | 0.0 | OK | PASS | vol=368631.34 bbox=189.00x103.00x89.00 solids=1 |
| train | table_001 | OK | OK | 0.0 | OK | PASS | vol=1430948.67 bbox=334.00x300.00x154.00 solids=1 |
| train | table_002 | OK | OK | 0.0 | OK | PASS | vol=374469.01 bbox=160.00x221.00x135.00 solids=1 |
| train | table_003 | OK | OK | 0.0 | OK | PASS | vol=765907.78 bbox=284.00x215.00x86.00 solids=1 |
| train | table_004 | OK | OK | 0.0 | OK | PASS | vol=366724.06 bbox=170.00x136.00x157.00 solids=1 |
| train | table_005 | OK | OK | 0.0 | OK | PASS | vol=274840.93 bbox=175.00x107.00x113.00 solids=1 |
| train | table_006 | OK | OK | 0.0 | OK | PASS | vol=703245.12 bbox=205.00x400.00x92.00 solids=1 |
| train | bracket_000 | OK | OK | 0.0 | OK | PASS | vol=41014.34 bbox=129.00x22.00x68.00 solids=1 |
| train | bracket_001 | OK | OK | 0.0 | OK | PASS | vol=67697.52 bbox=73.00x40.00x82.00 solids=1 |
| train | bracket_002 | OK | OK | 0.0 | OK | PASS | vol=28455.53 bbox=56.00x29.00x63.00 solids=1 |
| train | bracket_003 | OK | OK | 0.0 | OK | PASS | vol=104397.53 bbox=74.00x57.00x139.00 solids=1 |
| train | bracket_004 | OK | OK | 0.0 | OK | PASS | vol=51712.04 bbox=83.00x50.00x72.00 solids=1 |
| train | bracket_005 | OK | OK | 0.0 | OK | PASS | vol=51909.53 bbox=141.00x21.00x144.00 solids=1 |
| train | bracket_006 | OK | OK | 0.0 | OK | PASS | vol=30722.60 bbox=89.00x29.00x94.00 solids=1 |
| train | cone_000 | OK | OK | 0.0 | OK | PASS | vol=35774.36 bbox=40.00x40.00x58.00 solids=1 |
| train | cone_001 | OK | OK | 0.0 | OK | PASS | vol=71309.96 bbox=48.00x48.00x56.00 solids=1 |
| train | cone_002 | OK | OK | 0.0 | OK | PASS | vol=25019.64 bbox=38.00x38.00x44.00 solids=1 |
| train | cone_003 | OK | OK | 0.0 | OK | PASS | vol=53566.25 bbox=80.00x80.00x23.00 solids=1 |
| train | cone_004 | OK | OK | 0.0 | OK | PASS | vol=26741.24 bbox=32.00x32.00x57.00 solids=1 |
| train | cone_005 | OK | OK | 0.0 | OK | PASS | vol=34660.14 bbox=48.00x48.00x26.00 solids=1 |
| train | cone_006 | OK | OK | 0.0 | OK | PASS | vol=156268.05 bbox=70.00x70.00x47.00 solids=1 |
| train | washer_000 | OK | OK | 0.0 | OK | PASS | vol=3455.75 bbox=36.00x36.00x4.00 solids=1 |
| train | washer_001 | OK | OK | 0.0 | OK | PASS | vol=12468.98 bbox=48.00x48.00x7.00 solids=1 |
| train | washer_002 | OK | OK | 0.0 | OK | PASS | vol=15679.69 bbox=54.00x54.00x7.00 solids=1 |
| train | washer_003 | OK | OK | 0.0 | OK | PASS | vol=3421.19 bbox=44.00x44.00x3.00 solids=1 |
| train | washer_004 | OK | OK | 0.0 | OK | PASS | vol=25509.73 bbox=64.00x64.00x8.00 solids=1 |
| train | washer_005 | OK | OK | 0.0 | OK | PASS | vol=4523.89 bbox=34.00x34.00x6.00 solids=1 |
| train | washer_006 | OK | OK | 0.0 | OK | PASS | vol=1281.77 bbox=40.00x40.00x2.00 solids=1 |
| validation | mounting_plate_007 | OK | OK | 0.0 | OK | PASS | vol=45043.54 bbox=76.00x41.00x15.00 solids=1 |
| validation | mounting_plate_008 | OK | OK | 0.0 | OK | PASS | vol=161873.08 bbox=138.00x107.00x11.00 solids=1 |
| validation | flange_007 | OK | OK | 0.0 | OK | PASS | vol=210763.17 bbox=130.00x130.00x16.00 solids=1 |
| validation | flange_008 | OK | OK | 0.0 | OK | PASS | vol=246473.65 bbox=136.00x136.00x17.00 solids=1 |
| validation | shaft_007 | OK | OK | 0.0 | OK | PASS | vol=137158.79 bbox=42.00x42.00x99.00 solids=1 |
| validation | shaft_008 | OK | OK | 0.0 | OK | PASS | vol=2748.89 bbox=10.00x10.00x35.00 solids=1 |
| validation | pipe_007 | OK | OK | 0.0 | OK | PASS | vol=37275.00 bbox=26.00x26.00x113.00 solids=1 |
| validation | pipe_008 | OK | OK | 0.0 | OK | PASS | vol=76001.41 bbox=36.00x36.00x108.00 solids=1 |
| validation | hollow_box_007 | OK | OK | 0.0 | OK | PASS | vol=266800.00 bbox=76.00x110.00x50.00 solids=1 |
| validation | hollow_box_008 | OK | OK | 0.0 | OK | PASS | vol=283222.00 bbox=65.00x69.00x65.00 solids=1 |
| validation | dumbbell_007 | OK | OK | 0.0 | OK | PASS | vol=25314.95 bbox=138.00x26.00x26.00 solids=1 |
| validation | dumbbell_008 | OK | OK | 0.0 | OK | PASS | vol=53612.51 bbox=112.00x36.00x36.00 solids=1 |
| validation | table_007 | OK | OK | 0.0 | OK | PASS | vol=101624.69 bbox=122.00x131.00x113.00 solids=1 |
| validation | table_008 | OK | OK | 0.0 | OK | PASS | vol=1001978.05 bbox=214.00x304.00x145.00 solids=1 |
| validation | bracket_007 | OK | OK | 0.0 | OK | PASS | vol=46454.64 bbox=63.00x22.00x113.00 solids=1 |
| validation | bracket_008 | OK | OK | 0.0 | OK | PASS | vol=128255.74 bbox=57.00x59.00x104.00 solids=1 |
| validation | cone_007 | OK | OK | 0.0 | OK | PASS | vol=87088.09 bbox=60.00x60.00x57.00 solids=1 |
| validation | cone_008 | OK | OK | 0.0 | OK | PASS | vol=18975.22 bbox=76.00x76.00x10.00 solids=1 |
| validation | washer_007 | OK | OK | 0.0 | OK | PASS | vol=4162.61 bbox=58.00x58.00x5.00 solids=1 |
| validation | washer_008 | OK | OK | 0.0 | OK | PASS | vol=11309.73 bbox=68.00x68.00x4.00 solids=1 |
| test | mounting_plate_009 | OK | OK | 0.0 | OK | PASS | vol=93954.85 bbox=167.00x98.00x6.00 solids=1 |
| test | flange_009 | OK | OK | 0.0 | OK | PASS | vol=321196.43 bbox=144.00x144.00x20.00 solids=1 |
| test | shaft_009 | OK | OK | 0.0 | OK | PASS | vol=54739.11 bbox=24.00x24.00x121.00 solids=1 |
| test | pipe_009 | OK | OK | 0.0 | OK | PASS | vol=310197.72 bbox=80.00x80.00x69.00 solids=1 |
| test | hollow_box_009 | OK | OK | 0.0 | OK | PASS | vol=524118.00 bbox=131.00x73.00x60.00 solids=1 |
| test | dumbbell_009 | OK | OK | 0.0 | OK | PASS | vol=83115.25 bbox=126.00x40.00x40.00 solids=1 |
| test | table_009 | OK | OK | 0.0 | OK | PASS | vol=1043086.75 bbox=169.00x385.00x122.00 solids=1 |
| test | bracket_009 | OK | OK | 0.0 | OK | PASS | vol=41631.53 bbox=65.00x26.00x123.00 solids=1 |
| test | cone_009 | OK | OK | 0.0 | OK | PASS | vol=6232.92 bbox=20.00x20.00x48.00 solids=1 |
| test | washer_009 | OK | OK | 0.0 | OK | PASS | vol=753.98 bbox=34.00x34.00x2.00 solids=1 |
