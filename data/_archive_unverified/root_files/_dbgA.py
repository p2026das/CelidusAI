import FreeCAD as App, Part
App.newDocument()
# loft_000: circles r17 and r29, 47 apart
c1=Part.makeCircle(17, App.Vector(0,0,0), App.Vector(0,0,1))
c2=Part.makeCircle(29, App.Vector(0,0,47), App.Vector(0,0,1))
w1=Part.Wire([c1]); w2=Part.Wire([c2])
l=Part.makeLoft([w1,w2])
print("loft type:", type(l).__name__, "valid:", l.isValid(), "vol:", l.Volume, "solids:", len(l.Solids or []))
