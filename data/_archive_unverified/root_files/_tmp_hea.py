# -*- coding: utf-8 -*-
import FreeCAD as App
import Part
import math

pts = [
    ('arc', (-32, -157.5, 0), (-12.9081, -149.592, 0), (-5, -130.5, 0)),
    ('arc', (5, -130.5, 0), (12.9081, -149.592, 0), (32, -157.5, 0)),
    ('arc', (32, 157.5, 0), (12.9081, 149.592, 0), (5, 130.5, 0)),
    ('arc', (-5, 130.5, 0), (-12.9081, 149.592, 0), (-32, 157.5, 0)),
]
lines = [
    ((-150, -175, 0), (150, -175, 0)),
    ((150, -175, 0), (150, -157.5, 0)),
    ((-150, -175, 0), (-150, -157.5, 0)),
    ((-150, -157.5, 0), (-32, -157.5, 0)),
    ((150, -157.5, 0), (32, -157.5, 0)),
    ((5, -130.5, 0), (5, 130.5, 0)),
    ((32, 157.5, 0), (150, 157.5, 0)),
    ((150, 157.5, 0), (150, 175, 0)),
    ((-150, 157.5, 0), (-32, 157.5, 0)),
    ((-5, 130.5, 0), (-5, -130.5, 0)),
    ((-150, 157.5, 0), (-150, 175, 0)),
    ((150, 175, 0), (-150, 175, 0)),
]
edges = []
for a in pts:
    edges.append(Part.Arc(App.Vector(*a[1]), App.Vector(*a[2]), App.Vector(*a[3])).toShape())
for p0, p1 in lines:
    edges.append(Part.makeLine(App.Vector(*p0), App.Vector(*p1)))
print('n edges:', len(edges))
try:
    w = Part.Wire(edges)
    print('wire valid:', w.isValid(), 'closed:', w.isClosed())
except Exception as e:
    print('raw wire fail:', e)
se = Part.sortEdges(edges)
print('sortEdges groups:', len(se), [len(g) for g in se])
w = Part.Wire(se[0])
print('sorted wire valid:', w.isValid(), 'closed:', w.isClosed())
try:
    f = Part.Face(w)
    print('face valid:', f.isValid())
    s = f.extrude(App.Vector(0, 0, 100))
    print('solid valid:', s.isValid(), 'solids:', len(s.Solids))
except Exception as e:
    print('face/extrude fail:', e)