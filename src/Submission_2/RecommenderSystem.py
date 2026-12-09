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

import heapq
import json
import math
import os
import re
from datetime import datetime


STOP_WORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of",
    "by", "with", "is", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "do", "does", "did", "will", "would", "should", "could",
    "may", "might", "must", "can", "that", "this", "it", "as", "from", "up",
    "about", "out", "if", "so", "than", "no", "not", "only", "own", "such",
    "too", "very", "just"
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class Gallery:
    """Minimal result container: find_similar_images() must return an object
    with an `images` attribute holding the list of UUIDs (you can also use your
    own Gallery class, as long as it has `images`)."""

    def __init__(self):
        self.gallery_name = ""
        self.description = ""
        self.created_date = datetime.now().strftime("%Y-%m-%d")
        self.images = []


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
                         Format: {"vectors": {"uuid": {"image_embedding": [...], "text_embedding": [...] or None}, ...}}
            image_data: (Optional) ImageData instance from Phase 1 for metadata access
            image_id: (Optional) ImageID instance from Phase 1 for UUID mapping
        """
        # TODO: Load vectors from JSON file
        # Structure should be: self.vectors = {uuid: {image_embedding: [...], text_embedding: [...]}}
        self.vectors_path = vectors_path
        self.image_data = image_data
        self.image_id = image_id
        self.vectors = {}

        self._uuids = []
        self._uuid_to_idx = {}
        self._unit_vecs = []
        self._prompts_cache = {}
        self._tokens_cache = {}
        self._token_to_uuids = {}
        self._preprocessed = False

        self._load_vectors()

    def _build_filename_lookup(self):
        known_uuids = set()
        fn_to_uuid = {}

        images_dict = getattr(self.image_data, "_images", None) if self.image_data is not None else None
        if isinstance(images_dict, dict):
            for u in images_dict:
                u_str = str(u)
                known_uuids.add(u_str)
                if self.image_data is not None and hasattr(self.image_data, "get_filename"):
                    try:
                        fname = self.image_data.get_filename(u)
                        if fname:
                            f_str = str(fname)
                            fn_to_uuid.setdefault(f_str, u_str)
                            fn_to_uuid.setdefault(os.path.basename(f_str), u_str)
                    except Exception:
                        pass

        if self.image_id is not None:
            for attr in ("_id_to_filename", "_uuid_to_filename", "uuid_to_filename"):
                mapping = getattr(self.image_id, attr, None)
                if isinstance(mapping, dict):
                    for u, fname in mapping.items():
                        u_str = str(u)
                        known_uuids.add(u_str)
                        if fname:
                            f_str = str(fname)
                            fn_to_uuid.setdefault(f_str, u_str)
                            fn_to_uuid.setdefault(os.path.basename(f_str), u_str)

            for attr in ("_filename_to_id", "_filename_to_uuid", "filename_to_uuid"):
                mapping = getattr(self.image_id, attr, None)
                if isinstance(mapping, dict):
                    for fname, u in mapping.items():
                        if u is not None:
                            u_str = str(u)
                            known_uuids.add(u_str)
                            fn_to_uuid.setdefault(str(fname), u_str)
                            fn_to_uuid.setdefault(os.path.basename(str(fname)), u_str)

        return known_uuids, fn_to_uuid

    def _resolve_key_to_uuid(self, raw_key: str, known_uuids: set, filename_to_uuid: dict):
        if not known_uuids:
            return str(raw_key)

        key_str = str(raw_key)
        if key_str in known_uuids:
            return key_str

        if key_str in filename_to_uuid:
            return filename_to_uuid[key_str]

        base = os.path.basename(key_str)
        if base in filename_to_uuid:
            return filename_to_uuid[base]

        if self.image_id is not None:
            for method_name in ("get_uuid", "get_uuid_from_filename", "filename_to_uuid", "generate_uuid"):
                fn = getattr(self.image_id, method_name, None)
                if callable(fn):
                    try:
                        cand = fn(key_str) or fn(base)
                        if cand and str(cand) in known_uuids:
                            return str(cand)
                    except Exception:
                        pass

        return None

    def _load_vectors(self):
        if not self.vectors_path or not os.path.exists(self.vectors_path):
            self.vectors = {}
            return

        with open(self.vectors_path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        raw_vectors = raw.get("vectors", raw) if isinstance(raw, dict) else {}
        if not isinstance(raw_vectors, dict):
            self.vectors = {}
            return

        known_uuids, fn_to_uuid = self._build_filename_lookup()
        loaded = {}

        for raw_key, entry in raw_vectors.items():
            if not isinstance(entry, dict):
                continue
            uuid = self._resolve_key_to_uuid(raw_key, known_uuids, fn_to_uuid)
            if uuid is None:
                continue

            img_emb = entry.get("image_embedding")
            txt_emb = entry.get("text_embedding")

            if img_emb is not None and len(img_emb) > 0:
                loaded[uuid] = {
                    "image_embedding": img_emb,
                    "text_embedding": txt_emb if (txt_emb is not None and len(txt_emb) > 0) else None,
                }

        self.vectors = loaded

    @staticmethod
    def _normalize_vec(vec):
        if not vec:
            return (), 0.0
        norm_sq = 0.0
        for x in vec:
            norm_sq += x * x
        if norm_sq <= 0.0:
            return tuple(0.0 for _ in vec), 0.0
        norm = math.sqrt(norm_sq)
        inv = 1.0 / norm
        return tuple(x * inv for x in vec), norm

    def preprocess(self):
        """
        Preprocess and prepare data structures for efficient queries.

        This method is called once before running Phase 2/3 queries.
        Use it to build indexes or prepare other data structures
        that will speed up similarity computations.

        """
        # TODO: Implement preprocessing
        self._uuids = list(self.vectors.keys())
        self._uuid_to_idx = {u: idx for idx, u in enumerate(self._uuids)}
        self._unit_vecs = []
        self._prompts_cache.clear()
        self._tokens_cache.clear()
        self._token_to_uuids.clear()

        for u in self._uuids:
            entry = self.vectors[u]
            unit_v, _ = self._normalize_vec(entry["image_embedding"])
            self._unit_vecs.append(unit_v)

            prompt = self._get_prompt_for_uuid(u)
            if prompt:
                tokens = self._extract_meaningful_tokens(prompt)
                self._tokens_cache[u] = tokens
                for tok in tokens:
                    self._token_to_uuids.setdefault(tok, []).append(u)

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

        # Calculate dot product
        dot = sum(a * b for a, b in zip(vec_a, vec_b))

        # Calculate magnitudes (norms)
        norm_a = sum(a * a for a in vec_a) ** 0.5
        norm_b = sum(b * b for b in vec_b) ** 0.5

        # Return similarity (handle division by zero)
        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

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

        Example:
            system = RecommenderSystem("vectors.json")
            system.preprocess()
            gallery = system.find_similar_images("uuid_123", k=10)
            print(gallery.images)  # ['uuid_45', 'uuid_67', ..., 'uuid_99']

        Evaluation:
- Metric: Recall@100 (your top-10 vs ground truth top-100)
- Timing: Tested on 1,000 queries
- Scoring: 25 pts for precision + 15 pts for speed


        TODO: Implement this method
        """
        # TODO:
        # 1. Get query vector from self.vectors
        # 2. Calculate similarity to other images (use cosine_similarity)
        # 3. Sort by similarity (descending)
        # 4. Create and return Gallery with top-k images

        gallery = Gallery()
        gallery.images = []

        if k <= 0 or query_uuid not in self.vectors:
            return gallery

        if not self._preprocessed:
            self.preprocess()

        q_idx = self._uuid_to_idx.get(query_uuid)
        if q_idx is None:
            return gallery

        q_unit = self._unit_vecs[q_idx]
        if not q_unit:
            return gallery

        q_energy = 0.0
        for x in q_unit:
            q_energy += x * x
        if q_energy <= 0.0:
            return gallery

        heap = []
        uuids = self._uuids
        unit_vecs = self._unit_vecs

        for idx, cand_unit in enumerate(unit_vecs):
            if idx == q_idx or not cand_unit:
                continue

            sim = 0.0
            for a, b in zip(q_unit, cand_unit):
                sim += a * b

            if len(heap) < k:
                heapq.heappush(heap, (sim, uuids[idx]))
            elif sim > heap[0][0]:
                heapq.heapreplace(heap, (sim, uuids[idx]))

        heap.sort(key=lambda item: item[0], reverse=True)
        gallery.images = [u for _, u in heap]
        return gallery

    def _get_prompt_for_uuid(self, uuid: str) -> str:
        if uuid in self._prompts_cache:
            return self._prompts_cache[uuid]

        prompt = ""
        if self.image_data is not None:
            for method_name in ("get_prompt", "prompt"):
                fn = getattr(self.image_data, method_name, None)
                if callable(fn):
                    try:
                        val = fn(uuid)
                        if val is not None and str(val) != "None":
                            prompt = str(val).strip()
                            break
                    except Exception:
                        pass

            if not prompt:
                images_dict = getattr(self.image_data, "_images", None)
                if isinstance(images_dict, dict) and uuid in images_dict:
                    info = images_dict[uuid]
                    if isinstance(info, dict):
                        for key in ("Prompt", "prompt"):
                            if info.get(key):
                                prompt = str(info[key]).strip()
                                break

        self._prompts_cache[uuid] = prompt
        return prompt

    @staticmethod
    def _extract_meaningful_tokens(text: str):
        if not text:
            return set()
        return {
            tok for tok in _TOKEN_RE.findall(text.lower())
            if len(tok) > 1 and tok not in STOP_WORDS
        }

    def _jaccard_tokens(self, u_a: str, u_b: str) -> float:
        t_a = self._tokens_cache.get(u_a)
        t_b = self._tokens_cache.get(u_b)
        if not t_a or not t_b:
            return 0.0
        inter = len(t_a & t_b)
        if inter == 0:
            return 0.0
        union = len(t_a | t_b)
        return inter / union if union else 0.0

    def _image_sim(self, u_a: str, u_b: str) -> float:
        if u_a == u_b:
            return 1.0
        idx_a = self._uuid_to_idx.get(u_a)
        idx_b = self._uuid_to_idx.get(u_b)
        if idx_a is None or idx_b is None:
            return 0.0
        va = self._unit_vecs[idx_a]
        vb = self._unit_vecs[idx_b]
        if not va or not vb:
            return 0.0
        dot = 0.0
        for a, b in zip(va, vb):
            dot += a * b
        return dot

    def _select_candidate_nodes(self, uuid_1: str, uuid_2: str, max_candidates: int = 180):
        candidates = {uuid_1, uuid_2}

        for u in self.find_similar_images(uuid_1, k=30).images:
            candidates.add(u)
        for u in self.find_similar_images(uuid_2, k=30).images:
            candidates.add(u)

        idx_1 = self._uuid_to_idx.get(uuid_1)
        idx_2 = self._uuid_to_idx.get(uuid_2)
        if idx_1 is not None and idx_2 is not None:
            v1 = self._unit_vecs[idx_1]
            v2 = self._unit_vecs[idx_2]
            if v1 and v2 and len(v1) == len(v2):
                mid = [a + b for a, b in zip(v1, v2)]
                mid_unit, mid_norm = self._normalize_vec(mid)
                if mid_norm > 0.0:
                    scored_mid = []
                    for idx, cand_unit in enumerate(self._unit_vecs):
                        if not cand_unit:
                            continue
                        s = 0.0
                        for a, b in zip(mid_unit, cand_unit):
                            s += a * b
                        scored_mid.append((s, self._uuids[idx]))
                    scored_mid.sort(key=lambda x: x[0], reverse=True)
                    for _, u in scored_mid[:40]:
                        candidates.add(u)

        shared_counts = {}
        target_tokens = self._tokens_cache.get(uuid_1, set()) | self._tokens_cache.get(uuid_2, set())
        for tok in target_tokens:
            for u in self._token_to_uuids.get(tok, ()):
                if u not in candidates:
                    shared_counts[u] = shared_counts.get(u, 0) + 1

        if shared_counts:
            ranked_shared = sorted(shared_counts.items(), key=lambda x: x[1], reverse=True)
            for u, _ in ranked_shared[:50]:
                candidates.add(u)
                if len(candidates) >= max_candidates:
                    break

        return list(candidates)[:max_candidates]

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

        Example:
            prompts = system.find_transition_prompts(uuid_start, uuid_end)
            # Returns: [
            #   "a cat in the snow",          # uuid_start
            #   "an animal in the snow",      # intermediate
            #   "a creature in the snow",     # intermediate
            #   "a dragon in the snow",       # intermediate
            #   "a dragon by a mountain",     # uuid_end
            # ]

        Evaluation:
