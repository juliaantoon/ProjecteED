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
K_GRAPH = 18            # Veïns per node al graf de transicions (Fase 3).
COST_MODE = "linear"    # Cost de l'aresta
SYMMETRIC = False       # Si és True, afegeix també l'aresta inversa al graf.
N_TOP_DIMS = 12         # Dimensions dominants indexades per vector.
N_CANDIDATES = 400      # Candidats per node durant el preprocés.
K_STORED = 18           # Veïns ordenats que es guarden per node (>= 10).
PRECOMPUTED_TOPK = 10   # Mida del top-k precalculat per a la Fase 2.

STOP_WORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "as", "is", "was", "are", "were", "be",
    "been", "being", "have", "has", "had", "do", "does", "did", "it",
    "its", "this", "that", "these", "those", "into", "over", "under"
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
        self._norm_txt_vecs = []
        self._prompts_cache = []
        self._keywords_cache = []
        self._dim_buckets = defaultdict(list)
        self._graph = None
        self._neighbors = None  # Veïns ordenats (similitud descendent) de cada node.
        self._topk = {}  # Top-k precalculat de cada node per a la Fase 2.
        self._preprocessed = False

    @staticmethod
    def _extract_keywords(text: str) -> set:
        """Extreu paraules clau significatives sense stop words."""
        if not text or text == "None":
            return set()
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        return {t for t in tokens if len(t) > 2 and t not in STOP_WORDS}

    @staticmethod
    def _normalize(raw_vec):
        """Normalitza un vector a norma L2 = 1.0."""
        if not raw_vec:
            return None
        norm = math.sqrt(sum(x * x for x in raw_vec))
        if norm > 0.0:
            inv_norm = 1.0 / norm
            return tuple(x * inv_norm for x in raw_vec)
        return None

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
        self._norm_txt_vecs = [None] * n
        self._prompts_cache = [""] * n
        self._keywords_cache = [set() for _ in range(n)]
        self._dim_buckets.clear()

        for i, key in enumerate(self._keys):
            entry = self.vectors[key]
            raw_vec = entry.get("image_embedding")

            # Pre-cachegem prompts i paraules clau per a la Fase 3
            prompt_str = self._get_prompt_by_idx(i)
            self._prompts_cache[i] = prompt_str
            self._keywords_cache[i] = self._extract_keywords(prompt_str)
            self._norm_txt_vecs[i] = self._normalize(entry.get("text_embedding"))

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

            # Indexem les dimensions dominants (+ i -) per evitar força bruta en Fase 2
            top_dims = heapq.nlargest(
                N_TOP_DIMS,
                range(len(norm_vec)),
                key=lambda d: abs(norm_vec[d])
            )
            for d in top_dims:
                sign = 1 if norm_vec[d] >= 0.0 else -1
                self._dim_buckets[(d, sign)].append(i)

        # Precalculem els veïns de cada imatge (Fase 2) i el graf de similitud k-NN (Fase 3)
        self._build_neighbors()
        self._build_similarity_graph()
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

    def _build_neighbors(self) -> None:
        """Calcula per a cada node els veïns més similars, ordenats de major a menor similitud."""
        if self._neighbors is not None:
            return

        n = len(self._keys)
        self._neighbors = [[] for _ in range(n)]
        self._topk = {}
        vecs = self._norm_img_vecs
        dot = self._dot_normalized
        k_store = max(K_STORED, PRECOMPUTED_TOPK)

        for i in range(n):
            v_i = vecs[i]
            if v_i is None:
                continue

            # Filtrar candidats prometedors mitjançant l'índex de coordenades dominants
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

            # Similitud exacta només sobre els candidats seleccionats
            nbrs = heapq.nlargest(
                k_store,
                ((dot(v_i, vecs[c]), c) for c in candidates if vecs[c] is not None),
                key=lambda x: x[0]
            )
            self._neighbors[i] = nbrs
            self._topk[i] = [c for _, c in nbrs[:PRECOMPUTED_TOPK]]

    def _ids_from_indexes(self, idx_list, use_image_id_format):
        """Converteix índexs interns en identificadors (UUID d'ImageID o nom d'arxiu)."""
        result_ids = []
        for idx in idx_list:
            if use_image_id_format and idx in self._idx_to_uuid:
                result_ids.append(self._idx_to_uuid[idx])
            else:
                result_ids.append(self._keys[idx])
        return result_ids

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

        use_image_id_format = (
            str(query_uuid) in self._uuid_to_idx
            and str(query_uuid) not in self._key_to_idx
        )

        # Camí ràpid: el top-k ja s'ha precalculat durant el preprocés
        pre = self._topk.get(q_idx)
        if pre is not None and k <= len(pre):
            gallery.images = self._ids_from_indexes(pre[:k], use_image_id_format)
            return gallery

        # Camí de reserva (k gran): filtrar candidats mitjançant l'índex de coordenades dominants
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

        gallery.images = self._ids_from_indexes([idx for _, idx in top_k], use_image_id_format)
        return gallery

    def _semantic_sim(self, idx_a: int, idx_b: int) -> float:
        """Similitud semàntica (text_embedding + image_embedding + overlap lèxic)."""
        dot = self._dot_normalized
        img_a = self._norm_img_vecs[idx_a]
        img_b = self._norm_img_vecs[idx_b]
        if img_a is None or img_b is None:
            return 0.0

        sim_img = dot(img_a, img_b)
        txt_a = self._norm_txt_vecs[idx_a]
        txt_b = self._norm_txt_vecs[idx_b]
        sim_txt = dot(txt_a, txt_b) if (txt_a is not None and txt_b is not None) else sim_img

        kw_a = self._keywords_cache[idx_a]
        kw_b = self._keywords_cache[idx_b]
        jaccard = (len(kw_a & kw_b) / len(kw_a | kw_b)) if (kw_a and kw_b) else 0.0

        return 0.35 * sim_img + 0.50 * sim_txt + 0.15 * jaccard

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
        # Penalització base (+0.22) per generar camins concisos (3-5 passos)
        return max(0.01, (1.0 - sim) + 0.22)

    def _build_similarity_graph(self) -> None:
        """Construeix un graf k-NN dispers per a la cerca de camins de transició."""
        if self._graph is not None:
            return

        n = len(self._keys)
        edges = [dict() for _ in range(n)]
        vecs = self._norm_img_vecs
        prompts = self._prompts_cache

        # Cada node es connecta amb els seus K_GRAPH veïns més similars amb prompt vàlid
        for i in range(n):
            v_i = vecs[i]
            if v_i is None:
                continue

            top_dims = heapq.nlargest(N_TOP_DIMS, range(len(v_i)), key=lambda d: abs(v_i[d]))
            cand_counts = defaultdict(int)
            for d in top_dims:
                sign = 1 if v_i[d] >= 0.0 else -1
                for c in self._dim_buckets.get((d, sign), ()):
                    # Només enllacem cap a imatges que tenen prompt real
                    if c != i and prompts[c]:
                        cand_counts[c] += 1

            candidates = heapq.nlargest(250, cand_counts.keys(), key=lambda c: cand_counts[c])
            if len(candidates) < K_GRAPH:
                candidates = [j for j in range(n) if j != i and prompts[j]]

            nbrs = heapq.nlargest(
                K_GRAPH,
                ((self._semantic_sim(i, c), c) for c in candidates),
                key=lambda x: x[0]
            )

            for sim, j in nbrs:
                if sim <= 0.0:
                    continue
                cost = self._edge_cost(sim)
                if j not in edges[i] or cost < edges[i][j]:
                    edges[i][j] = cost
                if SYMMETRIC and (i not in edges[j] or cost < edges[j][i]):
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
        """Cerca el camí més curt amb A* sobre el graf semàntic k-NN (llista d'índexs o None)."""
        dist = {start_idx: 0.0}
        prev = {}
        pq = [(0.0, 0.0, start_idx)]
        graph = self._graph
        target_kws = self._keywords_cache[start_idx] | self._keywords_cache[goal_idx]

        while pq:
            _, d, u = heapq.heappop(pq)

            if u == goal_idx:
                break

            if d > dist.get(u, float("inf")):
                continue

            # Permetem saltar directament al destí si ja som a prop semànticament
            if u != start_idx:
                sim_direct = self._semantic_sim(u, goal_idx)
                if sim_direct > 0.62:
                    direct_d = d + self._edge_cost(sim_direct)
                    if direct_d < dist.get(goal_idx, float("inf")):
                        dist[goal_idx] = direct_d
                        prev[goal_idx] = u
                        heapq.heappush(pq, (direct_d, direct_d, goal_idx))

            for v, w in graph[u]:
                bonus = 0.0
                if target_kws and v != goal_idx:
                    overlap = len(self._keywords_cache[v] & target_kws)
                    if overlap > 0:
                        bonus = min(0.10, 0.03 * overlap)

                nd = d + max(0.02, w - bonus)
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = u
                    h = max(0.0, 1.0 - self._semantic_sim(v, goal_idx))
                    heapq.heappush(pq, (nd + h, nd, v))

        if goal_idx not in dist:
            return None

        # Reconstrueix el camí des del destí fins a l'origen
        path = [goal_idx]
        while path[-1] != start_idx:
            path.append(prev[path[-1]])
        path.reverse()
        return path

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
            p = self._prompts_cache[start_idx]
            return [p] if p else []

        # Cerca del camí més curt sobre el graf de veïns propers
        path_indices = self._shortest_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = [start_idx, goal_idx]

        prompts = []
        for idx in path_indices:
            prompt = self._prompts_cache[idx]
            if prompt and prompt != "None":
                prompts.append(prompt)

        return prompts