# Expanded Dataset Leakage Audit (Phase B/K)

Audit of the frozen `data/expanded/` splits used to build `data/expanded_v2/`. Every one of the 8 duplicate categories is checked intra-split and cross-split.

## Split sizes

- train: 599 records
- validation: 49 records
- test: 29 records

## Duplicate pairs per category

| Check | intra-train | intra-val | intra-test |
|---|---|---|---|
| exact_duplicate | 0 | 0 | 0 |
| duplicate_instruction | 0 | 0 | 0 |
| duplicate_parameters | 0 | 0 | 0 |
| duplicate_geometry | 0 | 0 | 0 |
| identical_op_sequence | 0 | 0 | 0 |
| identical_op_signature | 0 | 0 | 0 |
| part_name_collision | 0 | 0 | 0 |

| Check (cross) | train×val | train×test | val×test |
|---|---|---|---|
| instruction | 0 | 2 | 0 |
| parameters | 111 | 0 | 0 |
| geometry | 0 | 0 | 0 |
| op_sequence | 1 | 0 | 0 |
| op_signature | 159 | 78 | 23 |
| part_name | 0 | 0 | 0 |

## Confirmed leak

- Test `user_build_368` "Create a round table" is instruction-identical to train `user_build_7` / `user_build_29`. All three are removed from expanded_v2.

## Flagged parts

```
1x10-female-pin-header
2020_corner_bracket
2020x50_V_slot_profile
45x45 mm 
8cm floor drain
AerosolBox
Batman shelf
Caisson
Component_IR
ComputerDesk (100 x 50 x 75 cm WDH)
Concrete block
Corner_bracket
DIN127_CLASS_B_M10GrowerWasher
DN15_Stamped_Flange
Dir_C
Dir_D
Dishwasher_600mm
FCBL_table_parametric
Flapper TOP
FootPAD
Frax3D ventilador
Futaba3003-4-arms-horn
Futaba3003-big-rounded-horn
Generic siphon
Hirth-joint-generator
ISO4762_Hex_Socket_Head_Cap_Screw_M3x10
IkeaLikeChair
Insert_GND
LM10uu
LinearSlide-MGN15x-Block
Mannequin_mp-dummy-1850mm-sitting-000
Mannequin_mp-dummy-VariableHeight-standing-001
Motor-CC-3.3V-WlToy911
Mount nema23
NEMA-17_Stepper_Motor_40mm
PLA
PPA150
Perfil_R_5851
Plate Wheel simplex 5x2,5
PressureBag OpenLung
Profile-30x30-B-Type_Slot8
Profile-40x40L-I-Type_Slot8
Respirador ResistenciaTeam
Rib AA
Rib presion
SG90-1-arm-horn
SG90-2-arms-horn
SG90-4-arms-horn
SM-S4303R-4-arm-horn
SM-S4303R-big-rounded-horn
SM-S4303R-small-rounded-horn
SelfieCAT
Shopping Handle x2 x3
Slab adjustable scaffolder
Sprocket ISO606 simplex 5x2,5 z08
Surgical mask strap
Tapa
Trapezoidal_nut
Trapezoidal_nut_cross-section
WaveShareSD
Winch-Model1-Motor-Cable-Coil
arrow rest
battery-AA
battery-AAA
battery_lipo_3_7v_240mah
cabin_back
cabin_bumper
cabin_flashlight
cabin_roof
door-hinge-pin
door-wall
drawing-pin
fan-40x40mm
heat-sink-19x19x5mm
jumper-cap-2.54mm
makerbeam_cornercube
pcb-terminal-block-female-1x4
plate-thick_bottom
pocket text 30cm 2 sided Bow T Square
quad_robot_body_bottom
res-1_4w-1K
rivet-1
rotatory-enconder
servo-rounded-horn
user_build_29
user_build_368
user_build_7
washbasin 48x43cm
wooden folding chair
```

## Result

| Split | Before | Dropped | After |
|---|---|---|---|
| train | 599 | 72 | 527 |
| validation | 49 | 16 | 33 |
| test | 29 | 1 | 28 |
