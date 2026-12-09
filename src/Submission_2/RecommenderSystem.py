import json
import os
import uuid
import heapq
import random
from array import array
from math import sqrt
from operator import mul
from datetime import datetime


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

    PROJ_DIMS = 48
    RERANK = 150
    P3_NODES = 3
    P3_ALPHA = 0.5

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
        self.vectors = {}
        self._ready = False

    @staticmethod
    def _unit(v):
        n = sqrt(sum(x * x for x in v)) or 1.0
        return array('f', [x / n for x in v])

    def _candidates(self, key):
        base = os.path.basename(key)
        stem = os.path.splitext(base)[0]
        names = [key, base, stem, stem + ".png"]
        out = list(names)
        gen = getattr(self.image_id, "generate_uuid", None) if self.image_id is not None else None
        if gen:
            for n in names:
                try:
                    r = gen(n)
                    if r:
                        out.append(r)
                except Exception:
                    pass
        for n in names:
            out.append(uuid.uuid5(uuid.NAMESPACE_URL, n))
        return [str(c) for c in out]

    def preprocess(self):
        """
        Preprocess and prepare data structures for efficient queries.

        This method is called once before running Phase 2/3 queries.
        Use it to build indexes or prepare other data structures
        that will speed up similarity computations.

        """
        if self._ready:
            return
        with open(self.vectors_path, "r", encoding="utf-8") as f:
            raw = json.load(f)["vectors"]
        keymap = {str(k): k for k in self.image_data._images}
        fn2u = {}
        for ks, k in keymap.items():
            try:
                fn = self.image_data.get_filename(k)
            except Exception:
                fn = None
            if fn:
                fn2u[os.path.splitext(os.path.basename(str(fn)))[0]] = ks
        ids, img, txt = [], [], []
        seen = set()
        for key, d in raw.items():
            u = None
            if key in keymap:
                u = key
            else:
                stem = os.path.splitext(os.path.basename(key))[0]
                if stem in fn2u:
                    u = fn2u[stem]
                else:
                    for c in self._candidates(key):
                        if c in keymap:
                            u = c
                            break
            if u is None or u in seen:
                continue
            seen.add(u)
            ids.append(u)
            img.append(self._unit(d["image_embedding"]))
            t = d.get("text_embedding")
            txt.append(self._unit(t) if t else None)
        del raw
        self.keymap = keymap
        self.ids = ids
        self.img = img
        self.txt = txt
        self.pos = {u: i for i, u in enumerate(ids)}
        self.vectors = {u: {"image_embedding": img[i], "text_embedding": txt[i]} for i, u in enumerate(ids)}
        self.prompts = [str(self.image_data.get_prompt(keymap[u]) or "") for u in ids]
        dim = len(img[0])
        rng = random.Random(12345)
        proj = [[rng.gauss(0, 1) for _ in range(dim)] for _ in range(self.PROJ_DIMS)]
        self.low = [array('f', [sum(map(mul, row, v)) for row in proj]) for v in img]
        self._ready = True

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
        """
        gallery = Gallery()
        if not self._ready:
            self.preprocess()
        qi = self.pos.get(str(query_uuid))
        if qi is None:
            return gallery
        ql = self.low[qi]
        sc = [sum(map(mul, ql, v)) for v in self.low]
        cand = heapq.nlargest(self.RERANK + 1, range(len(sc)), key=sc.__getitem__)
        qv = self.img[qi]
        scored = [(sum(map(mul, qv, self.img[i])), i) for i in cand if i != qi]
        scored.sort(reverse=True)
        gallery.images = [self.ids[i] for _, i in scored[:k]]
        return gallery

    def _scores(self, ia, ib, t):
        al = self.P3_ALPHA
        lerp = lambda x, y: self._unit([(1 - t) * p + t * q for p, q in zip(x, y)])
        timg = lerp(self.img[ia], self.img[ib])
        sc = [sum(map(mul, timg, v)) for v in self.img]
        ta, tb = self.txt[ia], self.txt[ib]
        if al < 1.0 and ta is not None and tb is not None:
            ttxt = lerp(ta, tb)
            for i, v in enumerate(self.txt):
                if v is not None:
                    sc[i] = al * sc[i] + (1 - al) * sum(map(mul, ttxt, v))
        return sc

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
        """
        fallback = []
        try:
            if not self._ready:
                self.preprocess()
            k1 = self.keymap.get(str(uuid_1), uuid_1)
            k2 = self.keymap.get(str(uuid_2), uuid_2)
            p1 = str(self.image_data.get_prompt(k1))
            p2 = str(self.image_data.get_prompt(k2))
            fallback = [p1, p2]
            ia, ib = self.pos[str(uuid_1)], self.pos[str(uuid_2)]
            n = max(2, self.P3_NODES)
            used, used_prompts, path = {ia, ib}, {p1, p2}, [p1]
            for k in range(1, n - 1):
                sc = self._scores(ia, ib, k / (n - 1))
                for i in heapq.nlargest(50, range(len(sc)), key=sc.__getitem__):
                    p = self.prompts[i]
                    if i not in used and p not in used_prompts:
                        used.add(i)
                        used_prompts.add(p)
                        path.append(p)
                        break
            path.append(p2)
            return path
        except Exception:
            return fallback