
# -*- coding: utf-8 -*-
"""
cfg.py : Dades de configuració de la pràctica i funcions auxiliars
"""

import platform
import sys
import os
import os.path
import uuid

# Directori de la col·lecció d'imatges al Mac
ROOT_DIR = (
    r"C:\Users\User\Documents\2ndades\1rsem\estructura de dades\images"
)

# Imatge per defecte
IMAGE_DEFAULT = "0b4993aa-093c-42a6-a90a-073dce964bf0.png"

# Mode de visualització
# 0 = Només metadades
# 1 = Metadades i imatge
# 2 = Només imatge
DISPLAY_MODE = 1


_running_platform = platform.system()

if _running_platform == "Windows":
    _rsys = 1
elif _running_platform == "Linux":
    _rsys = 2
elif _running_platform == "Darwin":
    _rsys = 3
else:
    _rsys = 0

if _rsys > 0:
    print("Running on: " + _running_platform + " ({})\n".format(_rsys))
else:
    print("ERROR: Platform unknown!")
    sys.exit(1)

if not os.path.isdir(ROOT_DIR):
    print("ERROR: ROOT_DIR inexistent!")
    sys.exit(1)


def get_root() -> str:
    return os.path.realpath(ROOT_DIR)


def get_uuid(filename: str = "") -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, filename)


def get_canonical_pathfile(filename: str) -> str:
    file = os.path.normpath(filename)
    file = os.path.relpath(file, ROOT_DIR)
    file = file.replace(os.sep, '/')
    return file
def read_png_metadata(path):
    """Retorna els camps de text d'un PNG (Prompt, Model, Seed, ...) com a diccionari."""
    from PIL import Image
    with Image.open(path) as img:
        meta = getattr(img, "text", None) or img.info
        return {str(k): str(v) for k, v in meta.items()}