# -*- coding: utf-8 -*-
import heapq, itertools, json, math, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import runner, scoring
import RecommenderSystem as RS

DEFAULT = "/Users/juliaantoncornejo/Desktop/UAB - Enginyeria de Dades /2n/1r Semestre/Estructura de Dades/Projecte /clip_vectors_2026.json"
if len(sys.argv) > 1:
    VEC = sys.argv[1]
elif os.path.isfile(os.path.join(HERE, "clip_vectors_2026.json")):
    VEC = os.path.join(HERE, "clip_vectors_2026.json")
else:
    VEC = DEFAULT

with open(os.path.join(HERE, "sample_answers", "phase3_sample.json"), encoding="utf-8") as f:
    trans = json.load(f)["transitions"]

r = runner.Runner({"limits": {"setup": 600}}, progress_path=None, capture=False)
mods = r.imports()
image_data, image_id = r.setup(mods)
print("Imatges carregades:", r.p["setup"], flush=True)

RS.K_STORED = 40
system = RS.RecommenderSystem(VEC, image_data, image_id)
t0 = time.time()
print("Preprocessant (uns minuts)...", flush=True)
system.preprocess()
print("Preprocés: %.0f s\n" % (time.time() - t0), flush=True)

# ---------------- 1) DIAGNÒSTIC (sense numpy) ----------------
keys = system._keys
P = {p.strip(): i for i, p in enumerate(system._prompts_cache) if p}

def unit(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]

def sims_row(field, a):
    """Similitud cosinus de l'element a amb tots els altres."""
    if field == "image_embedding":
        va = system._norm_img_vecs[a]
        return [sum(x * y for x, y in zip(va, system._norm_img_vecs[j])) if system._norm_img_vecs[j] else -9
                for j in range(len(keys))]
    va = unit(system.vectors[keys[a]][field])
    out = []
    for k in keys:
        vb = system.vectors[k][field]
        nb = math.sqrt(sum(y * y for y in vb)) or 1.0
        out.append(sum(x * y for x, y in zip(va, vb)) / nb)
    return out

def rank_in(s, a, b):
    return sum(1 for j, x in enumerate(s) if j != a and x > s[b]) + 1

print("=== DIAGNÒSTIC (posició al rànquing de veïns; 1 = el més proper) ===", flush=True)
for n, t in enumerate(trans, 1):
    idx = [P.get(p.strip()) for p in t["prompts"]]
    if None in idx:
        print("Mostra", n, ": no trobo algun prompt a la cache"); continue
    a, m, b = idx
    for name, field in (("image", "image_embedding"), ("text", "text_embedding")):
        sa = sims_row(field, a)
        sb = sims_row(field, b)
        print("Mostra %d %-5s | mig dins veïns de l'origen: #%d | del destí: #%d | origen->destí: #%d"
              % (n, name, rank_in(sa, a, m), rank_in(sb, b, m), rank_in(sa, a, b)), flush=True)

# ---------------- 2) QUADRÍCULA ----------------
def make_sp(dup_w, len_w):
    def sp(self, s, g):
        dist, prev, pq = {s: 0.0}, {}, [(0.0, s)]
        ew = self._words_cache[s] | self._words_cache[g]
        while pq:
            d, u = heapq.heappop(pq)
            if u == g: break
            if d > dist.get(u, float("inf")): continue
            for v, w in self._graph[u]:
                extra = 0.0
                if v != g:
                    vw = self._words_cache[v]
                    extra = len(vw & ew) * dup_w + len(vw) * len_w
                nd = d + w + extra
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd; prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if g not in dist: return None
        path = [g]
        while path[-1] != s: path.append(prev[path[-1]])
        return path[::-1]
    return sp

rows = []
print("\n=== QUADRÍCULA ===", flush=True)
for k, mode, dup, ln in itertools.product([10, 18, 30], ["linear", "hops", "squared"],
                                          [0.0, 0.2, 0.4, 0.8], [0.0, 0.025, 0.1]):
    RS.K_GRAPH, RS.COST_MODE = k, mode
    RS.RecommenderSystem._shortest_path = make_sp(dup, ln)
    system._graph = None
    system._build_similarity_graph()
    qs, lens = [], []
    for t in trans:
        pr = system.find_transition_prompts(t["uuid_1"], t["uuid_2"])
        qs.append(scoring.transition_quality(pr, t["word_dict"])); lens.append(len(pr))
    rows.append((sum(qs) / len(qs), k, mode, dup, ln, qs, lens))
    print(k, mode, dup, ln, "->", round(rows[-1][0], 3), flush=True)

rows.sort(key=lambda x: -x[0])
print("\n=== TOP 15 ===\ncalitat   K  mode     dup  len    per mostra        passos")
for q, k, mode, dup, ln, qs, lens in rows[:15]:
    print("%.3f   %3d %-8s %.1f  %.3f  %s  %s" % (q, k, mode, dup, ln, [round(x, 2) for x in qs], lens))