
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
from datetime import datetime

# Paràmetres ajustables (Fase 2 i Fase 3)
K_GRAPH = 18
COST_MODE = "linear"
SYMMETRIC = True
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


class Gallery:
    """Classe mínima de Gallery per retornar resultats a find_similar_images."""

    def __init__(self, images=None):
        self.images = list(images) if images is not None else []

    def __len__(self):
        return len(self.images)

    def __str__(self):
        return f"Gallery(imatges={len(self.images)})"


class RecommenderSystem:
    """
    Recommender system for finding similar images and generating transition paths.
    """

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
        self._dim_buckets = defaultdict(list)
        self._graph = None
        self._neighbors = None
        self._topk = {}
        self._preprocessed = False

    @staticmethod
    def _extract_words(text: str) -> set:
        """Extreu les paraules avaluades per scoring.py (sense stop words)."""
        if not text or text == "None":
            return set()
        return {
            w for w in re.findall(r'\b[a-z]+\b', text.lower())
            if w not in STOP_WORDS
        }

    def _register_id_mappings(self) -> None:
        """Connecta els noms d'arxiu de clip_vectors.json amb els UUIDs d'ImageID."""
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
        """Tradueix qualsevol identificador (nom sense .png o UUID) a índex intern."""
        if identifier is None:
            return None
        s = str(identifier)
        if s in self._key_to_idx:
            return self._key_to_idx[s]
        if s in self._uuid_to_idx:
            return self._uuid_to_idx[s]
        if s.lower().endswith(".png") and s[:-4] in self._key_to_idx:
            return self._key_to_idx[s[:-4]]
        return None

    def preprocess(self):
        """Preprocess and prepare data structures for efficient queries."""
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
        self._words_cache = [set() for _ in range(n)]
        self._dim_buckets.clear()

        for i, key in enumerate(self._keys):
            prompt_str = self._get_prompt_by_idx(i)
            self._prompts_cache[i] = prompt_str
            self._words_cache[i] = self._extract_words(prompt_str)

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

        self._build_neighbors()
        self._build_similarity_graph()
        self._preprocessed = True

    @staticmethod
    def cosine_similarity(vec_a, vec_b):
        """Calcula la similitud coseno entre dos vectors."""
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
        """Calcula per a cada node els veïns més similars."""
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
                candidates = [j for j in range(n) if j != i]

            nbrs = heapq.nlargest(
                k_store,
                ((dot(v_i, vecs[c]), c)
                 for c in candidates if vecs[c] is not None),
                key=lambda x: x[0]
            )

            self._neighbors[i] = nbrs
            self._topk[i] = [c for _, c in nbrs[:PRECOMPUTED_TOPK]]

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
        """Find k most similar images to a query image."""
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
                pre[:k], use_image_id_format
            )
            return gallery

        top_q_dims = heapq.nlargest(
            14, range(len(q_vec)), key=lambda d: abs(q_vec[d])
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
                i for i in range(len(self._keys)) if i != q_idx
            ]

        dot = self._dot_normalized
        vecs = self._norm_img_vecs

        scored = [
            (dot(q_vec, vecs[c_idx]), c_idx)
            for c_idx in candidates
            if vecs[c_idx] is not None
        ]

        top_k = heapq.nlargest(k, scored, key=lambda item: item[0])

        gallery.images = self._ids_from_indexes(
            [idx for _, idx in top_k], use_image_id_format
        )
        return gallery

    @staticmethod
    def _edge_cost(sim: float) -> float:
        """Cost d'una aresta del graf segons COST_MODE."""
        if COST_MODE == "hops":
            return 1.0
        if COST_MODE == "squared":
            return (1.0 - sim) ** 2 + 1e-4
        if COST_MODE == "angular":
            return math.acos(max(-1.0, min(1.0, sim))) + 1e-6
        if COST_MODE == "inverse":
            return 1.0 / max(sim, 1e-6)
        return max(0.0, 1.0 - sim) + 0.35

    def _build_similarity_graph(self) -> None:
        """Construeix un graf k-NN dispers per a la cerca de camins."""
        if self._graph is not None:
            return

        n = len(self._keys)
        edges = [dict() for _ in range(n)]
        prompts = self._prompts_cache

        for i in range(n):
            valid_nbrs = [
                (sim, j)
                for sim, j in self._neighbors[i]
                if sim > 0.0 and prompts[j]
            ]

            for sim, j in valid_nbrs[:K_GRAPH]:
                cost = self._edge_cost(sim)

                if j not in edges[i] or cost < edges[i][j]:
                    edges[i][j] = cost

                if SYMMETRIC and (
                    i not in edges[j] or cost < edges[j][i]
                ):
                    edges[j][i] = cost

        self._graph = [list(e.items()) for e in edges]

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
        """
        Busca un camí de transició amb un node intermedi.
        Si no troba cap node compartit, utilitza Dijkstra.
        """
        graph = self._graph
        words_start = self._words_cache[start_idx]
        words_goal = self._words_cache[goal_idx]

        start_neighbors = {
            idx: sim
            for sim, idx in self._neighbors[start_idx]
        }

        goal_neighbors = {
            idx: sim
            for sim, idx in self._neighbors[goal_idx]
        }

        candidates = set(start_neighbors) & set(goal_neighbors)
        candidates.discard(start_idx)
        candidates.discard(goal_idx)

        best_node = None
        best_score = float("-inf")

        for idx in candidates:
            sim_start = start_neighbors[idx]
            sim_goal = goal_neighbors[idx]

            score = (
                0.5 * min(sim_start, sim_goal)
                + 0.5 * (sim_start + sim_goal) / 2.0
            )

            words = self._words_cache[idx]
            duplicated = len(words & (words_start | words_goal))
            score -= 0.005 * duplicated

            if score > best_score:
                best_score = score
                best_node = idx

        if best_node is not None:
            return [start_idx, best_node, goal_idx]

        # Dijkstra com a alternativa si no hi ha node intermedi compartit.
        dist = {start_idx: 0.0}
        prev = {}
        pq = [(0.0, start_idx)]

        while pq:
            d, u = heapq.heappop(pq)

            if d > dist.get(u, float("inf")):
                continue

            if u == goal_idx:
                break

            for v, weight in graph[u]:
                penalty = 0.0

                if v != goal_idx:
                    duplicated = len(
                        self._words_cache[v] & (words_start | words_goal)
                    )
                    penalty = duplicated * 0.005

                new_dist = d + weight + penalty

                if new_dist < dist.get(v, float("inf")):
                    dist[v] = new_dist
                    prev[v] = u
                    heapq.heappush(pq, (new_dist, v))

        if goal_idx not in dist:
            return None

        path = [goal_idx]

        while path[-1] != start_idx:
            path.append(prev[path[-1]])

        path.reverse()
        return path

    def find_transition_prompts(self, uuid_1: str, uuid_2: str) -> list:
        """Find a transition path of prompts connecting two images."""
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
                prompts.append(prompt)

        return prompts