- Metric: Word overlap (how many words match ground truth)
- Timing: Tested on 3 transitions
- Scoring: 30 pts for quality + 10 pts for speed

        Algorithm overview:
1. Get prompts for both images (use image_data if available)
2. Extract meaningful words from prompts (stop word removal)
3. Build a graph where nodes are images and edges connect similar images
4. Return prompts along a path

        Key considerations:
- Path quality: Should gradually transition from uuid_1 to uuid_2
- Path length: Shorter paths are faster but may skip important intermediates

        TODO: Implement this method
        """
        # TODO:
        # 1. Validate that both UUIDs exist
        # 2. Get prompts using self.image_data if available
        # 3. Build set of images to explore
        # 4. Build similarity graph between candidates
        # 5. Find path 
        # 6. Extract and return prompts from path

        if not uuid_1 or not uuid_2:
            return []

        if not self._preprocessed:
            self.preprocess()

        prompt_1 = self._get_prompt_for_uuid(uuid_1)
        prompt_2 = self._get_prompt_for_uuid(uuid_2)

        if uuid_1 == uuid_2:
            return [prompt_1] if prompt_1 else []

        if uuid_1 not in self.vectors and uuid_2 not in self.vectors:
            return [p for p in (prompt_1, prompt_2) if p]

        nodes = self._select_candidate_nodes(uuid_1, uuid_2, max_candidates=180)
        if uuid_1 not in nodes:
            nodes.append(uuid_1)
        if uuid_2 not in nodes:
            nodes.append(uuid_2)

        adj = {u: [] for u in nodes}
        k_neighbors = 10
        for u in nodes:
            scored = []
            for v in nodes:
                if u == v:
                    continue
                img_s = self._image_sim(u, v)
                tok_s = self._jaccard_tokens(u, v)
                combined_sim = max(0.0, min(1.0, 0.65 * max(0.0, img_s) + 0.35 * tok_s))
                cost = (1.0 - combined_sim) ** 1.5 + 0.05
                scored.append((cost, v))
            scored.sort(key=lambda x: x[0])
            adj[u] = scored[:k_neighbors]

        dist = {uuid_1: 0.0}
        parent = {}
        pq = [(0.0, uuid_1)]

        while pq:
            d, curr = heapq.heappop(pq)
            if curr == uuid_2:
                break
            if d > dist.get(curr, float("inf")):
                continue
            for edge_cost, nxt in adj.get(curr, ()):
                nd = d + edge_cost
                if nd < dist.get(nxt, float("inf")):
                    dist[nxt] = nd
                    parent[nxt] = curr
                    heapq.heappush(pq, (nd, nxt))

        path_uuids = []
        if uuid_2 in dist:
            curr = uuid_2
            while curr in parent:
                path_uuids.append(curr)
                curr = parent[curr]
            path_uuids.append(uuid_1)
            path_uuids.reverse()
        else:
            path_uuids = [uuid_1, uuid_2]

        prompts = []
        for u in path_uuids:
            p = self._get_prompt_for_uuid(u)
            if p and (not prompts or prompts[-1] != p):
                prompts.append(p)

        if prompt_1 and (not prompts or prompts[0] != prompt_1):
            prompts.insert(0, prompt_1)
        if prompt_2 and (not prompts or prompts[-1] != prompt_2):
            prompts.append(prompt_2)

        return prompts