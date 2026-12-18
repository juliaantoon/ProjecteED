# -*- coding: utf-8 -*-
"""
diagnostico_fase3.py : busca con que criterio se elige la imagen intermedia
de la solucion de la Fase 3 (usa las 2 transiciones de muestra).

Ponlo en la misma carpeta que cfg.py, ImageFiles.py, ImageID.py, ImageData.py
y scoring.py, y ejecuta:

    python3 diagnostico_fase3.py ruta/clip_vectors_2026.json ruta/phase3_sample.json

(phase3_sample.json esta dentro de sample_answers/). Tarda ~1-2 minutos.
No modifica ningun archivo.
"""
import json
import math
import os
import sys
from operator import mul

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.getcwd())


def norm(v):
    n = math.sqrt(sum(map(mul, v, v)))
    return tuple(x / n for x in v) if n > 0 else None


def dot(a, b):
    return sum(map(mul, a, b))


def rank_of(scores, i, valid):
    s = scores[i]
    return 1 + sum(1 for j in valid if scores[j] > s)


def analyze(keys, key_to_idx, img, txt, prompts, tests, quality, resolve):
    n = len(keys)
    valid_all = [i for i in range(n) if img[i] is not None and prompts[i]]
    print("Imagenes con vector y prompt: {} de {}".format(len(valid_all), n))
    if len(valid_all) < 0.5 * n:
        print("AVISO: faltan prompts (revisa cfg.ROOT_DIR). Los resultados no serian fiables.")

    rule_defs = [
        ("sim al origen", lambda sa, sb, ta, tb: sa),
        ("sim al destino", lambda sa, sb, ta, tb: sb),
        ("suma (punto medio)", lambda sa, sb, ta, tb: sa + sb),
        ("minimo (equilibrio)", lambda sa, sb, ta, tb: min(sa, sb)),
        ("producto", lambda sa, sb, ta, tb: sa * sb),
        ("-|sa-sb| (equidistante)", lambda sa, sb, ta, tb: -abs(sa - sb)),
    ]
    summary = {}
    per_test = []
    for t in tests:
        a, b = resolve(t["uuid_1"]), resolve(t["uuid_2"])
        gt = t["prompts"]
        print("\n" + "=" * 70)
        print("Transicion: {} -> {}".format(gt[0][:40].strip(), gt[-1][:40].strip()))
        if a is None or b is None:
            print("  extremos no encontrados")
            continue
        valid = [i for i in valid_all if i != a and i != b]
        sa = [dot(img[a], img[i]) if img[i] is not None else -9 for i in range(n)]
        sb = [dot(img[b], img[i]) if img[i] is not None else -9 for i in range(n)]
        ta_, tb_ = txt[a], txt[b]
        tsa = [dot(ta_, txt[i]) if (ta_ and tb_ and txt[i]) else None for i in range(n)]
        tsb = [dot(tb_, txt[i]) if (ta_ and tb_ and txt[i]) else None for i in range(n)]
        mids = [i for i in valid if prompts[i].strip() == gt[1].strip()]
        pa, pb = prompts[a], prompts[b]
        print("  sim(origen,destino) = {:.3f}".format(dot(img[a], img[b])))
        if not mids:
            print("  la imagen intermedia de la solucion NO esta entre tus prompts")
            continue
        m = mids[0]
        print("  intermedia de la solucion: {} (sim origen {:.3f}, sim destino {:.3f})".format(
            keys[m], sa[m], sb[m]))
        print("  rangos (1 = la elegiria el criterio; mas bajo = mejor):")
        for name, f in rule_defs:
            sc = [f(sa[i], sb[i], tsa[i], tsb[i]) if img[i] is not None else -99 for i in range(n)]
            r = min(rank_of(sc, mm, valid) for mm in mids)
            print("    {:<28} {:>6}".format(name, r))
            summary.setdefault(name, []).append(r)
        if tsa[m] is not None:
            for name, f in (("texto: suma", lambda x, y: x + y), ("texto: minimo", min)):
                sc = [f(tsa[i], tsb[i]) if tsa[i] is not None else -99 for i in range(n)]
                r = rank_of(sc, m, [i for i in valid if tsa[i] is not None])
                print("    {:<28} {:>6}".format(name, r))
        else:
            print("    (la intermedia no tiene text_embedding)")
        # calidad si cada imagen fuera la intermedia
        q_all = {i: quality([pa, prompts[i], pb], t["word_dict"]) for i in valid}
        best = max(q_all.values())
        q_gt = q_all[m]
        better = sum(1 for v in q_all.values() if v > q_gt)
        print("  calidad solo con origen+destino: {:.1%}".format(quality([pa, pb], t["word_dict"])))
        print("  calidad con la intermedia de la solucion: {:.1%}; mejor posible con 1 imagen: {:.1%}".format(q_gt, best))
        per_test.append((a, b, t, valid, sa, sb, tsa, tsb, q_all))

    if not per_test:
        return
    print("\n" + "=" * 70)
    print("BARRIDO DE CRITERIOS (calidad media en las transiciones de muestra)")
    rows = []
    for w_min in (0.0, 0.5, 1.0):
        for w_sum in (0.0, 0.1, 0.3, 1.0):
            for w_txt in (0.0, 0.3, 1.0):
                if w_min == 0 and w_sum == 0:
                    continue
                top1, top5 = [], []
                for (a, b, t, valid, sa, sb, tsa, tsb, q_all) in per_test:
                    def score(i):
                        x, y = sa[i], sb[i]
                        if w_txt and tsa[i] is not None:
                            x += w_txt * tsa[i]
                            y += w_txt * tsb[i]
                        return w_min * min(x, y) + w_sum * (x + y)
                    order = sorted(valid, key=score, reverse=True)[:5]
                    top1.append(q_all[order[0]])
                    top5.append(sum(q_all[i] for i in order) / len(order))
                rows.append((sum(top1) / len(top1), sum(top5) / len(top5), w_min, w_sum, w_txt))
    rows.sort(reverse=True)
    print("{:>9} {:>9}   W_MIN W_SUM W_TXT".format("top1", "media top5"))
    for r in rows[:12]:
        print("{:>9.1%} {:>9.1%}   {:>5} {:>5} {:>5}".format(*r))
    base = [quality([prompts[a], prompts[b]], t["word_dict"]) for (a, b, t, *_rest) in per_test]
    print("\nReferencia: solo origen+destino = {:.1%}".format(sum(base) / len(base)))


