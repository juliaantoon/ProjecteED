# -*- coding: utf-8 -*-
"""
diag_fase3.py : barrido local de configuraciones del grafo de la Fase 3.

Ponlo en la misma carpeta que autograder_student.py, runner.py, scoring.py,
sample_answers/ y tu codigo. Ejecuta:

    python diag_fase3.py [ruta a clip_vectors_2026.json]

Hace el preprocess UNA sola vez y luego reconstruye solo el grafo para cada
configuracion (K_GRAPH, coste, penalizacion por palabras, simetria), midiendo
la calidad con scoring.transition_quality sobre las transiciones de muestra.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import runner   # noqa: E402
import scoring  # noqa: E402
import RecommenderSystem as RS  # noqa: E402

VECTORS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "clip_vectors_2026.json")

with open(os.path.join(HERE, "sample_answers", "phase3_sample.json"), encoding="utf-8") as f:
    p3 = json.load(f)
TRANS = p3["transitions"]

cfg = {"vectors_path": VECTORS,
       "limits": {"setup": 900, "phase1": 120, "preprocess": 900, "phase2": 420, "phase3": 360}}
r = runner.Runner(cfg, progress_path=None, capture=False)
mods = r.imports()
image_data, image_id = r.setup(mods)
if image_data is None:
    sys.exit("No se han podido cargar ImageData/ImageID: " + str(r.p["setup"]))

system = RS.RecommenderSystem(VECTORS, image_data, image_id)
system.preprocess()

N = len(system._keys)
BASE_WORDS, BASE_WLEN = system._words_cache, system._wlen
ORIG = (RS.K_GRAPH, RS.COST_MODE, RS.HOP_COST, RS.DUP_PENALTY, RS.LEN_PENALTY, RS.SYMMETRIC)
DUP0, LEN0 = RS.DUP_PENALTY, RS.LEN_PENALTY


def configure(k, mode, hop_cost, penalty, sym):
    RS.K_GRAPH, RS.COST_MODE, RS.HOP_COST, RS.SYMMETRIC = k, mode, hop_cost, sym
    if penalty:
        system._words_cache, system._wlen = BASE_WORDS, BASE_WLEN
        RS.DUP_PENALTY, RS.LEN_PENALTY = DUP0, LEN0
    else:  # sin penalizacion por palabras: solo cuenta el coste de aristas
        system._words_cache, system._wlen = [frozenset()] * N, [0] * N
        RS.DUP_PENALTY, RS.LEN_PENALTY = 0.0, 0.0
    system._graph = None
    system._build_similarity_graph()


def evaluate():
    rows = []
    for t in TRANS:
        prompts = system.find_transition_prompts(t["uuid_1"], t["uuid_2"])
        # la penalizacion usa _words_cache; los prompts salen de _prompts_cache (intacto)
        q = scoring.transition_quality(prompts, t["word_dict"])
        rows.append((len(prompts), t.get("path_length"), q, prompts))
    return rows


def show_mismatches(prompts, word_dict):
    mine = scoring.word_counts(prompts)
    for w, c in word_dict.items():
        m = mine.get(w, 0)
        if m != c:
            print("      '{}': tu={} referencia={}".format(w, m, c))


variants = [  # (mode, hop_cost, penalty)
    ("linear", 0.65, True),    # configuracion actual
    ("linear", 0.65, False),   # actual sin penalizacion de palabras
    ("linear", 20.0, False),   # casi saltos minimos, desempata por similitud
    ("hops", 1.0, False),      # BFS puro
]
print("{:>3} {:>7} {:>6} {:>5} {:>4} | {}".format("k", "mode", "hopc", "pen", "sym", "len/ref y calidad por transicion | media"))
best = None
for k in (5, 8, 10, 12, 15, 18):
    for mode, hc, pen in variants:
        for sym in (True, False):
            configure(k, mode, hc, pen, sym)
            rows = evaluate()
            mean = sum(x[2] for x in rows) / len(rows)
            det = "  ".join("{}/{} q={:.2f}".format(a, b, c) for a, b, c, _ in rows)
            print("{:>3} {:>7} {:>6} {:>5} {:>4} | {} | {:.3f}".format(k, mode, hc, str(pen), str(sym), det, mean))
            if best is None or mean > best[0]:
                best = (mean, (k, mode, hc, pen, sym))

print("\nMejor en las muestras:", best)

# detalle de palabras que fallan con la configuracion actual
configure(ORIG[0], ORIG[1], ORIG[2], True, ORIG[5])
print("\nDetalle con la configuracion actual:")
for i, (a, b, c, prompts) in enumerate(evaluate(), 1):
    print("  [{}] {} pasos (ref {}), calidad {:.2f}".format(i, a, b, c))
    show_mismatches(prompts, TRANS[i - 1]["word_dict"])
