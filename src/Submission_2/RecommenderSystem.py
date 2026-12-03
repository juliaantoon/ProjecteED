
# -*- coding: utf-8 -*-
"""
RecommenderSystem.py - Student Template for Image Recommendation System

This class implements the recommendation system for Phase 2 and Phase 3.
It uses CLIP embeddings to find similar images and generate transition paths.
"""

import json
import math
import re
import heapq
from collections import defaultdict
from datetime import datetime


# Paràmetres ajustables
K_GRAPH = 30
COST_MODE = "squared"
SYMMETRIC = True

N_TOP_DIMS = 12
N_CANDIDATES = 400
K_STORED = 18
PRECOMPUTED_TOPK = 10

# Penalitzacions de la Fase 3
DUP_WORD_PENALTY = 0.0
LEN_PENALTY = 0.1


STOP_WORDS = {
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for',
    'of', 'by', 'with', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would', 'should',
    'could', 'may', 'might', 'must', 'can', 'that', 'this', 'it', 'as',
    'from', 'up', 'about', 'out', 'if', 'so', 'than', 'no', 'not', 'only',
    'own', 'such', 'too', 'very', 'just'
}


class Gallery:
    """Classe mínima de Gallery per retornar resultats."""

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
        self._norm_text_vecs = []

        self._prompts_cache = []
        self._words_cache = []

        self._dim_buckets = defaultdict(list)
        self._text_dim_buckets = defaultdict(list)

        self._graph = None
        self._neighbors = None
        self._text_neighbors = None
        self._topk = {}

        self._preprocessed = False

    @staticmethod
    def _extract_words(text: str) -> set:
        """Extreu les paraules avaluades per scoring.py."""
        if not text or text == "None":
            return set()

        return {
            w for w in re.findall(r'\b[a-z]+\b', text.lower())
            if w not in STOP_WORDS
        }

    def _register_id_mappings(self) -> None:
        """Connecta els noms d'arxiu amb els UUIDs d'ImageID."""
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
        """Tradueix qualsevol identificador a índex intern."""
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
        """Preprocessa les dades i construeix les estructures internes."""
        if self._preprocessed:
            return

        self._keys = list(self.vectors.keys())
        self._key_to_idx = {
            k: i for i, k in enumerate(self._keys)
        }

        self._register_id_mappings()

        n = len(self._keys)

        if n == 0:
            self._preprocessed = True
            return

        self._norm_img_vecs = [None] * n
        self._norm_text_vecs = [None] * n

        self._prompts_cache = [""] * n
        self._words_cache = [set() for _ in range(n)]

        self._dim_buckets.clear()
        self._text_dim_buckets.clear()

        for i, key in enumerate(self._keys):
            prompt_str = self._get_prompt_by_idx(i)

            self._prompts_cache[i] = prompt_str
            self._words_cache[i] = self._extract_words(prompt_str)

            # Normalitzem els embeddings de text
            raw_text_vec = self.vectors[key].get("text_embedding")

            if raw_text_vec:
                norm = math.sqrt(sum(x * x for x in raw_text_vec))

                if norm > 0.0:
                    inv_norm = 1.0 / norm
                    text_vec = tuple(x * inv_norm for x in raw_text_vec)
                else:
                    text_vec = tuple(0.0 for _ in raw_text_vec)

                self._norm_text_vecs[i] = text_vec

                top_dims = heapq.nlargest(
                    N_TOP_DIMS,
                    range(len(text_vec)),
                    key=lambda d: abs(text_vec[d])
                )

                for d in top_dims:
                    sign = 1 if text_vec[d] >= 0.0 else -1
                    self._text_dim_buckets[(d, sign)].append(i)

            # Normalitzem els embeddings d'imatge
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
                N_TOP_DIMS,
                range(len(norm_vec)),
                key=lambda d: abs(norm_vec[d])
            )

            for d in top_dims:
                sign = 1 if norm_vec[d] >= 0.0 else -1
                self._dim_buckets[(d, sign)].append(i)

        # Veïns visuals per a Fase 2 i Fase 3
        self._build_neighbors()

        # Graf de transicions basat en embeddings visuals
        self._build_similarity_graph()

        self._preprocessed = True

    @staticmethod
    def cosine_similarity(vec_a, vec_b):
        """Calcula la similitud cosinus entre dos vectors."""
        if not vec_a or not vec_b:
            return 0.0

        dot = sum(a * b for a, b in zip(vec_a, vec_b))

        norm_a = sum(a * a for a in vec_a) ** 0.5
        norm_b = sum(b * b for b in vec_b) ** 0.5

        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

    @staticmethod
    def _dot_normalized(v1, v2) -> float:
        """Producte escalar directe per a vectors pre-normalitzats."""
        return sum(a * b for a, b in zip(v1, v2))

    def _build_neighbors(self) -> None:
        """Calcula els veïns visuals més similars de cada imatge."""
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

            top_dims = heapq.nlargest(
                N_TOP_DIMS,
                range(len(v_i)),
                key=lambda d: abs(v_i[d])
            )

            cand_counts = defaultdict(int)

            for d in top_dims:
                sign = 1 if v_i[d] >= 0.0 else -1

                for c in self._dim_buckets.get((d, sign), ()):
                    if c != i:
                        cand_counts[c] += 1

            if len(cand_counts) >= k_store:
                candidates = heapq.nlargest(
                    N_CANDIDATES,
                    cand_counts.keys(),
                    key=lambda c: cand_counts[c]
                )
            else:
                candidates = [
                    j for j in range(n) if j != i
                ]

            nbrs = heapq.nlargest(
                k_store,
                (
                    (dot(v_i, vecs[c]), c)
                    for c in candidates
                    if vecs[c] is not None
                ),
                key=lambda x: x[0]
            )

            self._neighbors[i] = nbrs
            self._topk[i] = [
                c for _, c in nbrs[:PRECOMPUTED_TOPK]
            ]

    def _ids_from_indexes(self, idx_list, use_image_id_format):
        """Converteix índexs interns en identificadors."""
        result_ids = []

        for idx in idx_list:
            if use_image_id_format and idx in self._idx_to_uuid:
                result_ids.append(self._idx_to_uuid[idx])
            else:
                result_ids.append(self._keys[idx])

        return result_ids

    def find_similar_images(self, query_uuid: str, k: int = 10) -> Gallery:
        """
        PHASE 2: Troba les k imatges més similars.
        """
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
            gallery.images = self._ids_from_indexes(
                pre[:k],
                use_image_id_format
            )
            return gallery

        top_q_dims = heapq.nlargest(
            14,
            range(len(q_vec)),
            key=lambda d: abs(q_vec[d])
        )

        candidate_counts = defaultdict(int)

        for d in top_q_dims:
            sign = 1 if q_vec[d] >= 0.0 else -1

            for cand_idx in self._dim_buckets.get((d, sign), ()):
                if cand_idx != q_idx:
                    candidate_counts[cand_idx] += 1

        if len(candidate_counts) >= k:
            candidates = heapq.nlargest(
                450,
                candidate_counts.keys(),
                key=lambda idx: candidate_counts[idx]
            )
        else:
            candidates = [
                i for i in range(len(self._keys))
                if i != q_idx
            ]

        dot = self._dot_normalized
        vecs = self._norm_img_vecs

        scored = [
            (dot(q_vec, vecs[c_idx]), c_idx)
            for c_idx in candidates
            if vecs[c_idx] is not None
        ]

        top_k = heapq.nlargest(
            k,
            scored,
            key=lambda item: item[0]
        )

        gallery.images = self._ids_from_indexes(
            [idx for _, idx in top_k],
            use_image_id_format
        )

        return gallery

    @staticmethod
    def _edge_cost(sim: float) -> float:
        """Calcula el cost de cada aresta."""
        if COST_MODE == "hops":
            return 1.0

        if COST_MODE == "squared":
            return (1.0 - sim) ** 2 + 1e-4

        if COST_MODE == "angular":
            return math.acos(max(-1.0, min(1.0, sim))) + 1e-6

        if COST_MODE == "inverse":
            return 1.0 / max(sim, 1e-6)

        return max(0.0, 1.0 - sim) + 0.65

    def _build_similarity_graph(self) -> None:
        """Construeix el graf k-NN utilitzant embeddings visuals."""
        if self._graph is not None:
            return

        n = len(self._keys)
        edges = [dict() for _ in range(n)]
        prompts = self._prompts_cache

        for i in range(n):
            # IMPORTANT: utilitzem els veïns visuals, no els textuals
            valid_nbrs = [
                (sim, j)
                for sim, j in self._neighbors[i]
                if sim > 0.0 and prompts[j]
            ]

            for sim, j in valid_nbrs[:K_GRAPH]:
                cost = self._edge_cost(sim)

                if j not in edges[i] or cost < edges[i][j]:
                    edges[i][j] = cost

                if SYMMETRIC:
                    if i not in edges[j] or cost < edges[j][i]:
                        edges[j][i] = cost

        self._graph = [
            list(e.items()) for e in edges
        ]

    def _get_prompt_by_idx(self, idx: int) -> str:
        """Obté el prompt original d'una imatge des d'ImageData."""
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
        """Cerca el camí de cost mínim amb Dijkstra."""
        dist = {start_idx: 0.0}
        prev = {}

        pq = [(0.0, start_idx)]
        graph = self._graph

        endpoint_words = (
            self._words_cache[start_idx]
            | self._words_cache[goal_idx]
        )

        while pq:
            d, u = heapq.heappop(pq)

            if u == goal_idx:
                break

            if d > dist.get(u, float("inf")):
                continue

            for v, w in graph[u]:
                extra = 0.0

                # Penalitzem paraules repetides dels extrems
                # i prompts massa llargs.
                if v != goal_idx:
                    words = self._words_cache[v]

                    extra += (
                        len(words & endpoint_words)
                        * DUP_WORD_PENALTY
                    )

                    extra += len(words) * LEN_PENALTY

                nd = d + w + extra

                if nd < dist.get(v, float("inf")):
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
        """
        PHASE 3: Troba un camí de prompts entre dues imatges.
        """
        if not self._preprocessed:
            self.preprocess()

        start_idx = self._resolve_to_idx(uuid_1)
        goal_idx = self._resolve_to_idx(uuid_2)

        if start_idx is None or goal_idx is None:
            return []

        if start_idx == goal_idx:
            p = self._prompts_cache[start_idx]
            return [p] if p else []

        path_indices = self._shortest_path(
            start_idx,
            goal_idx
        )

        if path_indices is None:
            path_indices = [start_idx, goal_idx]

        prompts = []

        for idx in path_indices:
            prompt = self._prompts_cache[idx]

            if prompt and prompt != "None":
                prompts.append(prompt)

        return prompts

