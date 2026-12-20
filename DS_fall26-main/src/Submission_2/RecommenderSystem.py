# -*- coding: utf-8 -*-
"""
RecommenderSystem.py - Student Template for Image Recommendation System

This class implements the recommendation system for Phase 2 and Phase 3 of the
project.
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
import re
from collections import defaultdict
from datetime import datetime
from operator import mul

# Paràmetres de configuració
K_GRAPH = 18
COST_MODE = "linear"
HOP_COST = 0.65
DUP_PENALTY = 0.40
LEN_PENALTY = 0.025
SYMMETRIC = True
P3_MODE = "thresh"
TAU = 0.679
THRESH_COST = "lin"
N_SIDE = 150
N_MID = 3
FALLBACK_MODE = "chain"
W_TXT = 0.0
N_MID_CANDIDATES = 600
W_MIN = 1.0
W_SUM = 0.1
REPRO_K = 10
REPRO_SYM = True
REPRO_COST = "linear"

N_TOP_DIMS = 12
N_CANDIDATES = 400
K_STORED = 18
PRECOMPUTED_TOPK = 10

STOP_WORDS = {
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of',
    'by', 'with', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have',
    'has', 'had', 'do', 'does', 'did', 'will', 'would', 'should', 'could',
    'may', 'might', 'must', 'can', 'that', 'this', 'it', 'as', 'from', 'up',
    'about', 'out', 'if', 'so', 'than', 'no', 'not', 'only', 'own', 'such',
    'too', 'very', 'just'
}

_WORD_RE = re.compile(r'\b[a-z]+\b')


class Gallery:
    """Minimal result container: find_similar_images() must return an object
    with an `images` attribute holding the list of UUIDs (you can also use your
    own Gallery class, as long as it has `images`)."""

    def __init__(self, images=None):
        self.gallery_name = ""
        self.description = ""
        self.created_date = datetime.now().strftime("%Y-%m-%d")
        self.images = list(images) if images is not None else []

    def __len__(self):
        """Retorna el nombre d'imatges de la galeria."""
        return len(self.images)

    def __str__(self):
        """Retorna una representació en text de la galeria."""
        return f"Gallery(imatges={len(self.images)})"


