# -*- coding: utf-8 -*-
"""
diag_metadata.py : replica el que fa runner.setup() amb UNA imatge i mostra l'error.
Posa'l a Submission_1 i executa:  python diag_metadata.py
"""
import os
import traceback

import cfg
from ImageFiles import ImageFiles
from ImageID import ImageID
from ImageData import ImageData

print("ROOT_DIR       :", cfg.ROOT_DIR)
print("cfg.get_root() :", cfg.get_root())

files = ImageFiles()
files.reload_fs(cfg.get_root())
added = sorted(files.files_added())
print("PNG trobats    :", len(added))
if not added:
    raise SystemExit("No hi ha cap PNG: revisa ROOT_DIR / get_root().")

f = added[0]
print("primer fitxer  :", f)

rel = cfg.get_canonical_pathfile(str(f))
print("ruta canonica  :", rel)

uuid_ = ImageID().generate_uuid(rel)
print("uuid           :", uuid_)

d = ImageData()
d.add_image(uuid_, rel)

root = getattr(cfg, "ROOT_DIR", "")
cand = rel if os.path.isabs(rel) else os.path.join(root, rel)
print("ruta que prova ImageData:", cand)
print("existeix?                :", os.path.isfile(cand))

try:
    d.load_metadata(uuid_)
    print("prompt         :", d.get_prompt(uuid_))
except BaseException:
    print("\n--- ERROR de load_metadata ---")
    traceback.print_exc()
