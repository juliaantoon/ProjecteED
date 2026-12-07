# -*- coding: utf-8 -*-
"""
diag_mid.py : comprueba si el prompt intermedio de la referencia es el vecino
mas cercano al punto medio de origen y destino.

    python diag_mid.py [ruta a clip_vectors_2026.json]
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import runner  # noqa: E402
import RecommenderSystem as RS  # noqa: E402

VECTORS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "clip_vectors_2026.json")

with open(os.path.join(HERE, "sample_answers", "phase3_sample.json"), encoding="utf-8") as f:
    TRANS = json.load(f)["transitions"]

cfg = {"vectors_path": VECTORS,
       "limits": {"setup": 900, "phase1": 120, "preprocess": 900, "phase2": 420, "phase3": 360}}
r = runner.Runner(cfg, progress_path=None, capture=False)
mods = r.imports()
image_data, image_id = r.setup(mods)
system = RS.RecommenderSystem(VECTORS, image_data, image_id)
system.preprocess()


def unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else v


def vectors_of(field):
    out = []
    for key in system._keys:
        v = system.vectors[key].get(field)
        out.append(unit(v) if v else None)
    return out


SPACES = {"image": vectors_of("image_embedding"), "text": vectors_of("text_embedding")}
norm_prompts = [p.strip() for p in system._prompts_cache]

for n, t in enumerate(TRANS, 1):
    a = system._resolve_to_idx(t["uuid_1"])
    b = system._resolve_to_idx(t["uuid_2"])
    target = t["prompts"][1].strip()
    j = norm_prompts.index(target) if target in norm_prompts else None
    print("\nMuestra {} | prompt medio de la referencia: {}".format(n, target[:70]))
    if j is None:
        print("  no encuentro ese prompt en _prompts_cache")
        continue
    for name, vecs in SPACES.items():
        if vecs[a] is None or vecs[b] is None or vecs[j] is None:
            print("  {}: faltan vectores".format(name))
            continue
        mid = unit([x + y for x, y in zip(vecs[a], vecs[b])])
        sims = sorted(((sum(p * q for p, q in zip(mid, v)), i)
                       for i, v in enumerate(vecs) if v is not None and i not in (a, b)),
                      reverse=True)
        order = [i for _, i in sims]
        print("  {}: posicion del medio de la referencia respecto al punto medio: #{}".format(
            name, order.index(j) + 1))
        print("    top-3:", [norm_prompts[i][:40] for i in order[:3]])