class RecommenderSystem:
    """
    Recommender system for finding similar images and generating transition
    paths.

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
        self.vectors_path = vectors_path
        self.image_data = image_data
        self.image_id = image_id

        with open(vectors_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)

        self.vectors = (
            raw_data["vectors"] if "vectors" in raw_data else raw_data
        )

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
        self._repro_graph = None
        self._neighbors = None
        self._topk = {}
        self._preprocessed = False

    @staticmethod
    def _extract_words(text: str) -> set:
        """Extreu les paraules útils d'un text eliminant les stop words."""
        if not text or text == "None":
            return set()
        return {
            w for w in _WORD_RE.findall(text.lower()) if w not in STOP_WORDS
        }

    @staticmethod
    def _top_dims_signed(vec, n_dims=N_TOP_DIMS):
        """Retorna les n dimensions amb més pes i el seu signe (+1 o -1)."""
        indexed = [
            (abs(val), idx, 1 if val >= 0.0 else -1)
            for idx, val in enumerate(vec)
        ]
        return [(idx, sign) for _, idx, sign in heapq.nlargest(n_dims, indexed)]

    def _register_id_mappings(self):
        """Crea el diccionari d'equivalències entre nom de fitxer i UUID."""
        if self.image_id is None:
            return
        file_to_uuid = getattr(self.image_id, "_file_to_uuid", {})
        for file_path, uid in file_to_uuid.items():
            base_name = file_path.replace("\\", "/").split("/")[-1]
            if base_name.lower().endswith(".png"):
                stem = base_name[:-4]
            else:
                stem = base_name
            idx = self._key_to_idx.get(stem)
            if idx is not None:
                uid_str = str(uid)
                self._uuid_to_idx[uid_str] = idx
                self._idx_to_uuid[idx] = uid_str

    def _resolve_to_idx(self, identifier: str):
        """Converteix un nom de fitxer o UUID al seu índex intern."""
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
        dot = sum(map(mul, vec_a, vec_b))
        norm_a = math.sqrt(sum(map(mul, vec_a, vec_a)))
        norm_b = math.sqrt(sum(map(mul, vec_b, vec_b)))
        if norm_a and norm_b:
            return dot / (norm_a * norm_b)
        return 0.0

    @staticmethod
    def _dot_normalized(v1, v2):
        """Calcula el producte escalar de dos vectors ja normalitzats."""
        return sum(map(mul, v1, v2))

    def _build_neighbors(self):
        """Precalcula els veïns més similars de cada imatge amb buckets."""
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
                candidates = heapq.nlargest(
                    N_CANDIDATES,
                    cand_counts.keys(),
                    key=cand_counts.__getitem__,
                )
            else:
                candidates = [j for j in range(n) if j != i]

            nbrs = heapq.nlargest(
                k_store,
                (
                    (dot_fn(v_i, vecs[c]), c)
                    for c in candidates
                    if vecs[c] is not None
                ),
                key=lambda x: x[0],
            )
            self._neighbors[i] = nbrs
            self._topk[i] = [c for _, c in nbrs[:PRECOMPUTED_TOPK]]

    def _ids_from_indexes(self, idx_list, use_image_id_format):
        """Converteix una llista d'índexs a UUID o nom de fitxer."""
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

        candidate_counts = defaultdict(int)
        for d, sign in self._top_dims_signed(q_vec, 14):
            for cand_idx in self._dim_buckets.get((d, sign), ()):
                if cand_idx != q_idx:
                    candidate_counts[cand_idx] += 1

        if len(candidate_counts) >= k:
            candidates = heapq.nlargest(
                450, candidate_counts.keys(), key=candidate_counts.__getitem__
            )
        else:
            candidates = [i for i in range(len(self._keys)) if i != q_idx]

        vecs = self._norm_img_vecs
        dot_fn = self._dot_normalized
        scored = [
            (dot_fn(q_vec, vecs[c_idx]), c_idx)
            for c_idx in candidates
            if vecs[c_idx] is not None
        ]
        top_k = heapq.nlargest(k, scored, key=lambda item: item[0])
        gallery.images = self._ids_from_indexes(
            [idx for _, idx in top_k], use_image_id_format
        )
        return gallery

    @staticmethod
    def _edge_cost(sim: float):
        """Calcula el cost d'una aresta a partir de la similitud."""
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
        """Construeix el graf de similitud usant els K_GRAPH veïns."""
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
                if SYMMETRIC:
                    if i not in edges[j] or cost < edges[j][i]:
                        edges[j][i] = cost

        self._graph = [list(e.items()) for e in edges]

    def _get_prompt_by_idx(self, idx: int) -> str:
        """Obté el prompt d'una imatge provant UUID, clau i nom de fitxer."""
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
        """Troba el camí més curt (Dijkstra) penalitzant paraules repetides."""
        inf = float("inf")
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
            if d > dist.get(u, inf):
                continue

            for v, w in graph[u]:
                if v == goal_idx:
                    nd = d + w
                else:
                    p = pen.get(v)
                    if p is None:
                        p = (
                            len(words[v] & endpoint_words)
                            - DUP_PENALTY
                            + wlen[v] * LEN_PENALTY
                        )
                        pen[v] = p
                    nd = d + w + p

                if nd < dist.get(v, inf):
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
        """Cerca el millor camí de dos salts (amb un sol node intermedi)."""
        ga = dict(self._graph[a])
        gb = dict(self._graph[b])
        ends = self._words_cache[a] | self._words_cache[b]
        best = None
        for m, wa in ga.items():
            wb = gb.get(m)
            if wb is None or m == a or m == b:
                continue
            p = (
                len(self._words_cache[m] & ends)
                - DUP_PENALTY
                + self._wlen[m] * LEN_PENALTY
            )
            c = wa + wb + p
            if best is None or c < best[0]:
                best = (c, m)
        return [a, best[1], b] if best else None

    def _mid_candidates(self, a, b):
        """Preselecciona candidats intermedis amb els buckets."""
        va, vb = self._norm_img_vecs[a], self._norm_img_vecs[b]
        v_mid = [x + y for x, y in zip(va, vb)]
        counts = defaultdict(int)
        for vec, n_dims in ((v_mid, 48), (va, 14), (vb, 14)):
            for key in self._top_dims_signed(vec, n_dims):
                for c in self._dim_buckets.get(key, ()):
                    counts[c] += 1
        return heapq.nlargest(N_MID_CANDIDATES, counts, key=counts.__getitem__)

    def _best_between(self, a, b, used):
        """Troba la millor imatge intermèdia no utilitzada entre a i b."""
        vecs = self._norm_img_vecs
        txts = self._norm_txt_vecs
        prompts = self._prompts_cache
        dot_fn = self._dot_normalized
        va, vb = vecs[a], vecs[b]
        ta, tb = txts[a], txts[b]

        # Si la preselecció no dóna cap resultat, es recorren totes
        for candidates in (self._mid_candidates(a, b), range(len(vecs))):
            best = None
            for m in candidates:
                vm = vecs[m]
                if vm is None or not prompts[m] or prompts[m] in used:
                    continue
                sa = dot_fn(va, vm)
                sb = dot_fn(vb, vm)
                if W_TXT and ta and tb and txts[m]:
                    sa += W_TXT * dot_fn(ta, txts[m])
                    sb += W_TXT * dot_fn(tb, txts[m])
                s = W_MIN * (sa if sa < sb else sb) + W_SUM * (sa + sb)
                if best is None or s > best[0]:
                    best = (s, m)
            if best is not None:
                return best[1]
        return None

    def _interp_path(self, a, b):
        """Genera N_MID imatges intermèdies interpolant origen i destí."""
        vecs = self._norm_img_vecs
        prompts = self._prompts_cache
        va, vb = vecs[a], vecs[b]
        dot_fn = self._dot_normalized
        used = {prompts[a], prompts[b]}
        path = [a]
        for k in range(1, N_MID + 1):
            t = k / (N_MID + 1.0)
            target = [(1.0 - t) * x + t * y for x, y in zip(va, vb)]
            norm = math.sqrt(sum(map(mul, target, target)))
            if norm > 0.0:
                target = [x / norm for x in target]
            best = None
            for m in range(len(vecs)):
                vm = vecs[m]
                if vm is None or not prompts[m] or prompts[m] in used:
                    continue
                sc = dot_fn(target, vm)
                if best is None or sc > best[0]:
                    best = (sc, m)
            if best is None:
                break
            path.append(best[1])
            used.add(prompts[best[1]])
        path.append(b)
        return path if len(path) > 2 else None

    def _mid_path(self, a, b):
        """Construeix un camí alternatiu encadenant punts intermedis."""
        if self._norm_img_vecs[a] is None or self._norm_img_vecs[b] is None:
            return None
        if FALLBACK_MODE == "interp":
            return self._interp_path(a, b)
        used = {self._prompts_cache[a], self._prompts_cache[b]}
        mid = self._best_between(a, b, used)
        if mid is None:
            return None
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

    def _thresh_path(self, a, b, tau):
        """Cerca el camí més barat de 2 a 4 nodes amb similitud >= tau."""
        vecs = self._norm_img_vecs
        prompts = self._prompts_cache
        va, vb = vecs[a], vecs[b]
        if va is None or vb is None:
            return None
        dot_fn = self._dot_normalized
        best = None  # (cost, camí)

        def edge_cost(sim):
            if THRESH_COST == "log":
                return -math.log(min(sim, 0.999999))
            return 1.0 - sim

        sab = dot_fn(va, vb)
        if sab >= tau:
            best = (edge_cost(sab), [a, b])

        side_a, side_b = [], []
        best2 = None
        for m in range(len(vecs)):
            vm = vecs[m]
            if vm is None or not prompts[m] or m == a or m == b:
                continue
            x = dot_fn(va, vm)
            y = dot_fn(vb, vm)
            if x >= tau:
                side_a.append((x, m))
            if y >= tau:
                side_b.append((y, m))
                if x >= tau:
                    c2 = edge_cost(x) + edge_cost(y)
                    if best2 is None or c2 < best2[0]:
                        best2 = (c2, m)
        if best2 is not None:
            if best is None or best2[0] < best[0]:
                best = (best2[0], [a, best2[1], b])

        side_a = heapq.nlargest(N_SIDE, side_a)
        side_b = heapq.nlargest(N_SIDE, side_b)
        for x, i in side_a:
            vi = vecs[i]
            for y, j in side_b:
                if i == j:
                    continue
                z = dot_fn(vi, vecs[j])
                if z >= tau:
                    cost = edge_cost(x) + edge_cost(z) + edge_cost(y)
                    if best is None or cost < best[0]:
                        best = (cost, [a, i, j, b])
        return best[1] if best else None

    def _build_repro_graph(self):
        """Construeix el graf alternatiu amb REPRO_K veïns i REPRO_COST."""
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
        """Aplica Dijkstra sobre el graf alternatiu per trobar el camí."""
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

        path_indices = None
        if P3_MODE == "thresh":
            path_indices = self._thresh_path(start_idx, goal_idx, TAU)
        if path_indices is None and P3_MODE == "repro":
            path_indices = self._repro_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = self._mid_path(start_idx, goal_idx)
        if path_indices is None:
            path_indices = (
                self._two_hop_path(start_idx, goal_idx)
                or self._shortest_path(start_idx, goal_idx)
            )
        if path_indices is None:
            path_indices = [start_idx, goal_idx]

        prompts = []
        for idx in path_indices:
            prompt = self._prompts_cache[idx]
            if prompt and prompt != "None":
                prompts.append(prompt)

        return prompts