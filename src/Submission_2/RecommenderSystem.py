# -*- coding: utf-8 -*-
"""
RecommenderSystem.py

Sistema de recomendacion de imagenes para las fases 2 y 3.
Utiliza embeddings CLIP para encontrar imagenes similares
y generar caminos de transicion.

Fase 2: find_similar_images()
Fase 3: find_transition_prompts()

Version vectorizada con numpy: todos los productos escalares se hacen
con multiplicaciones de matrices en vez de bucles en Python puro.
"""
import json
import math
import re
import heapq
from operator import mul

import numpy as np

# Parametros de configuracion
K_GRAPH = 18
COST_MODE = "linear"
HOP_COST = 0.65
DUP_PENALTY = 0.40
LEN_PENALTY = 0.025
SYMMETRIC = True
P3_MODE = "thresh"
TAU = 0.68
THRESH_COST = "ang"
N_SIDE = 150
N_MID = 3
ALL_NODES = True
FALLBACK_MODE = "chain"   # "chain" | "chain_a" | "bisect"
W_MIN = 1.0
W_SUM = 0.1
REPRO_K = 10
REPRO_SYM = True
REPRO_COST = "linear"

K_STORED = 18
PRECOMPUTED_TOPK = 10
BLOCK = 1000              # filas por bloque en la multiplicacion de matrices

STOP_WORDS = {
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'by',
    'with', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have', 'has', 'had',
    'do', 'does', 'did', 'will', 'would', 'should', 'could', 'may', 'might', 'must',
    'can', 'that', 'this', 'it', 'as', 'from', 'up', 'about', 'out', 'if', 'so',
    'than', 'no', 'not', 'only', 'own', 'such', 'too', 'very', 'just'
}

_WORD_RE = re.compile(r'\b[a-z]+\b')


class Gallery:
    """Clase para devolver los resultados de busqueda."""

    def __init__(self, images=None):
        self.images = list(images) if images is not None else []

    def __len__(self):
        return len(self.images)

    def __str__(self):
        return f"Gallery(imatges={len(self.images)})"


