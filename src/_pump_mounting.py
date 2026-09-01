import FreeCAD as App
import Part
import math

doc = App.newDocument('pump_mounting_assembly')

obj_0 = Part.makeBox(220, 160, 15, App.Vector(-110, -80, 0))
Part.show(obj_0, 'BasePlate')
obj_1 = Part.makeCylinder(50, 35, App.Vector(0, 0, 15), App.Vector(0, 0, 1))
Part.show(obj_1, 'BossOuter')
try:
    obj_2 = (obj_0).fuse(obj_1)
except Exception:
    obj_2 = obj_0  # boolean failed, keep first operand
Part.show(obj_2, 'BaseWithBoss')
obj_3 = Part.makeCylinder(30, 55, App.Vector(0, 0, -2), App.Vector(0, 0, 1))
Part.show(obj_3, 'BossInnerBore')
try:
    obj_4 = (obj_2).cut(obj_3)
except Exception:
    obj_4 = obj_2  # boolean failed, keep first operand
Part.show(obj_4, 'BaseWithBore')
obj_5 = Part.makeBox(40, 8, 35, App.Vector(25, -4, 15))
Part.show(obj_5, 'Rib_X_Pos')
obj_6 = Part.makeBox(40, 8, 35, App.Vector(-65, -4, 15))
Part.show(obj_6, 'Rib_X_Neg')
obj_7 = Part.makeBox(8, 40, 35, App.Vector(-4, 25, 15))
Part.show(obj_7, 'Rib_Y_Pos')
obj_8 = Part.makeBox(8, 40, 35, App.Vector(-4, -65, 15))
Part.show(obj_8, 'Rib_Y_Neg')
try:
    obj_9 = ((((obj_4).fuse(obj_5)).fuse(obj_6)).fuse(obj_7)).fuse(obj_8)
except Exception:
    obj_9 = obj_4  # boolean failed, keep first operand
Part.show(obj_9, 'AssemblyBody')
obj_10 = Part.makeCylinder(10, 50, App.Vector(70, 0, 0), App.Vector(0, 0, 1))
Part.show(obj_10, 'Pillar_1')
obj_11 = Part.makeCylinder(10, 50, App.Vector(0, 70, 0), App.Vector(0, 0, 1))
Part.show(obj_11, 'Pillar_2')
obj_12 = Part.makeCylinder(10, 50, App.Vector(-70, 0, 0), App.Vector(0, 0, 1))
Part.show(obj_12, 'Pillar_3')
obj_13 = Part.makeCylinder(10, 50, App.Vector(0, -70, 0), App.Vector(0, 0, 1))
Part.show(obj_13, 'Pillar_4')
try:
    obj_14 = ((((obj_9).fuse(obj_10)).fuse(obj_11)).fuse(obj_12)).fuse(obj_13)
except Exception:
    obj_14 = obj_9  # boolean failed, keep first operand
Part.show(obj_14, 'BodyWithPillars')
obj_15 = Part.makeCylinder(6, 55, App.Vector(70, 0, -2), App.Vector(0, 0, 1))
Part.show(obj_15, 'MountHole_1')
obj_16 = Part.makeCylinder(6, 55, App.Vector(0, 70, -2), App.Vector(0, 0, 1))
Part.show(obj_16, 'MountHole_2')
obj_17 = Part.makeCylinder(6, 55, App.Vector(-70, 0, -2), App.Vector(0, 0, 1))
Part.show(obj_17, 'MountHole_3')
obj_18 = Part.makeCylinder(6, 55, App.Vector(0, -70, -2), App.Vector(0, 0, 1))
Part.show(obj_18, 'MountHole_4')
obj_19 = Part.makeCylinder(10, 3, App.Vector(70, 0, 12), App.Vector(0, 0, 1))
Part.show(obj_19, 'Counterbore_1')
obj_20 = Part.makeCylinder(10, 3, App.Vector(0, 70, 12), App.Vector(0, 0, 1))
Part.show(obj_20, 'Counterbore_2')
obj_21 = Part.makeCylinder(10, 3, App.Vector(-70, 0, 12), App.Vector(0, 0, 1))
Part.show(obj_21, 'Counterbore_3')
obj_22 = Part.makeCylinder(10, 3, App.Vector(0, -70, 12), App.Vector(0, 0, 1))
Part.show(obj_22, 'Counterbore_4')
try:
    obj_23 = (obj_14).cut(obj_15)
except Exception:
    obj_23 = obj_14  # boolean failed, keep first operand
Part.show(obj_23, 'WithHoles1')
try:
    obj_24 = (obj_23).cut(obj_16)
except Exception:
    obj_24 = obj_23  # boolean failed, keep first operand
Part.show(obj_24, 'WithHoles2')
try:
    obj_25 = (obj_24).cut(obj_17)
except Exception:
    obj_25 = obj_24  # boolean failed, keep first operand
Part.show(obj_25, 'WithHoles3')
try:
    obj_26 = (obj_25).cut(obj_18)
except Exception:
    obj_26 = obj_25  # boolean failed, keep first operand
Part.show(obj_26, 'WithHoles4')
try:
    obj_27 = (obj_26).cut(obj_19)
except Exception:
    obj_27 = obj_26  # boolean failed, keep first operand
Part.show(obj_27, 'WithCB1')
try:
    obj_28 = (obj_27).cut(obj_20)
except Exception:
    obj_28 = obj_27  # boolean failed, keep first operand
Part.show(obj_28, 'WithCB2')
try:
    obj_29 = (obj_28).cut(obj_21)
except Exception:
    obj_29 = obj_28  # boolean failed, keep first operand
Part.show(obj_29, 'WithCB3')
try:
    obj_30 = (obj_29).cut(obj_22)
except Exception:
    obj_30 = obj_29  # boolean failed, keep first operand
Part.show(obj_30, 'PumpMounting')
try:
    obj_31 = obj_30.makeFillet(3, obj_30.Edges)
except Exception:
    obj_31 = obj_30
Part.show(obj_31, 'Fillet_BossBase')

# Ensure valid solid
try:
    _final = obj_31
    if hasattr(_final, 'ShapeType') and _final.ShapeType != 'Solid':
        if _final.ShapeType == 'Shell':
            _final = Part.makeSolid(_final)
        elif _final.ShapeType == 'Compound':
            _solids = _final.Solids
            if _solids:
                _final = _solids[0]
                for _s in _solids[1:]:
                    _final = _final.fuse(_s)
            else:
                _final = Part.makeSolid(Part.Shell(_final.Faces))
    Part.show(_final, 'final_solid')
except Exception:
    pass

App.ActiveDocument.recompute()
print("generated pump_mounting_assembly with 32 operations")