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
from collections import defaultdict

# Parametros de configuracion
K_GRAPH = 20
COST_MODE = "linear"
HOP_COST = 0.55
DUP_PENALTY = 0.45
LEN_PENALTY = 0.015
SYMMETRIC = True

N_TOP_DIMS = 12
N_CANDIDATES = 400
K_STORED = 20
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
        self._prompts_cache = []
        self._words_cache = []
        self._wlen = []
        self._word_to_idxs = defaultdict(list)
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
        self._prompts_cache = [""] * n
        self._words_cache = [frozenset() for _ in range(n)]
        self._word_to_idxs.clear()
        self._dim_buckets.clear()

        for i, key in enumerate(self._keys):
            prompt_str = self._get_prompt_by_idx(i)
            self._prompts_cache[i] = prompt_str
            wset = frozenset(self._extract_words(prompt_str))
            self._words_cache[i] = wset
            for w in wset:
                self._word_to_idxs[w].append(i)

            raw_vec = self.vectors[key].get("image_embedding")
            if not raw_vec:
                continue

            norm = math.sqrt(sum(x * x for x in raw_vec))
            if norm > 0.0:
                inv_norm = 1.0 / norm
                norm_vec = tuple(x * inv_norm for x in raw_vec)
            else:
                norm_vec = tuple(0.0 for _ in raw_vec)

            self._norm_img_vecs[i] = norm_vec

            top_dims = heapq.nlargest(N_TOP_DIMS, range(len(norm_vec)), key=lambda d: abs(norm_vec[d]))
            for d in top_dims:
                sign = 1 if norm_vec[d] >= 0.0 else -1
                self._dim_buckets[(d, sign)].append(i)

        self._wlen = [len(w) for w in self._words_cache]
        self._build_neighbors()
        self._build_similarity_graph()
        self._preprocessed = True

    @staticmethod
    def cosine_similarity(vec_a, vec_b):
        if not vec_a or not vec_b:
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        norm_a = math.sqrt(sum(a * a for a in vec_a))
        norm_b = math.sqrt(sum(b * b for b in vec_b))
        if norm_a and norm_b:
            return dot / (norm_a * norm_b)
        return 0.0

    @staticmethod
    def _dot_normalized(v1, v2):
        return sum(a * b for a, b in zip(v1, v2))

    def _build_neighbors(self):
        if self._neighbors is not None:
            return

        n = len(self._keys)
        self._neighbors = [[] for _ in range(n)]
        self._topk = {}
        vecs = self._norm_img_vecs
        k_store = max(K_STORED, PRECOMPUTED_TOPK, K_GRAPH)

        for i in range(n):
            v_i = vecs[i]
            if v_i is None:
                continue

            top_dims = heapq.nlargest(N_TOP_DIMS, range(len(v_i)), key=lambda d: abs(v_i[d]))
            cand_counts = defaultdict(int)
            for d in top_dims:
                sign = 1 if v_i[d] >= 0.0 else -1
                for c in self._dim_buckets.get((d, sign), ()):
                    if c != i:
                        cand_counts[c] += 1

            if len(cand_counts) >= k_store:
                candidates = heapq.nlargest(N_CANDIDATES, cand_counts.keys(), key=lambda c: cand_counts[c])
            else:
                candidates = [j for j in range(n) if j != i]

            nbrs = heapq.nlargest(
                k_store,
                ((self._dot_normalized(v_i, vecs[c]), c) for c in candidates if vecs[c] is not None),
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

        top_q_dims = heapq.nlargest(14, range(len(q_vec)), key=lambda d: abs(q_vec[d]))
        candidate_counts = defaultdict(int)
        for d in top_q_dims:
            sign = 1 if q_vec[d] >= 0.0 else -1
            for cand_idx in self._dim_buckets.get((d, sign), ()):
                if cand_idx != q_idx:
                    candidate_counts[cand_idx] += 1

        if len(candidate_counts) >= k:
            candidates = heapq.nlargest(450, candidate_counts.keys(), key=lambda idx: candidate_counts[idx])
        else:
            candidates = [i for i in range(len(self._keys)) if i != q_idx]

        vecs = self._norm_img_vecs
        scored = [(self._dot_normalized(q_vec, vecs[c_idx]), c_idx) for c_idx in candidates if vecs[c_idx] is not None]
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

    def _word_similarity(self, w_a, w_b):
        if not w_a or not w_b:
            return 0.0
        inter = len(w_a & w_b)
        if inter == 0:
            return 0.0
        return inter / len(w_a | w_b)

    def _heuristic(self, idx_words, goal_words):
        if not goal_words:
            return 0.0
        if not idx_words:
            return 0.35
        overlap = len(idx_words & goal_words) / len(goal_words)
        return 0.35 * (1.0 - overlap)

    def _lexical_bridges(self, node_idx, goal_words, limit=4):
        n_words = self._words_cache[node_idx]
        if not n_words and not goal_words:
            return []
        cand_counts = defaultdict(int)
        for w in (n_words | goal_words):
            for c_idx in self._word_to_idxs.get(w, ()):
                if c_idx != node_idx and self._prompts_cache[c_idx]:
                    cand_counts[c_idx] += 1
        if not cand_counts:
            return []
        best = heapq.nlargest(limit, cand_counts.keys(), key=lambda c: cand_counts[c])
        bridges = []
        for b_idx in best:
            w_sim = self._word_similarity(n_words, self._words_cache[b_idx])
            g_sim = self._word_similarity(self._words_cache[b_idx], goal_words)
            cost = max(0.25, HOP_COST + 0.45 * (1.0 - 0.5 * (w_sim + g_sim)))
            bridges.append((b_idx, cost))
        return bridges

    def _shortest_path(self, start_idx, goal_idx):
        INF = float("inf")
        g_score = {start_idx: 0.0}
        prev = {}
        words = self._words_cache
        wlen = self._wlen
        goal_words = words[goal_idx]
        start_h = self._heuristic(words[start_idx], goal_words)
        open_heap = [(start_h, 0.0, start_idx)]
        graph = self._graph
        closed = set()
        expanded = 0

        while open_heap and expanded < 2500:
            _, d, u = heapq.heappop(open_heap)
            if u == goal_idx:
                break
            if u in closed or d > g_score.get(u, INF):
                continue
            closed.add(u)
            expanded += 1

            u_words = words[u]
            adj_list = list(graph[u])
            if expanded <= 40:
                adj_list.extend(self._lexical_bridges(u, goal_words, limit=3))

            for v, w in adj_list:
                if v in closed or v == start_idx:
                    continue
                if v == goal_idx:
                    nd = d + w
                else:
                    v_words = words[v]
                    step_sim = self._word_similarity(u_words, v_words)
                    goal_sim = self._word_similarity(v_words, goal_words)
                    bonus = 0.14 * step_sim + 0.16 * goal_sim
                    pen = wlen[v] * LEN_PENALTY + (DUP_PENALTY if v_words == u_words else 0.0)
                    nd = d + max(0.05, w - bonus + pen)

                if nd < g_score.get(v, INF):
                    g_score[v] = nd
                    prev[v] = u
                    f_score = nd + self._heuristic(words[v], goal_words)
                    heapq.heappush(open_heap, (f_score, nd, v))

        if goal_idx not in prev:
            return None

        path = [goal_idx]
        while path[-1] != start_idx:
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

        path_indices = self._shortest_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = [start_idx, goal_idx]

        prompts = []
        for idx in path_indices:
            prompt = self._prompts_cache[idx]
            if prompt and prompt != "None":
                if not prompts or prompts[-1] != prompt:
                    prompts.append(prompt)

        return prompts