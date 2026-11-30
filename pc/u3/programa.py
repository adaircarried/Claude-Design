"""Subrutinas enseñadas, al estilo de un robot industrial.

Los PUNTOS se enseñan con el pendant (botón "Guardar pose actual...") y quedan
en pc/puntos.json con sus ángulos exactos. Las SUBRUTINAS son listas de
instrucciones en programas.json que usan esos puntos por nombre:

    "TOMAR_FICHA": [
        {"PINZA": "abierta"},
        {"MOVJ": "toma", "dy": 30},      <- 30 mm arriba del punto "toma"
        {"MOVL": "toma"},                <- baja en línea recta
        {"PINZA": "cerrada"},
        {"MOVL": "toma", "dy": 30}
    ]

Instrucciones
    {"MOVJ": "punto"}          movimiento articular (rápido, trayectoria curva)
    {"MOVL": "punto"}          línea recta (lento, preciso)
        opcionales: "dx", "dy" (mm, desplazamiento sobre el punto), "vel" (1 a 100)
    {"PINZA": "abierta" | "cerrada" | <grados>}
    {"ESPERA": <ms>}
    {"OPERADOR": "mensaje"}    se detiene hasta que el operador presione Enter
    {"LLAMAR": "SUBRUTINA"}    ejecuta otra subrutina (como CALL en un robot)
    {"LLAMAR": "CAMINO_COL{n}", "opcional": true}
                               la llama SOLO si existe: así una columna puede
                               tener su propio camino (puntos de paso) y las
                               demás van directo

Parámetros: "col{n}" se sustituye por "col4" si se ejecuta con n=4. Así una
sola subrutina SOLTAR_EN_COLUMNA sirve para las 7 columnas.

Seguridad: antes de cada MOVJ se revisa en la PC su trayectoria curva. Si la
ficha o el codo pasarían por dentro de la caja del tablero, la subrutina se
detiene ANTES de mover el robot (el tablero está en el plano del brazo: el
firmware no sabe que existe).
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cinematica as K  # noqa: E402

AQUI = os.path.dirname(os.path.abspath(__file__))
MUESTRAS_MOVJ = 32
HOLGURA_TABLERO_MM = 3.0          # entre el borde de la ficha y el tablero
RADIO_FICHA_MM = 12.0


class ErrorPrograma(RuntimeError):
    pass


def cargar_json(ruta):
    with open(ruta, encoding="utf-8") as fh:
        return json.load(fh)


def caja_tablero(tablero: dict):
    """Rectángulo que ocupa el tablero en el marco de la BASE (mm), a partir de
    los centros de celda de config.json:
        borde izquierdo = centro col 1 - 21 (8 de pared + 13 de media columna)
        parte de abajo  = centro fila 1 - 20 (12 sobre el piso + 8 de piso)
        alto de la pieza: 172 mm; ancho: 210 mm"""
    x0 = tablero["x_col1"] - 21.0
    y0 = tablero["y_fila1"] - 20.0
    return {"x_min": x0, "x_max": x0 + 210.0, "y_max": y0 + 172.0}


def puntos_desde_config(cfg: dict) -> dict:
    """Puntos APROXIMADOS a partir de las posiciones iniciales de config.json
    (marco de la base). Sirven para el modo simulado y las pruebas; en el
    robot real se usan los puntos enseñados con el pendant."""
    d = cfg["dispensador"]
    crudos = {"home": cfg["home"], "toma": d["toma"]}
    if "aproximacion" in d:
        crudos["aprox_toma"] = d["aproximacion"]
    if "seguro" in d:
        crudos["seguro"] = d["seguro"]
    for k, p in enumerate(cfg["columnas_soltar"], 1):
        crudos[f"col{k}"] = p
    puntos = {}
    for nombre, (xb, yb) in crudos.items():
        x, y = K.base_a_hombro(xb, yb)
        q1, q2 = K.inversa(x, y)
        puntos[nombre] = {"q1": q1, "q2": q2, "x": x, "y": y}
    return puntos


def puntos_requeridos(programas: dict, nombres, columnas=range(1, 8)) -> list[str]:
    """Puntos que usan las subrutinas `nombres` (y las que llaman), con {n}
    sustituido por cada columna. Así el pendant sabe qué falta por enseñar
    aunque cambies las subrutinas."""
    subs = programas.get("subrutinas", {})
    vistos: list[str] = []

    def recorrer(nombre, n, nivel=0):
        for paso in subs.get(nombre, []):
            for op in ("MOVJ", "MOVL"):
                if op in paso:
                    pt = re.sub(r"\{n\}", str(n), paso[op])
                    if pt not in vistos:
                        vistos.append(pt)
            if "LLAMAR" in paso and nivel < 8:
                recorrer(re.sub(r"\{n\}", str(n), paso["LLAMAR"]), n, nivel + 1)

    for nombre in nombres:
        for n in columnas:
            recorrer(nombre, n)
    return vistos


class Programa:
    """Ejecuta subrutinas sobre un robot con esta interfaz (marco del HOMBRO):
        movj(q1, q2, vel)   movl(x, y, vel)   pinza(grados)
        articulaciones() -> (q1, q2)
    Todas bloqueantes hasta el DONE."""

    def __init__(self, robot, programas: dict, puntos: dict, caja: dict | None = None,
                 log=print, operador=input):
        self.r, self.p, self.puntos = robot, programas, puntos
        self.caja, self.log, self.operador = caja, log, operador
        self.vel_j = programas.get("velocidad", {}).get("movj", 40)
        self.vel_l = programas.get("velocidad", {}).get("movl", 15)

    @classmethod
    def desde_archivos(cls, robot, config: dict, ruta_programas=None, log=print,
                       operador=input, simulado=False):
        """simulado=True usa los puntos aproximados de config.json en lugar de
        los enseñados (para --sim y las pruebas, sin robot)."""
        prog = cargar_json(ruta_programas or os.path.join(AQUI, "programas.json"))
        if simulado:
            puntos = puntos_desde_config(config)
        else:
            ruta_p = os.path.normpath(os.path.join(AQUI, prog.get("archivo_puntos", "../puntos.json")))
            puntos = cargar_json(ruta_p) if os.path.exists(ruta_p) else {}
        return cls(robot, prog, puntos, caja_tablero(config["tablero"]), log, operador)

    # ------------------------------------------------------------ consulta
    def subrutinas(self):
        return list(self.p.get("subrutinas", {}))

    def faltantes(self, nombre: str, **par) -> list[str]:
        """Puntos que usa la subrutina (y las que llama) y aún no se enseñan."""
        falta = []
        for paso in self._pasos(nombre):
            for op in ("MOVJ", "MOVL"):
                if op in paso:
                    pt = self._nombre_punto(paso[op], par)
                    if pt not in self.puntos and pt not in falta:
                        falta.append(pt)
            if "LLAMAR" in paso:
                sub_ = self._nombre_punto(paso["LLAMAR"], par)
                if paso.get("opcional") and sub_ not in self.p.get("subrutinas", {}):
                    continue
                falta += [f for f in self.faltantes(sub_, **par) if f not in falta]
        return falta

    # ------------------------------------------------------------ ejecución
    def ejecutar(self, nombre: str, _nivel: int = 0, **par):
        if _nivel > 8:
            raise ErrorPrograma("Demasiadas subrutinas anidadas (¿una se llama a sí misma?)")
        falta = self.faltantes(nombre, **par)
        if falta:
            raise ErrorPrograma(f"{nombre}: faltan por enseñar los puntos {', '.join(falta)}")
        sangria = "  " * _nivel
        self.log(f"{sangria}▶ {nombre}" + (f" {par}" if par else ""))
        for i, paso in enumerate(self._pasos(nombre), 1):
            self._paso(paso, par, f"{sangria}  {i:2d}.", _nivel)

    def _pasos(self, nombre):
        try:
            return self.p["subrutinas"][nombre]
        except KeyError:
            raise ErrorPrograma(f"No existe la subrutina {nombre}") from None

    @staticmethod
    def _nombre_punto(texto, par):
        return re.sub(r"\{(\w+)\}", lambda m: str(par[m.group(1)]), texto)

    def _destino(self, paso, op, par):
        """(q1, q2, x, y) en el marco del hombro. Sin desplazamiento se usan los
        ángulos EXACTOS que se enseñaron; con dx/dy se recalcula la inversa."""
        nombre = self._nombre_punto(paso[op], par)
        pt = self.puntos[nombre]
        dx, dy = paso.get("dx", 0.0), paso.get("dy", 0.0)
        if not dx and not dy:
            return pt["q1"], pt["q2"], pt["x"], pt["y"], nombre
        x, y = pt["x"] + dx, pt["y"] + dy
        q1, q2 = K.inversa(x, y)
        return q1, q2, x, y, f"{nombre}{'+' if dy >= 0 else ''}{dy:g}mm"

    def _paso(self, paso, par, pref, nivel):
        if "MOVJ" in paso:
            q1, q2, x, y, txt = self._destino(paso, "MOVJ", par)
            self._revisar_movj(q1, q2, txt)
            self.log(f"{pref} MOVJ {txt}")
            self.r.movj(q1, q2, paso.get("vel", self.vel_j))
        elif "MOVL" in paso:
            q1, q2, x, y, txt = self._destino(paso, "MOVL", par)
            self.log(f"{pref} MOVL {txt}")
            self.r.movl(x, y, paso.get("vel", self.vel_l))
        elif "PINZA" in paso:
            v = paso["PINZA"]
            grados = self.p["pinza"][v] if isinstance(v, str) else int(v)
            self.log(f"{pref} PINZA {v} ({grados}°)")
            self.r.pinza(grados)
        elif "ESPERA" in paso:
            self.log(f"{pref} ESPERA {paso['ESPERA']} ms")
            time.sleep(paso["ESPERA"] / 1000.0)
        elif "OPERADOR" in paso:
            msg = self._nombre_punto(paso["OPERADOR"], par)
            self.log(f"{pref} OPERADOR: {msg}")
            self.operador(f"{msg} (Enter para seguir) ")
        elif "LLAMAR" in paso:
            sub_ = self._nombre_punto(paso["LLAMAR"], par)      # CAMINO_COL{n} -> CAMINO_COL7
            if paso.get("opcional") and sub_ not in self.p.get("subrutinas", {}):
                return                                          # esa columna no tiene camino propio
            self.ejecutar(sub_, _nivel=nivel + 1, **par)
        else:
            raise ErrorPrograma(f"Instrucción desconocida: {paso}")

    def _revisar_movj(self, q1b, q2b, txt):
        """El MOVJ avanza en línea recta en (q1, q2), así que en (x, y) traza una
        curva. Se revisa que ni la ficha ni el codo crucen la caja del tablero."""
        if not self.caja:
            return
        q1a, q2a = self.r.articulaciones()
        c = self.caja
        for i in range(1, MUESTRAS_MOVJ):
            s = i / MUESTRAS_MOVJ
            q1, q2 = q1a + (q1b - q1a) * s, q2a + (q2b - q2a) * s
            xf, yf = K.hombro_a_base(*K.directa(q1, q2))
            xc, yc = K.hombro_a_base(K.L1_MM * math.cos(math.radians(q1)),
                                      K.L1_MM * math.sin(math.radians(q1)))
            for nombre, x, y, r in (("la ficha", xf, yf, RADIO_FICHA_MM), ("el codo", xc, yc, 0.0)):
                if c["x_min"] - r <= x <= c["x_max"] + r and y - r < c["y_max"] + HOLGURA_TABLERO_MM:
                    raise ErrorPrograma(
                        f"MOVJ a {txt}: {nombre} pasaría por el tablero en "
                        f"({x:.0f}, {y:.0f}) mm (base). Agrega antes un punto más alto "
                        f"o usa MOVL.")
