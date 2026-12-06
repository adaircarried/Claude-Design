"""Ajusta rutinas.json cuando cambia A2_TRANSMISSION_RATIO del firmware.

El firmware convierte q2 a pasos del motor con la relación: pasos = q2 / r.
Si se corrige r (por ejemplo de 0.844 a 1.0), el mismo q2 guardado mandaría
el codo a otro lugar. Para que cada punto siga en el MISMO lugar físico:

    q2_nuevo + 90 = (q2_viejo + 90) * r_nueva / r_vieja

(+90 porque SETZERO deja q2 = -90 en la pose de referencia, en ambos casos).
x, y se recalculan con la cinemática. Se guarda una copia de respaldo.

    python migrar_codo.py 0.844 1.0
"""
from __future__ import annotations

import json
import os
import shutil
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, ".."))
import cinematica as K  # noqa: E402

Q2_CERO = -90.0


def migrar(datos: dict, r_vieja: float, r_nueva: float) -> int:
    n = 0
    for pasos in datos["rutinas"].values():
        for p in pasos:
            if p.get("tipo") in ("MOVJ", "MOVL"):
                p["q2"] = round(Q2_CERO + (p["q2"] - Q2_CERO) * r_nueva / r_vieja, 3)
                x, y = K.directa(p["q1"], p["q2"])
                p["x"], p["y"] = round(x, 1), round(y, 1)
                n += 1
    return n


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return
    r_vieja, r_nueva = float(sys.argv[1]), float(sys.argv[2])
    ruta = os.path.join(AQUI, "rutinas.json")
    respaldo = ruta.replace(".json", f"_antes_de_{r_nueva:g}.json")
    shutil.copyfile(ruta, respaldo)
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    n = migrar(datos, r_vieja, r_nueva)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, indent=2, ensure_ascii=False)
    print(f"{n} puntos ajustados de {r_vieja} a {r_nueva}. Respaldo: {respaldo}")


if __name__ == "__main__":
    main()