def main():
    vectors_path = sys.argv[1]
    sample_path = sys.argv[2]
    from scoring import transition_quality
    import cfg
    from ImageFiles import ImageFiles
    from ImageID import ImageID
    from ImageData import ImageData

    print("Cargando imagenes y metadatos...")
    files = ImageFiles()
    files.reload_fs(cfg.get_root())
    image_id, image_data = ImageID(), ImageData()
    for f in sorted(files.files_added()):
        rel = cfg.get_canonical_pathfile(str(f))
        uu = image_id.generate_uuid(rel)
        if uu:
            image_data.add_image(uu, rel)
            image_data.load_metadata(uu)

    with open(vectors_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    vectors = raw["vectors"] if "vectors" in raw else raw
    keys = list(vectors.keys())
    key_to_idx = {k: i for i, k in enumerate(keys)}

    # clave del vector (nombre del archivo sin .png) -> UUID de ImageID
    idx_to_uuid, uuid_to_idx = {}, {}
    for file_path, uid in getattr(image_id, "_file_to_uuid", {}).items():
        base = file_path.replace("\\", "/").split("/")[-1]
        stem = base[:-4] if base.lower().endswith(".png") else base
        i = key_to_idx.get(stem)
        if i is not None:
            idx_to_uuid[i] = str(uid)
            uuid_to_idx[str(uid)] = i

    def get_prompt(i):
        for ident in (idx_to_uuid.get(i), keys[i]):
            if ident:
                p = image_data.get_prompt(ident)
                if p is not None and p != "None":
                    return p
        return ""

    def resolve(u):
        u = str(u)
        if u in key_to_idx:
            return key_to_idx[u]
        if u in uuid_to_idx:
            return uuid_to_idx[u]
        if u.lower().endswith(".png"):
            return key_to_idx.get(u[:-4])
        return None

    prompts = [get_prompt(i) for i in range(len(keys))]
    img = [norm(vectors[k]["image_embedding"]) if vectors[k].get("image_embedding") else None for k in keys]
    txt = [norm(vectors[k]["text_embedding"]) if vectors[k].get("text_embedding") else None for k in keys]
    with open(sample_path, encoding="utf-8") as f:
        tests = json.load(f)["transitions"]
    analyze(keys, key_to_idx, img, txt, prompts, tests, transition_quality, resolve)


if __name__ == "__main__":
    main()
