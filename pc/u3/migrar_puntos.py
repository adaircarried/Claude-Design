"""Ajusta los puntos de rutinas.json cuando cambia el modelo del robot.

Lo que el robot REALMENTE tenía al grabar un punto son sus ángulos (q1, q2).
x, y son un cálculo con L1/L2. Por eso:

  python migrar_puntos.py xy
      Tras cambiar L1 o L2 (cinematica.py y config.h): recalcula x, y de cada
      punto con sus ángulos. Sin esto, un MOVL iría a otro lugar físico.

  python migrar_puntos.py codo 0.844 1.0
      Tras cambiar A2_TRANSMISSION_RATIO: el firmware convierte q2 a pasos con
      la relación (pasos = q2 / r). Para que cada punto quede en el MISMO lugar
      físico:  q2_nuevo + 90 = (q2_viejo + 90) * r_nueva / r_vieja
      (+90: SETZERO deja q2 = -90 en la pose de referencia). Luego recalcula x, y.

Siempre guarda antes un respaldo de rutinas.json.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, ".."))
import cinematica as K  # noqa: E402

Q2_CERO = -90.0


def _puntos(datos):
    for pasos in datos["rutinas"].values():
        for p in pasos:
            if p.get("tipo") in ("MOVJ", "MOVL"):
                yield p


def recalcular_xy(datos: dict) -> int:
    n = 0
    for p in _puntos(datos):
        x, y = K.directa(p["q1"], p["q2"])
        p["x"], p["y"] = round(x, 1), round(y, 1)
        n += 1
    return n


def migrar(datos: dict, r_vieja: float, r_nueva: float) -> int:
    for p in _puntos(datos):
        p["q2"] = round(Q2_CERO + (p["q2"] - Q2_CERO) * r_nueva / r_vieja, 3)
    return recalcular_xy(datos)


def main():
    a = sys.argv[1:]
    if a[:1] == ["xy"] and len(a) == 1:
        accion, fn = "x, y recalculados", recalcular_xy
    elif a[:1] == ["codo"] and len(a) == 3:
        r_vieja, r_nueva = float(a[1]), float(a[2])
        accion, fn = f"codo de {r_vieja} a {r_nueva}", lambda d: migrar(d, r_vieja, r_nueva)
    else:
        print(__doc__)
        return
    ruta = os.path.join(AQUI, "rutinas.json")
    respaldo = os.path.join(AQUI, f"rutinas_respaldo_{time.strftime('%Y%m%d_%H%M%S')}.json")
    shutil.copyfile(ruta, respaldo)
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    n = fn(datos)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, indent=2, ensure_ascii=False)
    print(f"{n} puntos: {accion} (L1 = {K.L1_MM:g}, L2 = {K.L2_MM:g}). Respaldo: {respaldo}")


if __name__ == "__main__":
    main()
