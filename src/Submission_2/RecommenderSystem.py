# -*- coding: utf-8 -*-
"""
RecommenderSystem.py - Student Template for Image Recommendation System

This class implements the recommendation system for Phase 2 and Phase 3 of the project.
It uses CLIP embeddings to find similar images and generate transition paths.

IMPORTANT NOTES FOR STUDENTS:
- Fill in the methods below with your own implementation
- Keep the method signatures exactly as shown (parameters and return types)
- You can add helper methods if needed
- The cosine_similarity function is provided for your convenience


Phases:
- Phase 2: find_similar_images() - Find k most similar images
- Phase 3: find_transition_prompts() - Find path connecting two images
"""
import json
import math
import re
import heapq
from collections import defaultdict

try:  
    import numpy as np
except Exception: 
    np = None

K_GRAPH = 18            # Veïns per node al graf de transicions (Fase 3).
COST_MODE = "linear"    # "hops" | "linear" (1-sim) | "squared" ((1-sim)^2) | "angular" | "inverse".
HOP_COST = 0.65         # Cost fix per salt en mode "linear" (més alt = camins més curts).
DUP_PENALTY = 0.40      # Penalització per paraula repetida respecte als extrems.
LEN_PENALTY = 0.025     # Penalització per paraula del prompt (prompts llargs).
SYMMETRIC = True        # Si és True, afegeix també l'aresta inversa al graf.
N_TOP_DIMS = 12         # Dimensions dominants indexades per vector (camí sense numpy).
N_CANDIDATES = 400      # Candidats per node durant el preprocés (camí sense numpy).
K_STORED = 18           # Veïns ordenats que es guarden per node (>= 10).
PRECOMPUTED_TOPK = 10   # Mida del top-k precalculat per a la Fase 2.
CHUNK = 500             # Files per bloc en el producte matricial (numpy).

STOP_WORDS = {
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'by',
    'with', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have', 'has', 'had',
    'do', 'does', 'did', 'will', 'would', 'should', 'could', 'may', 'might', 'must',
    'can', 'that', 'this', 'it', 'as', 'from', 'up', 'about', 'out', 'if', 'so',
    'than', 'no', 'not', 'only', 'own', 'such', 'too', 'very', 'just'
}

_WORD_RE = re.compile(r'\b[a-z]+\b')


