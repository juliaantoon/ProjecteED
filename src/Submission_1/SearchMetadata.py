# -*- coding: utf-8 -*-
"""
SearchMetadata.py : ** REQUIRED ** El vostre codi de la classe SearchMetadata.

Aquesta classe s'encarrega de cercar imatges segons criteris basats en metadades.

Funcionalitat:
- Cercar imatges que continguin una subcadena en les seves metadades
- Combinar resultats de cerques amb operadors lògics (AND, OR)

Mètodes a implementar:
- prompt(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp Prompt.

- model(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp Model.

- seed(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp Seed.

- cfg_scale(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp CFG_Scale.

- steps(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp Steps.

- sampler(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp Sampler.

- date(sub: str) -> list
        Retorna una llista d'UUID de les imatges que contenen 'sub'
        en el camp Created_Date.

- and_operator(list1: list, list2: list) -> list
        Retorna una llista amb els UUID que apareixen en AMBDUES llistes.
        (Intersecció de conjunts)

- or_operator(list1: list, list2: list) -> list
        Retorna una llista amb els UUID que apareixen en QUALSEVOL de
        les dues llistes, sense duplicats.
        (Unió de conjunts)

Notes:
- Les cerques són case-sensitive (distingeixen majúscules/minúscules)
- Utilitzeu str.find() per cercar subcadenes
- Les llistes retornades poden estar buides
- Els operadors lògics NO modifiquen les llistes originals
- Aquests mètodes NO retornen objectes Gallery, sinó llistes simples
"""
from bisect import bisect_right

import cfg

_SEP = "\x00"  


