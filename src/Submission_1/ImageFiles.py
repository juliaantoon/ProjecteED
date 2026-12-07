# -*- coding: utf-8 -*-
"""
ImageFiles.py : ** REQUIRED ** El vostre codi de la classe ImageFiles.

Aquesta classe s'encarrega de gestionar el llistat d'arxius PNG dins la col·lecció d'imatges.

Funcionalitat:
- Recórrer el filesystem a partir de ROOT_DIR per trobar tots els arxius PNG
- Mantenir una representació en memòria dels arxius presents
- Detectar quins arxius s'han afegit o eliminat des de l'última lectura

Mètodes a implementar:
- reload_fs(path: str) -> None
        Recorre el directori especificat i actualitza la llista d'arxius PNG.
        Detecta els arxius nous i els que s'han eliminat.

- files_added() -> list
        Retorna una llista (de strings) amb els paths relatius dels arxius
        que s'han afegit des de l'última crida a reload_fs().

- files_removed() -> list
        Retorna una llista (de strings) amb els paths relatius dels arxius
        que s'han eliminat des de l'última crida a reload_fs().

Notes:
- Els paths han de ser sempre relatius a ROOT_DIR
- Només considereu arxius amb extensió .png (case-insensitive)
- Heu de recórrer tots els subdirectoris recursivament
"""

import os
import cfg


class ImageFiles:
    """Gestiona els fitxers PNG del directori d'imatges."""

    def __init__(self):
        """Inicialitza les estructures per controlar els fitxers."""
        self._files = set()
        self._added = []
        self._removed = []
        self._path = None

    def reload_fs(self, path: str = None) -> None:
        """Actualitza el registre de fitxers PNG del sistema."""

        # Determina el directori que s'ha de recórrer.
        if path is not None:
            self._path = os.fspath(path)
        elif self._path is None:
            self._path = cfg.ROOT_DIR

        base_dir = os.path.abspath(self._path)
        new_files = set()

        # Recorre tots els directoris i subdirectoris.
        if os.path.isdir(base_dir):
            for root, dirs, files in os.walk(base_dir):
                for filename in files:

                    # Només considera fitxers PNG.
                    if filename.lower().endswith(".png"):
                        full_path = os.path.join(root, filename)

                        # Guarda la ruta relativa a ROOT_DIR.
                        relative_path = os.path.relpath(
                            full_path, base_dir
                        )
                        relative_path = relative_path.replace(
                            os.sep, "/"
                        )

                        new_files.add(relative_path)

        # Detecta els fitxers afegits i eliminats.
        self._added = sorted(new_files - self._files)
        self._removed = sorted(self._files - new_files)

        self._files = new_files

    def files_added(self) -> list:
        """Retorna els fitxers afegits en l'última actualització."""
        return list(self._added)

    def files_removed(self) -> list:
        """Retorna els fitxers eliminats en l'última actualització."""
        return list(self._removed)

    def __len__(self) -> int:
        """Retorna el nombre total de fitxers PNG."""
        return len(self._files)

    def __str__(self) -> str:
        """Retorna un resum de l'estat dels fitxers."""
        return (
            f"ImageFiles(afegits={len(self._added)}, "
            f"eliminats={len(self._removed)}, "
            f"total={len(self._files)})"
        )
