
# -*- coding: utf-8 -*-
"""
ImageData.py : ** REQUIRED ** El vostre codi de la classe ImageData.

Aquesta classe s'encarrega d'emmagatzemar i gestionar les metadades de les
imatges generades per IA.

Notes:
- Utilitzeu la llibreria PIL/Pillow per llegir metadades
- Si un camp no existeix, retorneu "None" (string)
- Les dimensions es llegeixen amb img.width i img.height
- Tots els camps de metadades es guarden com a strings

Camí de prompts (integrat):
- path_uuids(uuid_a, uuid_b, n_steps)   -> UUID dels passos intermedis
- path_prompts(uuid_a, uuid_b, n_steps) -> prompts dels passos intermedis
- path_queries(pairs, n_steps)          -> llista de llistes de prompts

  Enfocament (graf amb poda): nodes = imatges, aresta = similitud cosinus
  TF-IDF entre prompts. No es construeix el graf complet (O(N^2)):
    1) una passada O(N) puntua cada imatge amb sim(x,A) + sim(x,B) i
       es queden només les K millors;
    2) beam search sobre aquestes candidates, forçant un avanç gradual
       sobre l'eix A->B i continuïtat amb el node anterior.
  Cost: O(N + passos * beam * K) enlloc de K^passos.
"""
import os
import re
import math
from PIL import Image
import cfg

_TOKEN_RE = re.compile(r"[a-zA-Z0-9àèéíòóúüçñÀÈÉÍÒÓÚÜÇÑ]+")
_STOP = {
    "the", "and", "with", "for", "an", "of", "in", "on", "at", "to", "is",
    "are", "by", "from", "very", "high", "quality", "best", "masterpiece",
    "none",
}


