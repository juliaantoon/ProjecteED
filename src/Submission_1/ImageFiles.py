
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

    def __init__(self):
        self._files = set() # conjunt per emmagatzemar els paths relatius dels arxius PNG trobats
        self._added = [] # llista buida per emmagtzemar rutes dels fitxers que sacaben d'afegir
        self._removed = [] # llista buida per emmagatzemar rutes dels fitxers que s'han eliminat
        self._path = None 

    def reload_fs(self, path: str = None) -> None:
<<<<<<< HEAD
        """Actualitza el registre de fitxers PNG del sistema i detecta canvis."""
        # Estableix el directori que s'ha d'explorar.
        if path is not None:
=======
        if path is not None: # comprova si han psat el doc com a parametre path sino fa servir el per defecte ROOT_DIR
>>>>>>> parent of d478127 (110)
            self._path = path
        elif self._path is None:
            self._path = cfg.ROOT_DIR

        base_dir = self._path
        new_files = set()

        if os.path.exists(base_dir):
            for r, dirs, files in os.walk(base_dir): # si la carpeta existeix entre a tot 
                for file in files:
<<<<<<< HEAD
                    if file.lower().endswith(".png"):
                        full_path = os.path.join(r, file) ## Unimos la ruta de la carpeta actual con el nombre del archivo.

                        # Obté la ruta absoluta i normalitza els separadors.
                        rel_path = os.path.abspath(full_path)
                        rel_path = rel_path.replace("\\", "/")
                        new_files.add(rel_path)

        # Compara els fitxers actuals amb els de l'última actualització.
        self._added = sorted(list(new_files - self._files))
        self._removed = sorted(list(self._files - new_files))
        self._files = new_files ## devuelve los elementos que estan en el conjunto nuevo pero no en el anterior, y viceversa. De esta manera, se detectan los archivos añadidos y eliminados.
=======
                    if file.lower().endswith(".png"): # comprova si es .png
                        full_path = os.path.join(r, file) # obtenim el path complet de l'arxiu
                        rel_path = os.path.abspath(full_path) # obtenim el path absolut de l'arxiu
                        rel_path = rel_path.replace("\\", "/") # convertim els separadors de path a "/" per compatibilitat amb JSON
                        new_files.add(rel_path) # afegim la ruta a la llista de nous arxius
        
        self._added = sorted(list(new_files - self._files)) # llista dels arcxius afegits
        self._removed = sorted(list(self._files - new_files)) # llista dels arxius eliminats
        self._files = new_files # actualitzem la llista d'arxius amb els nous arxius 
>>>>>>> parent of d478127 (110)

    def files_added(self) -> list:
        return list(self._added) # retorna la llista dels arxius afegits des de l'ultima crida 

    def files_removed(self) -> list:
        return list(self._removed) # retorna la llista dels arxius eliminats des de l'ultima crida

    def __len__(self) -> int:
        return len(self._files) # retorna el nombre total d'arxius PNG trobats a la carpeta i subcarpetes

    def __str__(self) -> str:
        return f"ImageFiles(afegits={len(self._added)}, eliminats={len(self._removed)}, total={len(self._files)})"