class Gallery:
    """Classe mínima de Gallery per retornar resultats a find_similar_images."""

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
        self._dim_buckets = defaultdict(list)
        self._graph = None
        self._neighbors = None
        self._matrix = None      
        self._prompt_ok = None   # màscara booleana: la imatge té prompt
        self._topk = {}
        self._preprocessed = False

    @staticmethod
    def _extract_words(text: str) -> set:
        if not text or text == "None":
            return set()
        return {w for w in _WORD_RE.findall(text.lower()) if w not in STOP_WORDS}

    def _register_id_mappings(self) -> None:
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
        self._dim_buckets.clear()
        use_np = np is not None

        for i, key in enumerate(self._keys):
            prompt_str = self._get_prompt_by_idx(i)
            self._prompts_cache[i] = prompt_str
            self._words_cache[i] = frozenset(self._extract_words(prompt_str))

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

            top_dims = heapq.nlargest(
                N_TOP_DIMS, range(len(norm_vec)), key=lambda d: abs(norm_vec[d])
            )
            for d in top_dims:
                sign = 1 if norm_vec[d] >= 0.0 else -1
                self._dim_buckets[(d, sign)].append(i)

        self._wlen = [len(w) for w in self._words_cache]

        if use_np:
            self._build_matrix()
            self._build_neighbors_numpy()
        else:
            self._build_neighbors()
        self._build_similarity_graph()
        self._preprocessed = True

    @staticmethod
    def cosine_similarity(vec_a, vec_b):
        if not vec_a or not vec_b:
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        norm_a = sum(a * a for a in vec_a) ** 0.5
        norm_b = sum(b * b for b in vec_b) ** 0.5
        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

    @staticmethod
    def _dot_normalized(v1, v2) -> float:
        return sum(a * b for a, b in zip(v1, v2))

    def _build_neighbors_numpy(self) -> None:
        if self._neighbors is not None:
            return

        n = len(self._keys)
        self._neighbors = [[] for _ in range(n)]
        self._topk = {}
        k_store = max(K_STORED, PRECOMPUTED_TOPK, K_GRAPH)

        valid = [i for i in range(n) if self._norm_img_vecs[i] is not None]
        if len(valid) < 2:
            return
        valid_arr = np.array(valid, dtype=np.int64)
        M = np.array([self._norm_img_vecs[i] for i in valid], dtype=np.float32)
        m = len(valid)
        k = min(k_store, m - 1)

        for start in range(0, m, CHUNK):
            end = min(start + CHUNK, m)
            S = M[start:end] @ M.T                      # (chunk, m)
            rows = np.arange(end - start)
            S[rows, np.arange(start, end)] = -np.inf    # excloure-se a si mateix
            part = np.argpartition(-S, k - 1, axis=1)[:, :k]
            for r in range(end - start):
                cols = part[r]
                sims = S[r, cols]
                order = np.argsort(-sims, kind="stable")
                i = valid[start + r]
                nbrs = [(float(sims[o]), int(valid_arr[cols[o]])) for o in order]
                self._neighbors[i] = nbrs
                self._topk[i] = [c for _, c in nbrs[:PRECOMPUTED_TOPK]]

    def _build_neighbors(self) -> None:
        if self._neighbors is not None:
            return

        n = len(self._keys)
        self._neighbors = [[] for _ in range(n)]
        self._topk = {}
        vecs = self._norm_img_vecs
        dot = self._dot_normalized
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
                ((dot(v_i, vecs[c]), c) for c in candidates if vecs[c] is not None),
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

        dot = self._dot_normalized
        vecs = self._norm_img_vecs
        scored = [
            (dot(q_vec, vecs[c_idx]), c_idx)
            for c_idx in candidates
            if vecs[c_idx] is not None
        ]
        top_k = heapq.nlargest(k, scored, key=lambda item: item[0])
        gallery.images = self._ids_from_indexes([idx for _, idx in top_k], use_image_id_format)
        return gallery

    # ------------------------------------------------------------------
    # Fase 3
    # ------------------------------------------------------------------
    def _build_matrix(self) -> None:
        """Matriu densa (float64) dels vectors normalitzats. Es construeix un sol
        cop al preprocés i es reutilitza a totes les consultes de la Fase 3."""
        n = len(self._keys)
        dim = next((len(v) for v in self._norm_img_vecs if v is not None), 0)
        if dim == 0:
            return
        M = np.zeros((n, dim), dtype=np.float64)
        for i, v in enumerate(self._norm_img_vecs):
            if v is not None and len(v) == dim:
                M[i] = v
        self._matrix = M
        self._prompt_ok = np.array(
            [bool(p) and p != "None" and self._norm_img_vecs[i] is not None
             for i, p in enumerate(self._prompts_cache)], dtype=bool)

    def _best_bridge(self, start_idx: int, goal_idx: int):
        """Node intermedi m que minimitza el cost del camí start -> m -> goal amb
        cost d'aresta (1 - sim): és a dir, el que maximitza sim(s,m) + sim(m,g).
        Equival a Dijkstra sobre el graf complet sense l'aresta directa; en
        proves amb parells de qualsevol similitud el camí òptim té sempre 3 nodes."""
        M = self._matrix
        score = M @ M[start_idx] + M @ M[goal_idx]
        score[~self._prompt_ok] = -np.inf
        score[start_idx] = -np.inf
        score[goal_idx] = -np.inf
        m = int(np.argmax(score))
        if not np.isfinite(score[m]):
            return None
        return m

    @staticmethod
    def _edge_cost(sim: float) -> float:
        if COST_MODE == "hops":
            return 1.0
        if COST_MODE == "squared":
            return (1.0 - sim) ** 2 + 1e-4
        if COST_MODE == "angular":
            return math.acos(max(-1.0, min(1.0, sim))) + 1e-6
        if COST_MODE == "inverse":
            return 1.0 / max(sim, 1e-6)
        return max(0.0, 1.0 - sim) + HOP_COST

    def _build_similarity_graph(self) -> None:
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
                if SYMMETRIC and (i not in edges[j] or cost < edges[j][i]):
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

    def _shortest_path(self, start_idx: int, goal_idx: int):
        """Dijkstra sobre el graf k-NN. La penalització per node es calcula
        un sol cop per consulta (abans es recalculava a cada aresta)."""
        INF = float("inf")
        dist = {start_idx: 0.0}
        prev = {}
        pq = [(0.0, start_idx)]
        graph = self._graph
        words = self._words_cache
        wlen = self._wlen
        endpoint_words = words[start_idx] | words[goal_idx]
        pen = {}  # penalització per node, memoitzada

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
        if self._matrix is not None and self._norm_img_vecs[start_idx] is not None \
                and self._norm_img_vecs[goal_idx] is not None:
            mid = self._best_bridge(start_idx, goal_idx)
            if mid is not None:
                path_indices = [start_idx, mid, goal_idx]
        if path_indices is None:
            path_indices = self._shortest_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = [start_idx, goal_idx]

        prompts = []
        for idx in path_indices:
            prompt = self._prompts_cache[idx]
            if prompt and prompt != "None":
                prompts.append(prompt)

        return prompts