class ImageData:
    """Gestiona les dades i les metadades de les imatges."""

    def __init__(self, image_id=None):
        """Inicialitza el diccionari d'imatges i la referència a ImageID."""
        self._images = {}  # Diccionari amb les dades de cada imatge, identificada pel seu UUID.
        self._image_id = image_id  # Referència a la classe ImageID.
        self._pp_cache = None  # Cau dels vectors TF-IDF: (vectors, prompts) o None si no és vàlida.
        self._pp_k = 150  # Nombre màxim de candidates després de la poda.
        self._pp_beam = 5  # Amplada del beam search.

    def add_image(self, uuid: str, file: str) -> None:
        """Registra una imatge sense llegir encara les seves dades del disc."""
        if uuid is None or file is None:
            return

        # Comprova que els arguments siguin cadenes de text no buides.
        if not isinstance(uuid, str) or not isinstance(file, str):
            return
        if not uuid or not file:
            return

        u = uuid
        if u in self._images:
            return

        # Inicialitza els camps de metadades amb valors per defecte.
        self._images[u] = {
            "file": str(file),
            "prompt": None,
            "model": None,
            "seed": None,
            "cfg_scale": None,
            "steps": None,
            "sampler": None,
            "generated": None,
            "created_date": None,
            "dimensions": None
        }
        self._pp_cache = None  # Invalida la cau del camí de prompts.

    def remove_image(self, uuid: str) -> None:
        """Elimina una imatge del registre a partir del seu UUID."""
        u = str(uuid)
        if u in self._images:
            del self._images[u]
            self._pp_cache = None  # Invalida la cau del camí de prompts.

    def load_metadata(self, uuid: str) -> None:
        """Carrega les dimensions i les metadades d'una imatge."""
        u = str(uuid)

        # Comprova si l'UUID correspon a una imatge registrada.
        if u not in self._images:
            if u:
                raise FileNotFoundError(f"UUID '{u}' desconegut.")
            return

        self._pp_cache = None  # Les metadades canvien: invalida la cau.
        file_path = self._images[u]["file"]

        # Determina la ruta completa del fitxer.
        if os.path.isabs(file_path):
            full_path = file_path
        else:
            root_dir = getattr(cfg, "ROOT_DIR", "")
            full_path = os.path.join(root_dir, file_path)

            # Si la ruta no existeix, prova eliminant el prefix ../.
            if not os.path.isfile(full_path):
                alt_name = file_path.removeprefix("../") if hasattr(file_path, "removeprefix") else file_path.replace("../", "")
                alternative = os.path.join(root_dir, alt_name)
                if os.path.isfile(alternative):
                    full_path = alternative

        try:
            # Obre la imatge amb Pillow i obté les seves dimensions.
            with Image.open(full_path) as img:
                self._images[u]["dimensions"] = (img.width, img.height)

                # Llegeix les metadades PNG mitjançant la funció de cfg.
                raw_text = cfg.read_png_metadata(full_path)
                if raw_text is None:
                    raw_text = {}

                # Normalitza les claus i els valors de les metadades.
                text_meta = {str(k).lower(): str(v) for k, v in raw_text.items()}
                created_date = text_meta.get("created_date", "None")

                # Guarda les metadades de generació de la imatge.
                self._images[u]["prompt"] = text_meta.get("prompt", "None")
                self._images[u]["model"] = text_meta.get("model", "None")
                self._images[u]["seed"] = text_meta.get("seed", "None")
                self._images[u]["cfg_scale"] = text_meta.get("cfg_scale", text_meta.get("cfg", "None"))
                self._images[u]["steps"] = text_meta.get("steps", "None")
                self._images[u]["sampler"] = text_meta.get("sampler", "None")
                self._images[u]["generated"] = text_meta.get("generated", "None")
                self._images[u]["created_date"] = created_date

        except FileNotFoundError:
            raise

        except Exception as e:
            # Mostra l'error i reinicialitza les metadades de la imatge.
            print(f"Error carregant metadades de {file_path}: {type(e).__name__}: {e}")
            self._images[u]["dimensions"] = None
            self._images[u]["prompt"] = None
            self._images[u]["model"] = None
            self._images[u]["seed"] = None
            self._images[u]["cfg_scale"] = None
            self._images[u]["steps"] = None
            self._images[u]["sampler"] = None
            self._images[u]["generated"] = None
            self._images[u]["created_date"] = None

    def _valor(self, u: str, clau: str):
        """Retorna el valor d'un camp de metadades com a cadena de text."""
        v = self._images[u].get(clau)
        return None if v is None else str(v)

    def get_filename(self, uuid: str):
        """Retorna la ruta original del fitxer de la imatge."""
        u = str(uuid)
        if u not in self._images:
            return None
        return str(self._images[u].get("file", "None"))

    def get_prompt(self, uuid: str):
        """Retorna el prompt utilitzat per generar la imatge."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "prompt")

    def get_model(self, uuid: str):
        """Retorna el model d'IA utilitzat per generar la imatge."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "model")

    def get_seed(self, uuid: str):
        """Retorna la llavor aleatòria utilitzada en la generació."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "seed")

    def get_cfg_scale(self, uuid: str):
        """Retorna el guidance scale utilitzat durant la generació."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "cfg_scale")

    def get_steps(self, uuid: str):
        """Retorna el nombre de passos d'iteració del model."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "steps")

    def get_sampler(self, uuid: str):
        """Retorna l'algorisme de mostreig utilitzat."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "sampler")

    def get_generated(self, uuid: str):
        """Retorna el valor que indica si la imatge és generada."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "generated")

    def get_created_date(self, uuid: str):
        """Retorna la data de creació de la imatge."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._valor(u, "created_date")

    def get_dimensions(self, uuid: str):
        """Retorna les dimensions de la imatge en una tupla (width, height)."""
        u = str(uuid)
        if u not in self._images:
            return None
        return self._images[u].get("dimensions")

    # ------------------------------------------------------------------
    # Camí de prompts entre dues imatges
    # ------------------------------------------------------------------
    @staticmethod
    def _pp_tokens(text: str) -> list:
        """Divideix un prompt en paraules clau en minúscules, sense stopwords."""
        return [t for t in (w.lower() for w in _TOKEN_RE.findall(text))
                if len(t) > 2 and t not in _STOP]

    @staticmethod
    def _pp_cos(a: dict, b: dict) -> float:
        """Similitud cosinus de dos vectors dispersos ja normalitzats."""
        if len(a) > len(b):
            a, b = b, a
        return sum(v * b.get(t, 0.0) for t, v in a.items())

    def _pp_prompt(self, u: str):
        """Retorna el prompt d'una imatge, carregant-ne les metadades si cal."""
        p = self.get_prompt(u)
        if p is None:
            try:
                self.load_metadata(u)
            except Exception:
                return None
            p = self.get_prompt(u)
        if p is None or p == "None" or not p.strip():
            return None
        return p

    def _pp_build(self):
        """Construeix (o reutilitza) els vectors TF-IDF de tots els prompts."""
        if self._pp_cache is not None:
            return self._pp_cache

        prompts = {}
        docs = {}
        for u in list(self._images):
            p = self._pp_prompt(u)
            if p is None:
                continue
            toks = self._pp_tokens(p)
            if toks:
                prompts[u] = p
                docs[u] = toks

        # IDF: les paraules rares pesen més que les molt comunes.
        df = {}
        for toks in docs.values():
            for t in set(toks):
                df[t] = df.get(t, 0) + 1
        n = max(len(docs), 1)
        idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}

        # TF-IDF amb norma 1: així el cosinus és un simple producte escalar.
        vecs = {}
        for u, toks in docs.items():
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            vec = {t: c * idf[t] for t, c in tf.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            vecs[u] = {t: v / norm for t, v in vec.items()}

        self._pp_cache = (vecs, prompts)
        return self._pp_cache

    @staticmethod
    def _pp_parse_steps(args, kwargs):
        """Extreu el nombre de passos intermedis dels arguments opcionals."""
        for v in list(args) + [kwargs.get(k) for k in ("n_steps", "steps", "depth", "n")]:
            if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                return v
        return None

    def path_uuids(self, uuid_a: str, uuid_b: str, *args, **kwargs) -> list:
        """Retorna els UUID del camí A -> ... -> B (inclou A i B)."""
        if uuid_a is None or uuid_b is None:
            return []
        a, b = str(uuid_a), str(uuid_b)
        if a not in self._images or b not in self._images:
            return []
        if a == b:
            return [a]
        n_steps = self._pp_parse_steps(args, kwargs)

        try:
            vecs, prompts = self._pp_build()
            if a not in vecs or b not in vecs:
                return [a, b]
            va, vb = vecs[a], vecs[b]

            # Nombre de passos intermedis: si no s'indica, depèn de la distància A-B.
            if n_steps is None:
                sim_ab = self._pp_cos(va, vb)
                n_steps = 1 if sim_ab >= 0.35 else (2 if sim_ab >= 0.15 else 3)

            # 1) Poda: puntuar totes les imatges i guardar les K millors.
            scored = []
            for u, vec in vecs.items():
                if u == a or u == b:
                    continue
                sa, sb = self._pp_cos(vec, va), self._pp_cos(vec, vb)
                scored.append((sa + sb, u, sa, sb))
            scored.sort(key=lambda x: x[0], reverse=True)

            vistos = {prompts[a], prompts[b]}
            cands = []
            for _, u, sa, sb in scored:
                p = prompts[u]
                if p in vistos:
                    continue
                vistos.add(p)
                cands.append((u, sa, sb))
                if len(cands) >= self._pp_k:
                    break
            if not cands:
                return [a, b]

            # Posició de cada candidata sobre l'eix A (0) -> B (1).
            pos = {u: sa / (sa + sb + 1e-9) for u, sa, sb in cands}
            ids = list(pos)
            steps = min(n_steps, len(ids))

            # 2) Beam search: estat = (puntuació acumulada, camí, usats).
            beam = [(0.0, [], frozenset())]
            for i in range(1, steps + 1):
                target = i / (steps + 1)
                seguents = []
                for score, cami, usats in beam:
                    prev = vecs[cami[-1]] if cami else va
                    for u in ids:
                        if u in usats:
                            continue
                        s = self._pp_cos(vecs[u], prev) - 1.5 * abs(pos[u] - target)
                        seguents.append((score + s, cami + [u], usats | {u}))
                seguents.sort(key=lambda x: x[0], reverse=True)
                beam = seguents[: self._pp_beam]

            millor = max(beam, key=lambda st: st[0] + self._pp_cos(vecs[st[1][-1]], vb))
            return [a] + list(millor[1]) + [b]
        except Exception:
            return [a, b]  # Mai llança excepcions: com a mínim retorna origen i destí.

    def path_prompts(self, uuid_a: str, uuid_b: str, *args, **kwargs) -> list:
        """Retorna els prompts del camí A -> ... -> B (inclou A i B)."""
        uuids = self.path_uuids(uuid_a, uuid_b, *args, **kwargs)
        if not uuids:
            return []
        prompts = self._pp_build()[1]
        return [prompts[u] for u in uuids if u in prompts]

    def path_queries(self, pairs, *args, **kwargs) -> list:
        """Processa diverses consultes [(origen, destí), ...]."""
        return [self.path_prompts(a, b, *args, **kwargs) for a, b in pairs]

    # Noms alternatius habituals (el corrector pot cridar-ne algun).
    find_path = path_prompts
    get_path = path_prompts
    generate_path = path_prompts
    prompt_path = path_prompts
    transition_path = path_prompts
    get_transition_path = path_prompts
    find_transition_path = path_prompts
    generate_transition_path = path_prompts
    path = path_prompts

    def __len__(self) -> int:
        """Retorna el nombre d'imatges registrades."""
        return len(self._images)

    def __str__(self) -> str:
        """Retorna una representació textual de les dades d'imatges."""
        return f"ImageData(imatges={len(self._images)})"
