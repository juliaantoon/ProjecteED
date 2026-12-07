# -*- coding: utf-8 -*-
"""
tune_phase3.py : busca els millors paràmetres de la Fase 3 contra les respostes de mostra.

Posa'l a la carpeta Submission_2 (al costat d'autograder_student.py) i executa:
    python tune_phase3.py [camí a clip_vectors_2026.json]

Com funciona (no cal modificar RecommenderSystem.py):
- Fa servir el mateix autograder_student.py, però intercepta la primera crida a
  find_transition_prompts. Llavors, amb el graf ja preprocessat, prova moltes
  combinacions de COST_MODE, K_GRAPH, SYMMETRIC, HOP_COST, DUP_PENALTY i LEN_PENALTY.
- Només es reconstrueix el graf per a cada combinació (els veïns es calculen un sol cop).
- Puntua amb la mateixa funció que el corrector: scoring.transition_quality.
- Al final imprimeix el top de configuracions i les línies a enganxar a RecommenderSystem.py.
"""
import sys
from itertools import product

import autograder_student as ag
import RecommenderSystem as RS
import scoring

TR = ag.load("phase3_sample.json")["transitions"]

# Els veïns guardats han de cobrir el K_GRAPH més gran que es prova.
RS.K_STORED = max(RS.K_STORED, 40)

KEYS = ("COST_MODE", "K_GRAPH", "SYMMETRIC", "HOP_COST", "DUP_PENALTY", "LEN_PENALTY")
MODES = ("linear", "squared", "angular", "hops", "inverse")
KGS = (4, 6, 8, 10, 12, 15, 18, 25, 30, 40)
HOPS = (0.0, 0.05, 0.1, 0.2, 0.5)
PEN = (0.0, 0.01, 0.03, 0.06, 0.1)

_orig = RS.RecommenderSystem.find_transition_prompts
_state = {"done": False}


def _set(cfg):
    for k, v in cfg.items():
        setattr(RS, k, v)


def _eval(rs, cfg):
    """Qualitat mitjana i per transició amb una configuració."""
    _set(cfg)
    rs._graph = None
    rs._build_similarity_graph()
    quals = []
    for tr in TR:
        try:
            prompts = _orig(rs, tr["uuid_1"], tr["uuid_2"])
        except Exception:
            prompts = []
        quals.append(scoring.transition_quality(prompts, tr["word_dict"]))
    return sum(quals) / len(quals), quals


def _tune(rs):
    pc = getattr(rs, "_prompts_cache", None)
    if pc is not None:
        n_ok = sum(1 for p in pc if p)
        print("\n[tune] Prompts carregats: {} de {}".format(n_ok, len(pc)), flush=True)
        if n_ok == 0:
            print("[tune] ERROR: no hi ha cap prompt. ImageData no ha llegit les metadades "
                  "(revisa cfg.read_png_metadata i ROOT_DIR). No té sentit ajustar res.\n", flush=True)
            return
    base = {k: getattr(RS, k) for k in KEYS}
    results = []
    seen = set()

    def run(cfg):
        key = tuple(cfg[k] for k in KEYS)
        if key in seen:  # no repeteixis configuracions ja avaluades
            return
        seen.add(key)
        m, q = _eval(rs, cfg)
        results.append((m, q, dict(cfg)))
        if len(results) % 20 == 0:
            print("  ... {} configuracions provades".format(len(results)), flush=True)

    print("\n[tune] Fase 3: {} transicions de mostra".format(len(TR)), flush=True)
    run(base)  # configuració actual (en cas d'empat es prefereix)
    for mode in MODES:
        for kg, sym, h in product(KGS, (True, False), HOPS if mode == "linear" else (0.0,)):
            run(dict(base, COST_MODE=mode, K_GRAPH=kg, SYMMETRIC=sym, HOP_COST=h,
                     DUP_PENALTY=0.0, LEN_PENALTY=0.0))
    best = max(results, key=lambda r: r[0])[2]
    for d, l in product(PEN, PEN):
        run(dict(best, DUP_PENALTY=d, LEN_PENALTY=l))

    results.sort(key=lambda r: -r[0])
    cur = results[[r[2] for r in results].index(base)]
    print("\n[tune] Configuració ACTUAL : qualitat {:.1%}  per transició {}".format(
        cur[0], ["{:.0%}".format(x) for x in cur[1]]))
    print("[tune] TOP 15:")
    for m, q, c in results[:15]:
        print("  {:6.1%} {}  {}".format(m, ["{:.0%}".format(x) for x in q],
              " ".join("{}={}".format(k, c[k]) for k in KEYS)))
    b = results[0][2]
    print("\n[tune] Enganxa això a RecommenderSystem.py:")
    print('K_GRAPH = {}\nCOST_MODE = "{}"\nHOP_COST = {}\nDUP_PENALTY = {}\nLEN_PENALTY = {}\nSYMMETRIC = {}'.format(
        b["K_GRAPH"], b["COST_MODE"], b["HOP_COST"], b["DUP_PENALTY"], b["LEN_PENALTY"], b["SYMMETRIC"]))
    print("[tune] Només hi ha {} transicions de mostra: mira que la millor ho sigui a totes, "
          "no només a una (Gradescope en fa 3 de diferents).\n".format(len(TR)), flush=True)

    _set(b)  # el resultat final de l'autograder reflectirà la millor configuració
    rs._graph = None
    rs._build_similarity_graph()


def _patched(self, uuid_1, uuid_2):
    if not _state["done"]:
        _state["done"] = True
        _tune(self)
    return _orig(self, uuid_1, uuid_2)


RS.RecommenderSystem.find_transition_prompts = _patched

if __name__ == "__main__":
    ag.main()
    if not _state["done"]:
        print("\n[tune] AVÍS: l'autograder no ha cridat find_transition_prompts del meu mòdul; "
              "no s'ha pogut ajustar res.")