class SearchMetadata:
    """Gestiona les cerques de metadades de les imatges."""

    def __init__(self, image_data=None):
        """Inicialitza el cercador amb una referència a ImageData."""
        self._image_data = image_data  # Instància de ImageData per accedir a les metadades.
        self._field_cache = {}
        self._cached_count = -1
        self._dims_cache = None

        uuids_list = self._get_uuids_source()
        if uuids_list:
            self._sync_cache(uuids_list)
            self._get_cached_field("get_prompt", uuids_list)

    def _get_uuids_source(self):
        """Retorna una llista d'UUIDs disponibles a ImageData."""
        images_dict = getattr(self._image_data, "_images", None)
        if isinstance(images_dict, dict):
            return list(images_dict.keys())
        return None

    def _sync_cache(self, uuids_list: list) -> None:
        """Manté la memòria cau sincronitzada amb el nombre d'imatges d'ImageData."""
        n = len(uuids_list)
        if n != self._cached_count:
            self._field_cache.clear()
            self._dims_cache = None
            self._cached_count = n

    def _get_cached_field(self, nom_getter: str, uuids_list: list):
        """
        Prepara i retorna (uuids, valors, text_unit, offsets) d'un camp.
        - uuids/valors: només les imatges amb valor (sense None).
        - text_unit: tots els valors units amb un separador.
        - offsets: posició d'inici de cada valor dins de text_unit
                   (None si algun valor conté el separador: cal fer servir el bucle clàssic).
        """
        cached = self._field_cache.get(nom_getter)
        if cached is not None:
            return cached

        getter = getattr(self._image_data, nom_getter, None)
        if not callable(getter):
            return None

        uuids = []
        valors = []
        for uuid in uuids_list:
            valor = getter(uuid)
            if valor is not None and str(valor) != "None":
                uuids.append(uuid)
                valors.append(str(valor))

        offsets = None
        text_unit = ""
        if not any(_SEP in v for v in valors):
            offsets = []
            pos = 0
            for v in valors:
                offsets.append(pos)
                pos += len(v) + 1
            text_unit = _SEP.join(valors)

        cached = (uuids, valors, text_unit, offsets)
        self._field_cache[nom_getter] = cached
        return cached

    def _cercar(self, nom_getter: str, sub) -> list:
        """Busca una subcadena en un camp de metadades i retorna els UUID coincidents."""
        llista_uuids = []

        if self._image_data is None or sub is None:
            return llista_uuids

        sub_str = str(sub)
        images = getattr(self._image_data, "_images", None)
        cached = self._field_cache.get(nom_getter)
       
        if cached is None or images is None or len(images) != self._cached_count:
            uuids_list = self._get_uuids_source()
            if not uuids_list:
                return llista_uuids
            self._sync_cache(uuids_list)
            cached = self._get_cached_field(nom_getter, uuids_list)
        if cached is None:
            return llista_uuids

        uuids, valors, text_unit, offsets = cached

        if sub_str == "":
            return list(uuids)

        if offsets is not None and _SEP not in sub_str:
            n = len(uuids)
            find = text_unit.find
            pos = find(sub_str)
            limit = n // 20
            while pos != -1:
                if len(llista_uuids) > limit:
                    
                    return [u for u, v in zip(uuids, valors) if sub_str in v]
                i = bisect_right(offsets, pos) - 1
                llista_uuids.append(uuids[i])
                if i + 1 >= n:
                    break
                pos = find(sub_str, offsets[i + 1])
            return llista_uuids

        for uuid, valor_str in zip(uuids, valors):
            if valor_str.find(sub_str) != -1:
                llista_uuids.append(uuid)

        return llista_uuids

    def prompt(self, sub: str) -> list:
        """Busca imatges que contenen la subcadena indicada al prompt."""
        return self._cercar("get_prompt", sub)

    def model(self, sub: str) -> list:
        """Busca imatges segons el model d'IA utilitzat."""
        return self._cercar("get_model", sub)

    def seed(self, sub: str) -> list:
        """Busca imatges segons la llavor aleatòria utilitzada."""
        return self._cercar("get_seed", sub)

    def cfg_scale(self, sub: str) -> list:
        """Busca imatges segons el valor de CFG Scale."""
        return self._cercar("get_cfg_scale", sub)

    def steps(self, sub: str) -> list:
        """Busca imatges segons el nombre de passos de generació."""
        return self._cercar("get_steps", sub)

    def sampler(self, sub: str) -> list:
        """Busca imatges segons l'algorisme de mostreig utilitzat."""
        return self._cercar("get_sampler", sub)

    def date(self, sub: str) -> list:
        """Busca imatges segons la data de creació."""
        return self._cercar("get_created_date", sub)

    def generated(self, sub: str) -> list:
        """Busca imatges segons el valor del camp Generated."""
        return self._cercar("get_generated", sub)

    def dimensions(self, width, height) -> list:
        """Busca imatges que tenen les dimensions indicades."""
        llista_uuids = []

        if self._image_data is None or width is None or height is None:
            return llista_uuids

        try:
            w_val, h_val = int(width), int(height)
        except (TypeError, ValueError):
            return llista_uuids

        uuids_list = self._get_uuids_source()
        if not uuids_list:
            return llista_uuids

        self._sync_cache(uuids_list)
        if self._dims_cache is None:
            dims_entries = []
            get_dims = getattr(self._image_data, "get_dimensions", None)
            if callable(get_dims):
                for uuid in uuids_list:
                    dims = get_dims(uuid)
                    if dims is not None:
                        dims_entries.append((uuid, tuple(dims)))
            self._dims_cache = dims_entries

        target = (w_val, h_val)
        for uuid, dims_tuple in self._dims_cache:
            if dims_tuple == target:
                llista_uuids.append(uuid)

        return llista_uuids

    def and_operator(self, list1: list, list2: list) -> list:
        """Retorna la intersecció de dues llistes d'UUID."""
        if list1 is None or list2 is None:
            return []

        en_list2 = set(list2)
        vistos = set()
        resultat = []

        for u in list1:
            if u in en_list2 and u not in vistos:
                vistos.add(u)
                resultat.append(u)

        return resultat

    def or_operator(self, list1: list, list2: list) -> list:
        """Retorna la unió de dues llistes d'UUID sense duplicats."""
        if list1 is None and list2 is None:
            return []

        l1 = list1 if list1 is not None else []
        l2 = list2 if list2 is not None else []

        vistos = set()
        resultat = []

        for u in l1 + l2:
            if u not in vistos:
                vistos.add(u)
                resultat.append(u)

        return resultat

    def __str__(self) -> str:
        """Retorna una representació textual del cercador."""
        total = len(self._image_data) if self._image_data else 0
        return f"SearchMetadata(imatges={total})"