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
K_GRAPH = 18  # Veïns màxims per node al graf de similitud
COST_MODE = "linear"  # Mode de càlcul del cost de les arestes
HOP_COST = 0.65  # Cost fix afegit per cada salt al graf
DUP_PENALTY = 0.40  # Penalització per paraules repetides als extrems
LEN_PENALTY = 0.025  # Penalització per longitud del prompt intermedi
SYMMETRIC = True  # Si True, el graf és no dirigit (doble sentit)
P3_MODE = "thresh"  # Estratègia principal Fase 3 ("thresh" o "repro")
TAU = 0.679  # Llindar mínim de similitud en mode "thresh"
THRESH_COST = "lin"  # Funció de cost per a arestes en mode "thresh"
N_SIDE = 150  # Màxim de veïns a explorar per cada extrem a _thresh_path
N_MID = 3  # Nombre de nodes intermedis en camins alternatius
FALLBACK_MODE = "chain"  # Pla B: "chain" (encadenar) o "interp" (interpolar)
W_TXT = 0.0  # Pes de la similitud de text (0.0 = només imatge)
N_MID_CANDIDATES = 600  # Candidats preseleccionats amb buckets
W_MIN = 1.0  # Pes del mínim de similituds (evita salts desequilibrats)
W_SUM = 0.1  # Pes de la suma de similituds en _best_between
REPRO_K = 10  # Veïns per node al graf alternatiu (_repro_graph)
REPRO_SYM = True  # Si True, el graf alternatiu és simètric
REPRO_COST = "linear"  # Funció de cost al graf alternatiu

N_TOP_DIMS = 12  # Dimensions dominants usades per indexar als buckets
N_CANDIDATES = 400  # Màxim de candidats preseleccionats per veïnatge
K_STORED = 18  # Nombre de veïns desats a self._neighbors
PRECOMPUTED_TOPK = 10  # Top-k precalculat per resoldre ràpid k <= 10

STOP_WORDS = {  # Paraules buides en anglès que s'ignoren en comparar text
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of',
    'by', 'with', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have',
    'has', 'had', 'do', 'does', 'did', 'will', 'would', 'should', 'could',
    'may', 'might', 'must', 'can', 'that', 'this', 'it', 'as', 'from', 'up',
    'about', 'out', 'if', 'so', 'than', 'no', 'not', 'only', 'own', 'such',
    'too', 'very', 'just'
}

_WORD_RE = re.compile(r'\b[a-z]+\b')  # Regex per extreure paraules alfabètiques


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

        self._keys = []  # Llista ordenada de claus d'imatges
        self._key_to_idx = {}  # Tradueix clau (nom fitxer) -> índex numèric
        self._uuid_to_idx = {}  # Tradueix UUID -> índex numèric
        self._idx_to_uuid = {}  # Tradueix índex numèric -> UUID
        self._norm_img_vecs = []  # Vectors d'imatge normalitzats (norma = 1)
        self._norm_txt_vecs = []  # Vectors de text normalitzats (norma = 1)
        self._prompts_cache = []  # Caché amb el prompt de cada imatge
        self._words_cache = []  # Caché amb el conjunt de paraules netes
        self._wlen = []  # Longitud en paraules de cada prompt
        self._dim_buckets = defaultdict(list)  # Índex ràpid per dimensió+signe
        self._graph = None  # Graf principal de similitud
        self._repro_graph = None  # Graf alternatiu per a _repro_path
        self._neighbors = None  # Llista de veïns ordenats per similitud
        self._topk = {}  # Top-k precalculat per resoldre ràpid Fase 2
        self._preprocessed = False  # Flag per evitar preprocessar dos cops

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
                    inv_tn = 1.0 / tn  # Normalitzem el vector de text
                    self._norm_txt_vecs[i] = tuple(x * inv_tn for x in raw_txt)

            raw_vec = self.vectors[key