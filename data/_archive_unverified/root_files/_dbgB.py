import FreeCAD as App, Part
App.newDocument()
c1=Part.makeCircle(17, App.Vector(0,0,0), App.Vector(0,0,1))
c2=Part.makeCircle(29, App.Vector(0,0,47), App.Vector(0,0,1))
w1=Part.Wire([c1]); w2=Part.Wire([c2])
l=Part.makeLoft([w1,w2], True)
print("loft solid=True ->", type(l).__name__, "valid:", l.isValid(), "vol:", l.Volume, "solids:", len(l.Solids or []))
# sweep solid check
cw=Part.Wire([Part.makeCircle(5, App.Vector(0,0,0), App.Vector(0,0,1))])
cf=Part.Face(cw)
lw=Part.Wire([Part.makeLine(App.Vector(0,0,0), App.Vector(0,0,30))])
s=lw.makePipe(cf)
print("pipe ->", type(s).__name__, "valid:", s.isValid(), "vol:", s.Volume, "solids:", len(s.Solids or []))
