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
import heapq
from collections import defaultdict
from datetime import datetime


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

    Attributes:
        vectors_path: Path to the JSON file containing CLIP vectors
    """

    def __init__(self, vectors_path: str, image_data=None, image_id=None):
        """
        Initialize the recommender system by loading CLIP vectors.

        Args:
            vectors_path: Path to JSON file with CLIP embeddings
                         Format: {"uuid": {"image_embedding": [...], "text_embedding": [...]}, ...}
            image_data: (Optional) ImageData instance from Phase 1 for metadata access
            image_id: (Optional) ImageID instance from Phase 1 for UUID mapping
        """
        self.vectors_path = vectors_path
        self.image_data = image_data
        self.image_id = image_id

        with open(vectors_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)

        self.vectors = raw_data["vectors"] if "vectors" in raw_data else raw_data

        # Estructures internes d'optimització 
        self._keys = []
        self._key_to_idx = {}
        self._uuid_to_idx = {}
        self._idx_to_uuid = {}
        self._norm_img_vecs = []
        self._dim_buckets = defaultdict(list)
        self._graph = None
        self._preprocessed = False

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
        """
        Preprocess and prepare data structures for efficient queries.

        This method is called once before running Phase 2/3 queries.
        Use it to build indexes or prepare other data structures
        that will speed up similarity computations.
        """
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
        self._dim_buckets.clear()

        for i, key in enumerate(self._keys):
            raw_vec = self.vectors[key].get("image_embedding")
            if not raw_vec:
                continue

            # Normalitzem cada vector a norma L2 = 1.0 per accelerar el producte escalar
            norm = math.sqrt(sum(x * x for x in raw_vec))
            if norm > 0.0:
                inv_norm = 1.0 / norm
                norm_vec = tuple(x * inv_norm for x in raw_vec)
            else:
                norm_vec = tuple(0.0 for _ in raw_vec)

            self._norm_img_vecs[i] = norm_vec

            # Indexem les 12 dimensions dominants (+ i -) per evitar força bruta en Fase 2
            top_dims = heapq.nlargest(
                12,
                range(len(norm_vec)),
                key=lambda d: abs(norm_vec[d])
            )
            for d in top_dims:
                sign = 1 if norm_vec[d] >= 0.0 else -1
                self._dim_buckets[(d, sign)].append(i)

        # Preconstruïm el graf de similitud k-NN per a la Fase 3
        self._build_similarity_graph(k_neighbors=18)
        self._preprocessed = True

    @staticmethod
    def cosine_similarity(vec_a, vec_b):
        """
        Compute cosine similarity between two vectors.

        Cosine similarity measures the angle between vectors:
        - 1.0 = identical direction (very similar)
        - 0.0 = perpendicular (not related)
        - -1.0 = opposite direction (very different)

        Args:
            vec_a: First vector (list of floats)
            vec_b: Second vector (list of floats)

        Returns:
            float: Cosine similarity score between -1.0 and 1.0

        Formula:
            similarity = (a · b) / (||a|| * ||b||)
            where · is dot product and ||a|| is the magnitude (norm) of vector a

        Implementation tips:
        - Handle edge cases: empty vectors, zero norms
        """
        if not vec_a or not vec_b:
            return 0.0

        # Calcular dot producto
        dot = sum(a * b for a, b in zip(vec_a, vec_b))

        # calcular magnituds 
        norm_a = sum(a * a for a in vec_a) ** 0.5
        norm_b = sum(b * b for b in vec_b) ** 0.5

        # return sumikaridad
        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

    @staticmethod
    def _dot_normalized(v1, v2) -> float:
        """Producte escalar directe per a vectors pre-normalitzats."""
        return sum(a * b for a, b in zip(v1, v2))

    def find_similar_images(self, query_uuid: str, k: int = 10) -> Gallery:
        """
        Find k most similar images to a query image.

        PHASE 2: This is the main evaluation method for Phase 2.

        Args:
            query_uuid: UUID of the query image
            k: Number of similar images to return (default 10)

        Returns:
            Gallery object with images field containing top-k similar UUIDs
            ordered from most to least similar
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

        # Filtrar candidats prometedors mitjançant l'índex de coordenades dominants
        top_q_dims = heapq.nlargest(14, range(len(q_vec)), key=lambda d: abs(q_vec[d]))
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
            candidates = [i for i in range(len(self._keys)) if i != q_idx]

        #  Similitud exacta només sobre els candidats seleccionats
        dot = self._dot_normalized
        vecs = self._norm_img_vecs
        scored = [
            (dot(q_vec, vecs[c_idx]), c_idx)
            for c_idx in candidates
            if vecs[c_idx] is not None
        ]

        #  Top-k ordenat de major a menor similitud
        top_k = heapq.nlargest(k, scored, key=lambda item: item[0])

        use_image_id_format = (
            str(query_uuid) in self._uuid_to_idx
            and str(query_uuid) not in self._key_to_idx
        )
        result_ids = []
        for _, idx in top_k:
            if use_image_id_format and idx in self._idx_to_uuid:
                result_ids.append(self._idx_to_uuid[idx])
            else:
                result_ids.append(self._keys[idx])

        gallery.images = result_ids
        return gallery

    def _build_similarity_graph(self, k_neighbors: int = 18) -> None:
        """Construeix un graf k-NN dispers per a la cerca de camins de transició."""
        if self._graph is not None:
            return

        n = len(self._keys)
        self._graph = [[] for _ in range(n)]
        vecs = self._norm_img_vecs
        dot = self._dot_normalized

        for i in range(n):
            v_i = vecs[i]
            if v_i is None:
                continue

            top_dims = heapq.nlargest(12, range(len(v_i)), key=lambda d: abs(v_i[d]))
            cand_counts = defaultdict(int)
            for d in top_dims:
                sign = 1 if v_i[d] >= 0.0 else -1
                for c in self._dim_buckets.get((d, sign), ()):
                    if c != i:
                        cand_counts[c] += 1

            candidates = heapq.nlargest(250, cand_counts.keys(), key=lambda c: cand_counts[c])
            if len(candidates) < k_neighbors:
                candidates = [j for j in range(n) if j != i]

            nbrs = heapq.nlargest(
                k_neighbors,
                ((dot(v_i, vecs[c]), c) for c in candidates if vecs[c] is not None),
                key=lambda x: x[0]
            )

            for sim, nbr_idx in nbrs:
                if sim > 0.0:
                    cost = (1.0 - sim) ** 2 + 1e-4
                    self._graph[i].append((nbr_idx, cost))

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

    def find_transition_prompts(self, uuid_1: str, uuid_2: str) -> list:
        """
        Find a transition path of prompts connecting two images.

        PHASE 3: This is the main evaluation method for Phase 3.

        Args:
            uuid_1: Starting image UUID
            uuid_2: Destination image UUID

        Returns:
            List of prompts describing the visual transition from uuid_1 to uuid_2
            First element should be prompt of uuid_1, last should be prompt of uuid_2
            Length of list represents number of transition steps
        """
        if not self._preprocessed:
            self.preprocess()

        start_idx = self._resolve_to_idx(uuid_1)
        goal_idx = self._resolve_to_idx(uuid_2)

        if start_idx is None or goal_idx is None:
            return []

        if start_idx == goal_idx:
            p = self._get_prompt_by_idx(start_idx)
            return [p] if p else []

        if self._graph is None:
            self._build_similarity_graph(k_neighbors=18)

        goal_vec = self._norm_img_vecs[goal_idx]
        vecs = self._norm_img_vecs
        dot = self._dot_normalized

        # Cerca amb A* sobre el graf de veïns propers
        pq = [(0.0, 0.0, start_idx)]
        best_g = {start_idx: 0.0}
        came_from = {}

        while pq:
            _, g_cost, curr = heapq.heappop(pq)

            if curr == goal_idx:
                break

            if g_cost > best_g.get(curr, float("inf")):
                continue

            for nxt, edge_cost in self._graph[curr]:
                new_g = g_cost + edge_cost
                if new_g < best_g.get(nxt, float("inf")):
                    best_g[nxt] = new_g
                    came_from[nxt] = curr
                    sim_goal = dot(vecs[nxt], goal_vec) if (vecs[nxt] and goal_vec) else 0.0
                    h_cost = max(0.0, (1.0 - sim_goal) ** 2)
                    heapq.heappush(pq, (new_g + h_cost, new_g, nxt))

        if goal_idx not in came_from:
            path_indices = [start_idx, goal_idx]
        else:
            path_indices = []
            curr = goal_idx
            while curr is not None:
                path_indices.append(curr)
                curr = came_from.get(curr)
            path_indices.reverse()

        prompts = []
        for idx in path_indices:
            prompt = self._get_prompt_by_idx(idx)
            if prompt and prompt != "None":
                prompts.append(prompt)

        return prompts