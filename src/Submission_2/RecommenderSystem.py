# -*- coding: utf-8 -*-
"""
RecommenderSystem.py

Sistema de recomendacion de imagenes para las fases 2 y 3.
Utiliza embeddings CLIP para encontrar imagenes similares
y generar caminos de transicion.

Fase 2: find_similar_images()
Fase 3: find_transition_prompts()
"""
import json
import math
import re
import heapq
from array import array
from operator import mul
from collections import defaultdict

# Parametros de configuracion
K_GRAPH = 18
COST_MODE = "linear"
HOP_COST = 0.65
DUP_PENALTY = 0.40
LEN_PENALTY = 0.025
SYMMETRIC = True
P3_MODE = "mid"
N_MID = 1
W_MIN = 1.0
W_SUM = 0.1
W_TXT_MID = 0.08
W_KW_MID = 0.05
C_W_IMG = 2.0
C_W_TXT = 1.0
C_W_X1 = 1.0
C_W_X2 = 1.0

N_TOP_DIMS = 12
N_CANDIDATES = 400
K_STORED = 18
PRECOMPUTED_TOPK = 10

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
        self._norm_img_vecs = []
        self._norm_txt_vecs = []
        self._prompts_cache = []
        self._words_cache = []
        self._wlen = []
        self._dim_buckets = defaultdict(list)
        self._graph = None
        self._neighbors = None
        self._topk = {}
        self._preprocessed = False

    @staticmethod
    def _extract_words(text: str) -> set:
        if not text or text == "None":
            return set()
        return {w for w in _WORD_RE.findall(text.lower()) if w not in STOP_WORDS}

    @staticmethod
    def _top_dims_signed(vec):
        indexed = [(abs(val), idx, 1 if val >= 0.0 else -1) for idx, val in enumerate(vec)]
        return [(idx, sign) for _, idx, sign in heapq.nlargest(N_TOP_DIMS, indexed)]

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
            self._preprocessed = True
            return

        self._norm_img_vecs = [None] * n
        self._norm_txt_vecs = [None] * n
        self._prompts_cache = [""] * n
        self._words_cache = [frozenset() for _ in range(n)]
        self._dim_buckets.clear()

        for i, key in enumerate(self._keys):
            prompt_str = self._get_prompt_by_idx(i)
            self._prompts_cache[i] = prompt_str
            self._words_cache[i] = frozenset(self._extract_words(prompt_str))

            raw_txt = self.vectors[key].get("text_embedding")
            if raw_txt:
                tn = math.sqrt(sum(map(mul, raw_txt, raw_txt)))
                if tn > 0.0:
                    inv_tn = 1.0 / tn
                    self._norm_txt_vecs[i] = tuple(x * inv_tn for x in raw_txt)

            raw_vec = self.vectors[key].get("image_embedding")
            if not raw_vec:
                continue

            norm = math.sqrt(sum(map(mul, raw_vec, raw_vec)))
            if norm > 0.0:
                inv_norm = 1.0 / norm
                norm_vec = tuple(x * inv_norm for x in raw_vec)
            else:
                norm_vec = tuple(0.0 for _ in raw_vec)

            self._norm_img_vecs[i] = norm_vec

            for d, sign in self._top_dims_signed(norm_vec):
                self._dim_buckets[(d, sign)].append(i)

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

    @staticmethod
    def _dot_normalized(v1, v2):
        return sum(map(mul, v1, v2))

    def _build_neighbors(self):
        if self._neighbors is not None:
            return

        n = len(self._keys)
        self._neighbors = [[] for _ in range(n)]
        self._topk = {}
        vecs = self._norm_img_vecs
        k_store = max(K_STORED, PRECOMPUTED_TOPK, K_GRAPH)
        dot_fn = self._dot_normalized
        buckets = self._dim_buckets

        for i in range(n):
            v_i = vecs[i]
            if v_i is None:
                continue

            cand_counts = defaultdict(int)
            for d, sign in self._top_dims_signed(v_i):
                for c in buckets.get((d, sign), ()):
                    if c != i:
                        cand_counts[c] += 1

            if len(cand_counts) >= k_store:
                candidates = heapq.nlargest(N_CANDIDATES, cand_counts.keys(), key=cand_counts.__getitem__)
            else:
                candidates = [j for j in range(n) if j != i]

            nbrs = heapq.nlargest(
                k_store,
                ((dot_fn(v_i, vecs[c]), c) for c in candidates if vecs[c] is not None),
                key=lambda x: x[0]
            )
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

        q_vec = self._norm_img_vecs[q_idx]
        if q_vec is None:
            return gallery

        use_image_id_format = (
            str(query_uuid) in self._uuid_to_idx
            and str(query_uuid) not in self._key_to_idx
        )

        pre = self._topk.get(q_idx)
        if pre is not None and k <= len(pre):
            gallery.images = self._ids_from_indexes(pre[:k], use_image_id_format)
            return gallery

        candidate_counts = defaultdict(int)
        for d, sign in self._top_dims_signed(q_vec):
            for cand_idx in self._dim_buckets.get((d, sign), ()):
                if cand_idx != q_idx:
                    candidate_counts[cand_idx] += 1

        if len(candidate_counts) >= k:
            candidates = heapq.nlargest(450, candidate_counts.keys(), key=candidate_counts.__getitem__)
        else:
            candidates = [i for i in range(len(self._keys)) if i != q_idx]

        vecs = self._norm_img_vecs
        dot_fn = self._dot_normalized
        scored = [(dot_fn(q_vec, vecs[c_idx]), c_idx) for c_idx in candidates if vecs[c_idx] is not None]
        top_k = heapq.nlargest(k, scored, key=lambda item: item[0])
        gallery.images = self._ids_from_indexes([idx for _, idx in top_k], use_image_id_format)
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
                        p = len(words[v] & endpoint_words) - DUP_PENALTY + wlen[v] * LEN_PENALTY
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
            p = len(self._words_cache[m] & ends) - DUP_PENALTY + self._wlen[m] * LEN_PENALTY
            c = wa + wb + p
            if best is None or c < best[0]:
                best = (c, m)
        return [a, best[1], b] if best else None

    def _mid_path(self, a, b):
        vecs = self._norm_img_vecs
        txts = self._norm_txt_vecs
        words_list = self._words_cache
        prompts = self._prompts_cache

        va, vb = vecs[a], vecs[b]
        if va is None or vb is None:
            return None

        ta, tb = txts[a], txts[b]
        wa, wb = words_list[a], words_list[b]
        used = {prompts[a], prompts[b]}
        dot_fn = self._dot_normalized
        scored = []

        for m, vm in enumerate(vecs):
            if vm is None or m == a or m == b:
                continue
            pm = prompts[m]
            if not pm:
                continue

            sa = dot_fn(va, vm)
            sb = dot_fn(vb, vm)
            s = W_MIN * (sa if sa < sb else sb) + W_SUM * (sa + sb)

            tm = txts[m]
            if tm is not None and ta is not None and tb is not None:
                sta = dot_fn(ta, tm)
                stb = dot_fn(tb, tm)
                s += W_TXT_MID * ((sta if sta < stb else stb) + 0.1 * (sta + stb))

            wm = words_list[m]
            if wm and (wa or wb):
                ov_a = (len(wm & wa) / len(wa)) if wa else 0.0
                ov_b = (len(wm & wb) / len(wb)) if wb else 0.0
                s += W_KW_MID * (ov_a + ov_b)

            scored.append((s, sa - sb, m))

        if not scored:
            return None

        scored.sort(key=lambda x: -x[0])
        chosen = []
        for s, d, m in scored:
            pm = prompts[m]
            if pm in used:
                continue
            used.add(pm)
            chosen.append((d, m))
            if len(chosen) >= max(1, N_MID):
                break

        if not chosen:
            return None

        chosen.sort(key=lambda x: -x[0])
        return [a] + [m for _, m in chosen] + [b]

    def _consensus_path(self, a, b):
        I = self._norm_img_vecs
        T = self._norm_txt_vecs
        ia, ib = I[a], I[b]
        if ia is None or ib is None:
            return None
        prompts = self._prompts_cache
        used = {prompts[a], prompts[b]}
        valid = [
            m for m in range(len(I))
            if m != a and m != b and I[m] is not None and prompts[m] and prompts[m] not in used
        ]
        if not valid:
            return None

        ta, tb = T[a], T[b]
        crit = []

        s_img = {}
        for m in valid:
            x = sum(map(mul, ia, I[m]))
            y = sum(map(mul, ib, I[m]))
            s_img[m] = W_MIN * min(x, y) + W_SUM * (x + y)
        crit.append((C_W_IMG, s_img))

        if ta is not None and tb is not None:
            s_txt = {}
            for m in valid:
                tm = T[m]
                if tm is not None:
                    x = sum(map(mul, ta, tm))
                    y = sum(map(mul, tb, tm))
                    s_txt[m] = min(x, y) + W_SUM * (x + y)
            crit.append((C_W_TXT, s_txt))

        s_x1 = {}
        for m in valid:
            tm = T[m]
            if tm is not None:
                x = sum(map(mul, ia, tm))
                y = sum(map(mul, ib, tm))
                s_x1[m] = min(x, y) + W_SUM * (x + y)
        crit.append((C_W_X1, s_x1))

        if ta is not None and tb is not None:
            s_x2 = {}
            for m in valid:
                x = sum(map(mul, ta, I[m]))
                y = sum(map(mul, tb, I[m]))
                s_x2[m] = min(x, y) + W_SUM * (x + y)
            crit.append((C_W_X2, s_x2))

        n_valid = len(valid)
        total = {m: 0.0 for m in valid}
        for w, sc in crit:
            order = sorted(sc, key=sc.__getitem__, reverse=True)
            ranks = {m: r for r, m in enumerate(order)}
            for m in valid:
                total[m] += w * ranks.get(m, n_valid)

        best = min(valid, key=lambda m: (total[m], -s_img[m]))
        return [a, best, b]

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
        try:
            if P3_MODE == "consensus":
                path_indices = self._consensus_path(start_idx, goal_idx)
            elif P3_MODE == "mid":
                path_indices = self._mid_path(start_idx, goal_idx)
        except Exception:
            path_indices = None
        if path_indices is None and P3_MODE != "graph":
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