class RecommenderSystem:

    def __init__(self, vectors_path: str, image_data=None, image_id=None):
        self.vectors_path = vectors_path
        self.image_data = image_data
        self.image_id = image_id

        with open(vectors_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)

        self.vectors = raw_data["vectors"] if "vectors" in raw_data else raw_data

        self._keys = []
        self._key_to_idx = {}
        self._uuid_to_idx = {}
        self._idx_to_uuid = {}
        self._M = None            # matriz (n x dim) de vectores normalizados
        self._valid = None        # mascara: tiene embedding de imagen
        self._has_prompt = None   # mascara: tiene prompt no vacio
        self._prompts_cache = []
        self._words_cache = []
        self._wlen = []
        self._graph = None
        self._repro_graph = None
        self._neighbors = None
        self._topk = {}
        self._preprocessed = False

    @staticmethod
    def _extract_words(text: str) -> set:
        if not text or text == "None":
            return set()
        return {w for w in _WORD_RE.findall(text.lower()) if w not in STOP_WORDS}

    def _register_id_mappings(self):
        if self.image_id is None:
            return
        file_to_uuid = getattr(self.image_id, "_file_to_uuid", {})
        for file_path, uid in file_to_uuid.items():
            base_name = file_path.replace("\\", "/").split("/")[-1]
            stem = base_name[:-4] if base_name.lower().endswith(".png") else base_name
            idx = self._key_to_idx.get(stem)
            if idx is not None:
                uid_str = str(uid)
                self._uuid_to_idx[uid_str] = idx
                self._idx_to_uuid[idx] = uid_str

    def _resolve_to_idx(self, identifier: str):
        if identifier is None:
            return None
        s = str(identifier)
        idx = self._key_to_idx.get(s)
        if idx is not None:
            return idx
        idx = self._uuid_to_idx.get(s)
        if idx is not None:
            return idx
        if s.lower().endswith(".png"):
            return self._key_to_idx.get(s[:-4])
        return None

    def preprocess(self):
        if self._preprocessed:
            return

        self._keys = list(self.vectors.keys())
        self._key_to_idx = {k: i for i, k in enumerate(self._keys)}
        self._register_id_mappings()

        n = len(self._keys)
        if n == 0:
            self._M = np.zeros((0, 1), dtype=np.float32)
            self._valid = np.zeros(0, dtype=bool)
            self._has_prompt = np.zeros(0, dtype=bool)
            self._preprocessed = True
            return

        self._prompts_cache = [""] * n
        self._words_cache = [frozenset() for _ in range(n)]

        dim = next(
            (len(v["image_embedding"]) for v in self.vectors.values()
             if v.get("image_embedding")),
            1,
        )
        M = np.zeros((n, dim), dtype=np.float32)
        valid = np.zeros(n, dtype=bool)

        for i, key in enumerate(self._keys):
            prompt_str = self._get_prompt_by_idx(i)
            self._prompts_cache[i] = prompt_str
            self._words_cache[i] = frozenset(self._extract_words(prompt_str))

            raw_vec = self.vectors[key].get("image_embedding")
            if raw_vec and len(raw_vec) == dim:
                M[i] = raw_vec
                valid[i] = True

        norms = np.linalg.norm(M, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        M /= norms

        self._M = M
        self._valid = valid
        self._has_prompt = np.array([bool(p) for p in self._prompts_cache], dtype=bool)
        self._wlen = [len(w) for w in self._words_cache]

        self._build_neighbors()
        self._build_similarity_graph()
        self._preprocessed = True

    @staticmethod
    def cosine_similarity(vec_a, vec_b):
        if not vec_a or not vec_b:
            return 0.0
        dot = sum(map(mul, vec_a, vec_b))
        norm_a = math.sqrt(sum(map(mul, vec_a, vec_a)))
        norm_b = math.sqrt(sum(map(mul, vec_b, vec_b)))
        if norm_a and norm_b:
            return dot / (norm_a * norm_b)
        return 0.0

    def _build_neighbors(self):
        """Vecinos exactos de cada nodo, por bloques con multiplicacion de matrices."""
        if self._neighbors is not None:
            return

        n = len(self._keys)
        M, valid = self._M, self._valid
        self._neighbors = [[] for _ in range(n)]
        self._topk = {}

        k_store = min(max(K_STORED, PRECOMPUTED_TOPK, K_GRAPH), n - 1)
        if k_store <= 0:
            return

        for s in range(0, n, BLOCK):
            e = min(s + BLOCK, n)
            S = M[s:e] @ M.T
            S[:, ~valid] = -np.inf
            S[np.arange(e - s), np.arange(s, e)] = -np.inf
            part = np.argpartition(-S, k_store - 1, axis=1)[:, :k_store]

            for r in range(e - s):
                i = s + r
                if not valid[i]:
                    continue
                cand = part[r]
                sims = S[r, cand]
                order = np.argsort(-sims)
                nbrs = [(float(sims[o]), int(cand[o])) for o in order if sims[o] > -np.inf]
                self._neighbors[i] = nbrs
                self._topk[i] = [c for _, c in nbrs[:PRECOMPUTED_TOPK]]

    def _ids_from_indexes(self, idx_list, use_image_id_format):
        result_ids = []
        for idx in idx_list:
            if use_image_id_format and idx in self._idx_to_uuid:
                result_ids.append(self._idx_to_uuid[idx])
            else:
                result_ids.append(self._keys[idx])
        return result_ids

    def find_similar_images(self, query_uuid: str, k: int = 10) -> Gallery:
        if not self._preprocessed:
            self.preprocess()

        gallery = Gallery()
        q_idx = self._resolve_to_idx(query_uuid)
        if q_idx is None or k <= 0:
            return gallery
        if not self._valid[q_idx]:
            return gallery

        use_image_id_format = (
            str(query_uuid) in self._uuid_to_idx
            and str(query_uuid) not in self._key_to_idx
        )

        pre = self._topk.get(q_idx)
        if pre is not None and k <= len(pre):
            gallery.images = self._ids_from_indexes(pre[:k], use_image_id_format)
            return gallery

        sims = self._M @ self._M[q_idx]
        sims[~self._valid] = -np.inf
        sims[q_idx] = -np.inf

        k_eff = min(k, len(sims) - 1)
        if k_eff <= 0:
            return gallery
        top = np.argpartition(-sims, k_eff - 1)[:k_eff]
        top = top[np.argsort(-sims[top])]
        top = [int(i) for i in top if sims[i] > -np.inf]

        gallery.images = self._ids_from_indexes(top, use_image_id_format)
        return gallery

    @staticmethod
    def _edge_cost(sim: float):
        if COST_MODE == "hops":
            return 1.0
        if COST_MODE == "squared":
            return (1.0 - sim) ** 2 + 1e-4
        if COST_MODE == "angular":
            return math.acos(max(-1.0, min(1.0, sim))) + 1e-6
        if COST_MODE == "inverse":
            return 1.0 / max(sim, 1e-6)
        return max(0.0, 1.0 - sim) + HOP_COST

    def _build_similarity_graph(self):
        if self._graph is not None:
            return

        n = len(self._keys)
        edges = [dict() for _ in range(n)]
        prompts = self._prompts_cache

        for i in range(n):
            valid_nbrs = [(sim, j) for sim, j in self._neighbors[i] if sim > 0.0 and prompts[j]]
            for sim, j in valid_nbrs[:K_GRAPH]:
                cost = self._edge_cost(sim)
                if j not in edges[i] or cost < edges[i][j]:
                    edges[i][j] = cost
                if SYMMETRIC:
                    if i not in edges[j] or cost < edges[j][i]:
                        edges[j][i] = cost

        self._graph = [list(e.items()) for e in edges]

    def _get_prompt_by_idx(self, idx: int) -> str:
        if self.image_data is None:
            return ""

        mapped_uuid = self._idx_to_uuid.get(idx)
        if mapped_uuid:
            p = self.image_data.get_prompt(mapped_uuid)
            if p is not None and p != "None":
                return p

        key = self._keys[idx]
        p = self.image_data.get_prompt(key)
        if p is not None and p != "None":
            return p

        if self.image_id is not None:
            for fname in (f"{key}.png", key):
                uid = self.image_id.get_uuid(fname)
                if uid:
                    p = self.image_data.get_prompt(uid)
                    if p is not None and p != "None":
                        return p

        return ""

    def _shortest_path(self, start_idx, goal_idx):
        INF = float("inf")
        dist = {start_idx: 0.0}
        prev = {}
        pq = [(0.0, start_idx)]
        graph = self._graph
        words = self._words_cache
        wlen = self._wlen
        endpoint_words = words[start_idx] | words[goal_idx]
        pen = {}

        while pq:
            d, u = heapq.heappop(pq)
            if u == goal_idx:
                break
            if d > dist.get(u, INF):
                continue

            for v, w in graph[u]:
                if v == goal_idx:
                    nd = d + w
                else:
                    p = pen.get(v)
                    if p is None:
                        # (antes ponia "-" en vez de "*": error)
                        p = len(words[v] & endpoint_words) * DUP_PENALTY + wlen[v] * LEN_PENALTY
                        pen[v] = p
                    nd = d + w + p

                if nd < dist.get(v, INF):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))

        if goal_idx not in dist:
            return None

        path = [goal_idx]
        while path[-1] != start_idx:
            path.append(prev[path[-1]])
        path.reverse()
        return path

    def _two_hop_path(self, a, b):
        ga = dict(self._graph[a])
        gb = dict(self._graph[b])
        ends = self._words_cache[a] | self._words_cache[b]
        best = None
        for m, wa in ga.items():
            wb = gb.get(m)
            if wb is None or m == a or m == b:
                continue
            p = len(self._words_cache[m] & ends) * DUP_PENALTY + self._wlen[m] * LEN_PENALTY
            c = wa + wb + p
            if best is None or c < best[0]:
                best = (c, m)
        return [a, best[1], b] if best else None

    def _best_between(self, a, b, used):
        """Mejor nodo intermedio entre a y b: maximiza W_MIN*min(sa,sb) + W_SUM*(sa+sb)."""
        M = self._M
        prompts = self._prompts_cache
        sa = M @ M[a]
        sb = M @ M[b]
        score = W_MIN * np.minimum(sa, sb) + W_SUM * (sa + sb)
        score[~self._valid] = -np.inf
        score[~self._has_prompt] = -np.inf
        score[a] = -np.inf
        score[b] = -np.inf

        for i in np.argsort(-score):
            if score[i] == -np.inf:
                break
            if prompts[i] not in used:
                return int(i)
        return None

    def _mid_path(self, a, b):
        if not (self._valid[a] and self._valid[b]):
            return None
        used = {self._prompts_cache[a], self._prompts_cache[b]}
        mid = self._best_between(a, b, used)
        if mid is None:
            return None
        if FALLBACK_MODE == "bisect":
            used.add(self._prompts_cache[mid])
            left = self._best_between(a, mid, used)
            if left is not None:
                used.add(self._prompts_cache[left])
            right = self._best_between(mid, b, used)
            path = [a] + ([left] if left is not None else []) + [mid]
            path += ([right] if right is not None else []) + [b]
            return path
        if FALLBACK_MODE == "chain_a":
            path = [a, mid, b]
            cur = mid
            for _ in range(N_MID - 1):
                used.add(self._prompts_cache[cur])
                nxt = self._best_between(a, cur, used)
                if nxt is None:
                    break
                path.insert(1, nxt)
                cur = nxt
            return path
        path = [a, mid, b]
        cur = mid
        for _ in range(N_MID - 1):
            used.add(self._prompts_cache[cur])
            nxt = self._best_between(cur, b, used)
            if nxt is None:
                break
            path.insert(len(path) - 1, nxt)
            cur = nxt
        return path

    @staticmethod
    def _thresh_edge_cost(s):
        """Coste de arista (vale para escalares y arrays)."""
        if THRESH_COST == "log":
            return -np.log(np.clip(s, 1e-6, 0.999999))
        if THRESH_COST == "ang":
            return np.arccos(np.clip(s, -1.0, 0.999999))
        return 1.0 - s

    def _thresh_path(self, a, b, tau):
        """Camino mas barato en el grafo de umbral: arista si sim >= tau.
        Se evaluan caminos de 2, 3 y 4 nodos; devuelve None si no hay ninguno."""
        M = self._M
        if not (self._valid[a] and self._valid[b]):
            return None
        ec = self._thresh_edge_cost

        sa = M @ M[a]
        sb = M @ M[b]

        ok = self._valid.copy()
        ok[a] = False
        ok[b] = False
        if not ALL_NODES:
            ok &= self._has_prompt

        best = None  # (coste, camino)

        # a - b directo
        sab = float(M[a] @ M[b])
        if sab >= tau:
            best = (float(ec(sab)), [a, b])

        # a - m - b
        both = np.flatnonzero(ok & (sa >= tau) & (sb >= tau))
        if both.size:
            c2 = ec(sa[both]) + ec(sb[both])
            k = int(np.argmin(c2))
            if best is None or c2[k] < best[0]:
                best = (float(c2[k]), [a, int(both[k]), b])

        # a - i - j - b
        ia = np.flatnonzero(ok & (sa >= tau))
        ib = np.flatnonzero(ok & (sb >= tau))
        if ia.size > N_SIDE:
            ia = ia[np.argpartition(-sa[ia], N_SIDE - 1)[:N_SIDE]]
        if ib.size > N_SIDE:
            ib = ib[np.argpartition(-sb[ib], N_SIDE - 1)[:N_SIDE]]
        if ia.size and ib.size:
            Z = M[ia] @ M[ib].T
            cost = ec(sa[ia])[:, None] + ec(Z) + ec(sb[ib])[None, :]
            cost[Z < tau] = np.inf
            cost[ia[:, None] == ib[None, :]] = np.inf
            r, c = np.unravel_index(int(np.argmin(cost)), cost.shape)
            if np.isfinite(cost[r, c]) and (best is None or cost[r, c] < best[0]):
                best = (float(cost[r, c]), [a, int(ia[r]), int(ib[c]), b])

        return best[1] if best else None

    def _build_repro_graph(self):
        if self._repro_graph is not None:
            return
        n = len(self._keys)
        g = [dict() for _ in range(n)]
        for i in range(n):
            for sim, j in self._neighbors[i][:REPRO_K]:
                if REPRO_COST == "linear":
                    w = 1.0 - sim
                elif REPRO_COST == "inverse":
                    w = 1.0 / max(sim, 1e-6)
                elif REPRO_COST == "squared":
                    w = (1.0 - sim) ** 2
                elif REPRO_COST == "hops":
                    w = 1.0
                else:
                    w = 1.0 + 1e-3 * (1.0 - sim)
                if j not in g[i] or w < g[i][j]:
                    g[i][j] = w
                if REPRO_SYM and (i not in g[j] or w < g[j][i]):
                    g[j][i] = w
        self._repro_graph = g

    def _repro_path(self, s, t):
        self._build_repro_graph()
        g = self._repro_graph
        dist = {s: 0.0}
        prev = {}
        pq = [(0.0, s)]
        while pq:
            d, u = heapq.heappop(pq)
            if u == t:
                break
            if d > dist.get(u, float("inf")):
                continue
            for v, w in g[u].items():
                nd = d + w
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if t not in dist:
            return None
        path = [t]
        while path[-1] != s:
            path.append(prev[path[-1]])
        path.reverse()
        return path

    def find_transition_prompts(self, uuid_1: str, uuid_2: str) -> list:
        if not self._preprocessed:
            self.preprocess()

        start_idx = self._resolve_to_idx(uuid_1)
        goal_idx = self._resolve_to_idx(uuid_2)

        if start_idx is None or goal_idx is None:
            return []

        if start_idx == goal_idx:
            p = self._prompts_cache[start_idx]
            return [p] if p else []

        path_indices = None
        if P3_MODE == "thresh":
            path_indices = self._thresh_path(start_idx, goal_idx, TAU)
        if path_indices is None and P3_MODE == "repro":
            path_indices = self._repro_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = self._mid_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = self._two_hop_path(start_idx, goal_idx) or self._shortest_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = [start_idx, goal_idx]

        prompts = []
        for idx in path_indices:
            prompt = self._prompts_cache[idx]
            if prompt and prompt != "None":
                prompts.append(prompt)

        return prompts