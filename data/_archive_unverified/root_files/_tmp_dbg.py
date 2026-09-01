# -*- coding: utf-8 -*-
import json, sys
sys.path.insert(0, '.')
from generators.freecad_generator import _geometry_closed, _loop_closed

cache = {}
for l in open('data/reparsed_cache.jsonl', encoding='utf-8'):
    r = json.loads(l)
    cache[r['part']] = r
rp = cache['80x80x8cm shower box']
for s in rp['sketches']:
    g = s.get('geometry') or []
    print(s['name'], 'closed=', _geometry_closed(g), 'types=', [e['type'] for e in g])
    from generators.freecad_generator import _partition_edges
    for i, loop in enumerate(_partition_edges(g)):
        print('   loop', i, 'n=', len(loop), '_loop_closed=', _loop_closed(loop), 'types=', [e['type'] for e in loop])