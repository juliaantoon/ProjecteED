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

from collections import deque
import heapq
import json
import math
import re

from Gallery import Gallery

try:
    import numpy as np
except ImportError:
    np = None


_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "as", "is", "are", "was", "were", "be",
    "been", "being", "it", "its", "this", "that", "these", "those", "into",
    "over", "under", "above", "below", "up", "down", "out", "off", "no",
    "not", "so", "very", "just", "than", "then", "there", "here", "all",
    "some", "any", "each", "every", "both", "few", "more", "most", "other",
    "such", "only", "own", "same", "can", "will", "would", "could", "should",
    "has", "have", "had", "do", "does", "did", "what", "which", "who",
    "whom", "when", "where", "why", "how", "about", "after", "before",
    "between", "through", "during", "without", "again", "once",
}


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
        self.vectors = {}

        self._uuids = []
        self._uuid_to_idx = {}
        self._norm_img_vecs = {}
        self._norm_txt_vecs = {}
        self._prompt_tokens = {}
        self._attempted_metadata_load = set()
        self._preprocessed = False

        self._np_img_matrix = None
        self._np_img_uuids = []
        self._np_uuid_to_row = {}

        if vectors_path:
            with open(vectors_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if (
                    "vectors" in data
                    and isinstance(data["vectors"], dict)
                    and len(data) <= 3
                ):
                    self.vectors = data["vectors"]
                else:
                    self.vectors = data
            elif isinstance(data, list):
                parsed = {}
                for item in data:
                    if isinstance(item, dict):
                        uid = item.get("uuid") or item.get("id")
                        if uid is not None:
                            parsed[str(uid)] = item
                self.vectors = parsed

    @staticmethod
    def _extract_img_vec(entry):
        if not isinstance(entry, dict):
            return None
        for key in ("image_embedding", "img_embedding", "image_vector", "embedding", "vector"):
            val = entry.get(key)
            if isinstance(val, list) and len(val) > 0:
                return val
        return None

    @staticmethod
    def _extract_txt_vec(entry):
        if not isinstance(entry, dict):
            return None
        for key in ("text_embedding", "txt_embedding", "text_vector"):
            val = entry.get(key)
            if isinstance(val, list) and len(val) > 0:
                return val
        return None

    @staticmethod
    def _normalize_vector(vec):
        if not vec:
            return None
        norm_sq = sum(x * x for x in vec)
        if norm_sq <= 0.0:
            return None
        inv_norm = 1.0 / math.sqrt(norm_sq)
        return [x * inv_norm for x in vec]

    @staticmethod
    def _dot(vec_a, vec_b):
        return sum(a * b for a, b in zip(vec_a, vec_b))

    def preprocess(self):
        """
        Preprocess and prepare data structures for efficient queries.

        This method is called once before running Phase 2/3 queries.
        Use it to build indexes or prepare other data structures
        that will speed up similarity computations.
        """
        self._uuids = list(self.vectors.keys())
        self._uuid_to_idx = {u: idx for idx, u in enumerate(self._uuids)}
        self._norm_img_vecs = {}
        self._norm_txt_vecs = {}
        self._prompt_tokens = {}
        self._attempted_metadata_load = set()

        for uuid, entry in self.vectors.items():
            if not isinstance(entry, dict):
                continue
            img_emb = self._extract_img_vec(entry)
            txt_emb = self._extract_txt_vec(entry)

            norm_img = self._normalize_vector(img_emb)
            if norm_img is not None:
                self._norm_img_vecs[uuid] = norm_img

            norm_txt = self._normalize_vector(txt_emb)
            if norm_txt is not None:
                self._norm_txt_vecs[uuid] = norm_txt

            prompt = self._get_prompt(uuid)
            if prompt:
                self._prompt_tokens[uuid] = self._extract_keywords(prompt)

        if np is not None and self._norm_img_vecs:
            self._np_img_uuids = list(self._norm_img_vecs.keys())
            self._np_uuid_to_row = {u: idx for idx, u in enumerate(self._np_img_uuids)}
            self._np_img_matrix = np.asarray(
                [self._norm_img_vecs[u] for u in self._np_img_uuids],
                dtype=np.float32,
            )
        else:
            self._np_img_matrix = None
            self._np_img_uuids = []
            self._np_uuid_to_row = {}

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

        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        norm_a = sum(a * a for a in vec_a) ** 0.5
        norm_b = sum(b * b for b in vec_b) ** 0.5

        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

    def _get_image_vector(self, uuid: str, normalized: bool = False):
        if normalized and uuid in self._norm_img_vecs:
            return self._norm_img_vecs[uuid]
        entry = self.vectors.get(uuid)
        vec = self._extract_img_vec(entry)
        if not vec:
            return None
        return self._normalize_vector(vec) if normalized else vec

    def _get_text_vector(self, uuid: str, normalized: bool = False):
        if normalized and uuid in self._norm_txt_vecs:
            return self._norm_txt_vecs[uuid]
        entry = self.vectors.get(uuid)
        vec = self._extract_txt_vec(entry)
        if not vec:
            return None
        return self._normalize_vector(vec) if normalized else vec

    def _resolve_uuid(self, identifier: str) -> str:
        if not identifier:
            return ""
        s_id = str(identifier)
        if s_id in self.vectors:
            return s_id
        if self.image_id is not None:
            get_uuid_fn = getattr(self.image_id, "get_uuid", None)
            if callable(get_uuid_fn):
                mapped = get_uuid_fn(s_id)
                if mapped and str(mapped) in self.vectors:
                    return str(mapped)
        return s_id

    def _get_prompt(self, uuid: str) -> str:
        resolved = self._resolve_uuid(uuid)
        if self.image_data is not None:
            get_prompt_fn = getattr(self.image_data, "get_prompt", None)
            if callable(get_prompt_fn):
                prompt = get_prompt_fn(resolved)
                if (
                    prompt is None
                    and resolved not in self._attempted_metadata_load
                    and hasattr(self.image_data, "load_metadata")
                ):
                    self._attempted_metadata_load.add(resolved)
                    try:
                        self.image_data.load_metadata(resolved)
                        prompt = get_prompt_fn(resolved)
                    except Exception:
                        prompt = None
                if prompt and str(prompt).strip() and str(prompt) != "None":
                    return str(prompt).strip()
        entry = self.vectors.get(resolved)
        if isinstance(entry, dict):
            for key in ("prompt", "text", "caption"):
                val = entry.get(key)
                if val and str(val).strip() and str(val) != "None":
                    return str(val).strip()
        return ""

    @staticmethod
    def _extract_keywords(prompt: str) -> set:
        if not prompt:
            return set()
        tokens = re.findall(r"[a-zA-Z0-9_]+", prompt.lower())
        return {t for t in tokens if len(t) > 1 and t not in _STOPWORDS}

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
        """
        gallery = Gallery()
        resolved_uuid = self._resolve_uuid(query_uuid)
        if k <= 0 or resolved_uuid not in self.vectors:
            gallery.images = []
            return gallery

        if (
            self._preprocessed
            and self._np_img_matrix is not None
            and resolved_uuid in self._np_uuid_to_row
        ):
            q_idx = self._np_uuid_to_row[resolved_uuid]
            q_vec = self._np_img_matrix[q_idx]
            sims = self._np_img_matrix @ q_vec
            sims[q_idx] = -2.0

            n_items = len(sims)
            if k >= n_items:
                order = np.argsort(-sims)
            else:
                top_unsorted = np.argpartition(-sims, k)[:k]
                order = top_unsorted[np.argsort(-sims[top_unsorted])]

            gallery.images = [self._np_img_uuids[int(i)] for i in order]
            return gallery

        query_vec = self._get_image_vector(resolved_uuid, normalized=self._preprocessed)
        if query_vec is None:
            gallery.images = []
            return gallery

        if self._preprocessed:
            scored = [
                (self._dot(query_vec, cand_vec), cand_uuid)
                for cand_uuid, cand_vec in self._norm_img_vecs.items()
                if cand_uuid != resolved_uuid
            ]
        else:
            scored = []
            for cand_uuid, entry in self.vectors.items():
                if cand_uuid == resolved_uuid:
                    continue
                cand_vec = self._extract_img_vec(entry)
                if not cand_vec:
                    continue
                scored.append((self.cosine_similarity(query_vec, cand_vec), cand_uuid))

        top_k = heapq.nlargest(k, scored, key=lambda item: item[0])
        gallery.images = [uuid for _, uuid in top_k]
        return gallery

    def _pair_similarity(self, u: str, v: str) -> float:
        img_u = self._get_image_vector(u, normalized=self._preprocessed)
        img_v = self._get_image_vector(v, normalized=self._preprocessed)
        if img_u is None or img_v is None:
            return 0.0

        img_sim = (
            self._dot(img_u, img_v)
            if self._preprocessed
            else self.cosine_similarity(img_u, img_v)
        )

        txt_u = self._get_text_vector(u, normalized=self._preprocessed)
        txt_v = self._get_text_vector(v, normalized=self._preprocessed)
        if txt_u is not None and txt_v is not None:
            txt_sim = (
                self._dot(txt_u, txt_v)
                if self._preprocessed
                else self.cosine_similarity(txt_u, txt_v)
            )
            sim = 0.75 * img_sim + 0.25 * txt_sim
        else:
            sim = img_sim

        kw_u = self._prompt_tokens.get(u)
        kw_v = self._prompt_tokens.get(v)
        if kw_u and kw_v:
            inter = len(kw_u & kw_v)
            union = len(kw_u | kw_v)
            if union > 0:
                sim += 0.1 * (inter / union)

        return min(1.0, sim)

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
- Timing: Tested on ~10 transitions
- Scoring: 30 pts for quality + 10 pts for speed

        Algorithm overview:
1. Get prompts for both images (use image_data if available)
2. Extract meaningful words from prompts (stop word removal)
3. Build a graph where nodes are images and edges connect similar images
4. Return prompts along a path

        Key considerations:
- Path quality: Should gradually transition from uuid_1 to uuid_2
- Path length: Shorter paths are faster but may skip important intermediates
        """
        try:
            u1 = self._resolve_uuid(uuid_1)
            u2 = self._resolve_uuid(uuid_2)

            if not u1 or not u2:
                return []

            if u1 == u2:
                p = self._get_prompt(u1)
                return [p] if p else []

            prompt_1 = self._get_prompt(u1)
            prompt_2 = self._get_prompt(u2)

            if u1 not in self.vectors or u2 not in self.vectors:
                fallback = []
                if prompt_1:
                    fallback.append(prompt_1)
                if prompt_2 and prompt_2 != prompt_1:
                    fallback.append(prompt_2)
                return fallback

            if (
                self._get_image_vector(u1, normalized=self._preprocessed) is None
                or self._get_image_vector(u2, normalized=self._preprocessed) is None
            ):
                fallback = []
                if prompt_1:
                    fallback.append(prompt_1)
                if prompt_2 and prompt_2 != prompt_1:
                    fallback.append(prompt_2)
                return fallback

            kw_1 = self._prompt_tokens.get(u1) or self._extract_keywords(prompt_1)
            kw_2 = self._prompt_tokens.get(u2) or self._extract_keywords(prompt_2)
            target_keywords = kw_1 | kw_2

            neighbors_1 = set(self.find_similar_images(u1, k=25).images)
            neighbors_2 = set(self.find_similar_images(u2, k=25).images)

            ranked_kw_candidates = []
            if target_keywords and self._prompt_tokens:
                for u, tokens in self._prompt_tokens.items():
                    if u != u1 and u != u2:
                        overlap = len(tokens & target_keywords)
                        if overlap > 0:
                            ranked_kw_candidates.append((overlap, u))
                ranked_kw_candidates.sort(key=lambda item: item[0], reverse=True)

            keyword_candidates = [u for _, u in ranked_kw_candidates[:60]]
            candidates = list({u1, u2} | neighbors_1 | neighbors_2 | set(keyword_candidates))

            sim_cache = {}

            def get_sim(a: str, b: str) -> float:
                key = (a, b) if a <= b else (b, a)
                if key not in sim_cache:
                    sim_cache[key] = self._pair_similarity(a, b)
                return sim_cache[key]

            adj = {u: [] for u in candidates}
            m_neighbors = 10

            for i, u in enumerate(candidates):
                sims = []
                for j, v in enumerate(candidates):
                    if i == j:
                        continue
                    sims.append((get_sim(u, v), v))
                sims.sort(key=lambda x: x[0], reverse=True)
                for s, v in sims[:m_neighbors]:
                    cost = max(0.01, 1.0 - s)
                    adj[u].append((v, cost))

            if all(v != u2 for v, _ in adj[u1]):
                direct_sim = get_sim(u1, u2)
                adj[u1].append((u2, max(0.01, 1.0 - direct_sim)))

            dist = {u1: 0.0}
            parent = {}
            pq = [(0.0, u1)]

            while pq:
                d, curr = heapq.heappop(pq)
                if curr == u2:
                    break
                if d > dist.get(curr, float("inf")):
                    continue
                for nxt, w in adj.get(curr, ()):
                    nd = d + w
                    if nd < dist.get(nxt, float("inf")):
                        dist[nxt] = nd
                        parent[nxt] = curr
                        heapq.heappush(pq, (nd, nxt))

            path = []
            if u2 in dist:
                curr = u2
                while curr in parent:
                    path.append(curr)
                    curr = parent[curr]
                path.append(u1)
                path.reverse()
            else:
                visited = {u1}
                q = deque([(u1, [u1])])
                while q:
                    curr, p = q.popleft()
                    if curr == u2:
                        path = p
                        break
                    for nxt, _ in adj.get(curr, ()):
                        if nxt not in visited:
                            visited.add(nxt)
                            q.append((nxt, p + [nxt]))
                if not path:
                    path = [u1, u2]

            prompts = []
            for u in path:
                p = self._get_prompt(u)
                if p and (not prompts or prompts[-1] != p):
                    prompts.append(p)

            if not prompts:
                if prompt_1:
                    prompts.append(prompt_1)
                if prompt_2 and prompt_2 != prompt_1:
                    prompts.append(prompt_2)

            return prompts
        except Exception:
            p1 = self._get_prompt(uuid_1)
            p2 = self._get_prompt(uuid_2)
            out = []
            if p1:
                out.append(p1)
            if p2 and p2 != p1:
                out.append(p2)
            return out