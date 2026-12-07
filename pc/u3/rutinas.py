"""Rutinas enseñadas del robot (U3), al estilo de un teach pendant industrial.

Hay rutinas FIJAS y cada una guarda SUS PROPIOS puntos, en orden:

    HOME          a donde descansa el robot
    TOMAR_FICHA   acercarse, tomar la ficha y levantarla a un lugar seguro
    COL1 ... COL7 llevar la ficha a cada columna

Los puntos se graban desde el pendant: llevas el brazo con jog y pulsas
"+ Punto". Cada paso es uno de estos:

    MOVJ / MOVL   ir a un punto grabado (articular o en línea recta)
    PINZA         abrir o cerrar
    ESPERA        una pausa en ms

Regla de las columnas: en COLn, el ÚLTIMO punto es el de soltar (la ficha
unos 5 mm sobre el embudo). El robot no va directo a él: llega 30 mm arriba,
baja despacio, suelta la ficha y vuelve a subir 30 mm. Los puntos que grabes
ANTES del último son puntos de paso (el camino para llegar a esa columna).

"Generar columnas": a partir del punto de soltar de COL1 se calculan los de
COL2 a COL7 (28 mm más en X cada una). Quedan marcados como "calculado"
hasta que los valides (los vuelvas a grabar con el robot en el lugar exacto).
Los puntos de paso que ya tengan esas columnas no se tocan.

El programa maestro (orquestador.py) solo encadena rutinas:
    HOME -> TOMAR_FICHA -> COLn -> HOME

Coordenadas: x, y en el marco del HOMBRO (las mismas que muestra el pendant
en "Efector X, Y"); q1, q2 son los ángulos exactos grabados.
"""
from __future__ import annotations

import json
import math
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, ".."))
import cinematica as K  # noqa: E402

ARCHIVO = os.path.join(AQUI, "rutinas.json")
COLUMNAS = 7
NOMBRES = ["HOME", "TOMAR_FICHA", "TOMAR_MANUAL"] + [f"COL{k}" for k in range(1, COLUMNAS + 1)]

ALTURA_APROX_MM = 30.0          # las COL llegan 30 mm arriba del punto de soltar
TIEMPO_PINZA_MS = 600           # abrir/cerrar en este tiempo (suave, no avienta la ficha)
MUESTRAS_MOVJ = 32
HOLGURA_TABLERO_MM = 3.0
RADIO_FICHA_MM = 12.0


class ErrorRutina(RuntimeError):
    pass


# --------------------------------------------------------------------- datos
def datos_vacios() -> dict:
    return {
        "_nota": "Rutinas del robot. Se editan desde el pendant (panel Rutinas).",
        "pinza": {"abierta": 90, "cerrada": 90, "tiempo_ms": TIEMPO_PINZA_MS},
        "velocidad": {"traslado": 60, "bajada": 15, "limite": 100},
        "sin_pinza": False,
        "toma_manual": False,
        "rutinas": {n: [] for n in NOMBRES},
    }


def paso_punto(tipo: str, q1: float, q2: float, x: float, y: float, vel: int,
               generado: bool = False) -> dict:
    p = {"tipo": tipo, "q1": round(q1, 3), "q2": round(q2, 3),
         "x": round(x, 1), "y": round(y, 1), "vel": int(vel)}
    if generado:
        p["generado"] = True
    return p


def es_movimiento(p: dict) -> bool:
    return p.get("tipo") in ("MOVJ", "MOVL")


def describir(p: dict, i: int, es_final: bool = False) -> str:
    """Texto de un paso para la lista del pendant."""
    t = p.get("tipo")
    if es_movimiento(p):
        txt = f"{i:2d}. {t}  X {p['x']:+6.1f}  Y {p['y']:+6.1f}  vel {p['vel']}%"
        if es_final:
            txt += "  ← SOLTAR"
        if p.get("generado"):
            txt += "  (calculado: valídalo)"
        return txt
    if t == "PINZA":
        return f"{i:2d}. PINZA {p['accion']}"
    if t == "ESPERA":
        return f"{i:2d}. ESPERA {p['ms']} ms"
    return f"{i:2d}. ? {p}"


def caja_tablero(tablero: dict) -> dict:
    """Rectángulo que ocupa el tablero en el marco de la BASE (mm), a partir de
    los centros de celda de config.json:
        borde izquierdo = centro col 1 - 21 (8 de pared + 13 de media columna)
        parte de abajo  = centro fila 1 - 20 (12 sobre el piso + 8 de piso)
        alto de la pieza: 172 mm; ancho: 210 mm"""
    x0 = tablero["x_col1"] - 21.0
    y0 = tablero["y_fila1"] - 20.0
    return {"x_min": x0, "x_max": x0 + 210.0, "y_max": y0 + 172.0}


# ------------------------------------------------------------------ rutinas
class Rutinas:
    def __init__(self, datos: dict | None = None, ruta: str | None = None,
                 config: dict | None = None):
        self.datos = datos or datos_vacios()
        for n in NOMBRES:
            self.datos.setdefault("rutinas", {}).setdefault(n, [])
        self.datos.setdefault("pinza", {"abierta": 90, "cerrada": 90})
        self.datos["pinza"].setdefault("tiempo_ms", TIEMPO_PINZA_MS)
        self.datos.setdefault("velocidad", {"traslado": 60, "bajada": 15})
        self.datos["velocidad"].setdefault("limite", 100)
        self.datos.setdefault("sin_pinza", False)
        self.datos.setdefault("toma_manual", False)
        self.ruta = ruta
        self.config = config or {}
        tab = self.config.get("tablero")
        self._caja_config = caja_tablero(tab) if tab else None
        self.paso_col = tab.get("paso_col", 28.0) if tab else 28.0

    @property
    def caja(self) -> dict | None:
        """La caja del tablero. Si ya hay punto de soltar en COL1, su X ES el
        centro de la columna 1 (el operador puso ahí la ficha), así que manda
        sobre config.json, que puede no estar al día si se movió el tablero."""
        tab = self.tablero()
        return caja_tablero(tab) if tab else None

    def tablero(self) -> dict | None:
        """config["tablero"] con x_col1 tomado de COL1 si ya se grabó."""
        tab = self.config.get("tablero")
        if not tab:
            return None
        tab = dict(tab)
        pasos = self.datos["rutinas"].get("COL1", [])
        i = self.indice_final(pasos)
        if i is not None:
            tab["x_col1"] = pasos[i]["x"]          # x es igual en hombro y base
        return tab

    # ---------------------------------------------------------- archivo
    @classmethod
    def cargar(cls, ruta: str = ARCHIVO, config: dict | None = None,
               puntos_viejos: str | None = None) -> "Rutinas":
        """Lee rutinas.json. Si aún no existe pero hay puntos grabados con el
        sistema anterior (pc/puntos.json), los importa a sus rutinas."""
        if os.path.exists(ruta):
            with open(ruta, encoding="utf-8") as fh:
                return cls(json.load(fh), ruta, config)
        r = cls(None, ruta, config)
        viejo = puntos_viejos or os.path.join(AQUI, "..", "puntos.json")
        if os.path.exists(viejo):
            try:
                with open(viejo, encoding="utf-8") as fh:
                    r.importar_puntos(json.load(fh))
            except (OSError, ValueError, KeyError):
                pass
        return r

    def guardar(self):
        if not self.ruta:
            return
        tmp = self.ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.datos, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.ruta)

    @classmethod
    def desde_config(cls, cfg: dict) -> "Rutinas":
        """Rutinas APROXIMADAS a partir de config.json (marco de la base), para
        el modo simulado y las pruebas, sin robot."""
        r = cls(None, None, cfg)

        def pt(xy, tipo, vel):
            x, y = K.base_a_hombro(*xy)
            q1, q2 = K.inversa(x, y)
            return paso_punto(tipo, q1, q2, x, y, vel)

        d = cfg["dispensador"]
        rut = r.datos["rutinas"]
        rut["HOME"] = [pt(cfg["home"], "MOVJ", 40)]
        rut["TOMAR_FICHA"] = [
            {"tipo": "PINZA", "accion": "abrir"},
            pt(d.get("aproximacion", [d["toma"][0], d["toma"][1] + 30]), "MOVJ", 40),
            pt(d["toma"], "MOVL", 15),
            {"tipo": "PINZA", "accion": "cerrar"},
            pt(d.get("seguro", [d["toma"][0], d["toma"][1] + 30]), "MOVL", 30),
        ]
        for k, xy in enumerate(cfg["columnas_soltar"], 1):
            rut[f"COL{k}"] = [pt(xy, "MOVL", 30)]
        return r

    def importar_puntos(self, puntos: dict):
        """Convierte los puntos con nombre del sistema anterior en pasos."""
        def pt(nombre, tipo, vel):
            p = puntos[nombre]
            return paso_punto(tipo, p["q1"], p["q2"], p["x"], p["y"], vel)
        rut = self.datos["rutinas"]
        if "home" in puntos:
            rut["HOME"] = [pt("home", "MOVJ", 40)]
        if "toma" in puntos:
            pasos = [{"tipo": "PINZA", "accion": "abrir"}]
            if "aprox_toma" in puntos:
                pasos.append(pt("aprox_toma", "MOVJ", 40))
            pasos += [pt("toma", "MOVL", 15), {"tipo": "PINZA", "accion": "cerrar"}]
            if "seguro" in puntos:
                pasos.append(pt("seguro", "MOVL", 30))
            rut["TOMAR_FICHA"] = pasos
        for k in range(1, COLUMNAS + 1):
            if f"col{k}" in puntos:
                rut[f"COL{k}"] = [pt(f"col{k}", "MOVL", 30)]

    # ---------------------------------------------------------- consulta
    def pasos(self, nombre: str) -> list:
        try:
            return self.datos["rutinas"][nombre]
        except KeyError:
            raise ErrorRutina(f"No existe la rutina {nombre}") from None

    @staticmethod
    def indice_final(pasos: list) -> int | None:
        """Índice del último punto (el de soltar en una COL)."""
        for i in range(len(pasos) - 1, -1, -1):
            if es_movimiento(pasos[i]):
                return i
        return None

    def faltantes(self) -> list[str]:
        """Rutinas que el juego necesita y todavía no tienen ningún punto.
        TOMAR_MANUAL puede quedar vacía (se recibe la ficha donde esté el
        robot, normalmente HOME) y solo se usa una de las dos tomas."""
        no_hacen_falta = {"TOMAR_MANUAL", "TOMAR_FICHA" if self.datos["toma_manual"] else ""}
        return [n for n in NOMBRES if n not in no_hacen_falta
                and self.indice_final(self.pasos(n)) is None]

    def nombre_toma(self) -> str:
        return "TOMAR_MANUAL" if self.datos["toma_manual"] else "TOMAR_FICHA"

    def tomar(self, robot, log=print, operador=input):
        """La toma que esté activa: el dispensador (TOMAR_FICHA) o la manual."""
        self.ejecutar(self.nombre_toma(), robot, log=log, operador=operador)

    def _tomar_manual(self, robot, log, operador):
        """Toma MANUAL (respaldo del dispensador): el robot va a sus puntos de
        TOMAR_MANUAL (si no tiene, se queda donde está: normalmente en HOME),
        abre, el operador le pone la ficha y confirma, y cierra."""
        log("▶ TOMAR_MANUAL")
        for i, p in enumerate(self.pasos("TOMAR_MANUAL")):
            self._paso(p, robot, log, f"   {i + 1:2d}.")
        if self.datos["sin_pinza"]:
            log("   (modo sin pinza: el operador lleva la ficha)")
            return
        robot.pinza(self.datos["pinza"]["abierta"], self.tiempo_pinza())
        operador("Pon la ficha ROJA en la pinza y presiona Enter para que cierre ")
        robot.pinza(self.datos["pinza"]["cerrada"], self.tiempo_pinza())
        log("✓ TOMAR_MANUAL terminada")

    def por_validar(self) -> list[str]:
        return [n for n in NOMBRES if any(p.get("generado") for p in self.pasos(n))]

    # ---------------------------------------------------------- edición
    def generar_columnas(self) -> tuple[list[str], list[str]]:
        """Calcula el punto de soltar de COL2..COL7 desde el de COL1.
        Devuelve (calculadas, fuera_de_alcance). Una columna fuera de alcance
        no se calcula; si tenía un punto calculado antes, se le quita."""
        base = self.pasos("COL1")
        i = self.indice_final(base)
        if i is None:
            raise ErrorRutina("Primero graba en COL1 el punto de soltar (5 mm sobre el embudo)")
        p1 = base[i]
        hechas, fuera = [], []
        for k in range(2, COLUMNAS + 1):
            x, y = p1["x"] + self.paso_col * (k - 1), p1["y"]
            pasos = self.pasos(f"COL{k}")
            j = self.indice_final(pasos)
            # El punto de soltar y el de llegada (30 mm arriba) deben caber en
            # el radio que acepta el firmware, no solo en L1 + L2.
            r = max(math.hypot(x, y), math.hypot(x, y + ALTURA_APROX_MM))
            try:
                if r > K.R_MAX_MM:
                    raise ValueError
                q1, q2 = K.inversa(x, y)
            except ValueError:
                fuera.append(f"COL{k} (x = {x:.1f}: {r:.0f} mm del hombro, "
                             f"máximo {K.R_MAX_MM:.0f})")
                if j is not None and pasos[j].get("generado"):
                    del pasos[j]
                continue
            nuevo = paso_punto(p1["tipo"], q1, q2, x, y, p1["vel"], generado=True)
            if j is None:
                pasos.append(nuevo)
            else:
                pasos[j] = nuevo
            hechas.append(f"COL{k}")
        return hechas, fuera

    # ---------------------------------------------------------- ejecución
    def ejecutar(self, nombre: str, robot, log=print, operador=input):
        """Ejecuta una rutina completa. Robot: interfaz de robot_adapter
        (movj, movl, pinza, articulaciones), bloqueante hasta el DONE."""
        if nombre == "TOMAR_MANUAL":
            return self._tomar_manual(robot, log, operador)
        pasos = self.pasos(nombre)
        final = self.indice_final(pasos)
        if final is None:
            raise ErrorRutina(f"{nombre} no tiene puntos: grábalos en el pendant")
        es_col = nombre.startswith("COL")
        log(f"▶ {nombre}")
        for i, p in enumerate(pasos):
            if es_col and i == final:
                self._soltar_en_columna(nombre, p, robot, log, operador, i + 1)
            else:
                self._paso(p, robot, log, f"   {i + 1:2d}.")
        log(f"✓ {nombre} terminada")

    def ejecutar_paso(self, nombre: str, i: int, robot, log=print):
        """Solo un paso (botón "Ir a este paso"). El punto de soltar de una COL
        se visita llegando por arriba, igual que en la rutina."""
        pasos = self.pasos(nombre)
        p = pasos[i]
        if nombre.startswith("COL") and i == self.indice_final(pasos):
            self._mover(robot, "MOVL", p["x"], p["y"] + ALTURA_APROX_MM,
                        self.datos["velocidad"]["traslado"], "arriba del punto de soltar")
            self._mover(robot, "MOVL", p["x"], p["y"], self.datos["velocidad"]["bajada"], "punto de soltar")
            log(f"   en el punto de soltar de {nombre}")
        else:
            self._paso(p, robot, log, f"   {i + 1:2d}.")

    def _paso(self, p, robot, log, pref):
        t = p.get("tipo")
        if es_movimiento(p):
            log(f"{pref} {t} ({p['x']:.1f}, {p['y']:.1f})")
            if t == "MOVJ":
                self._revisar_movj(robot, p["q1"], p["q2"])
                robot.movj(p["q1"], p["q2"], self.vel(p["vel"]))
            else:
                robot.movl(p["x"], p["y"], self.vel(p["vel"]))
        elif t == "PINZA":
            if self.datos["sin_pinza"]:
                log(f"{pref} PINZA {p['accion']} (modo sin pinza: se omite)")
            else:
                g = self.datos["pinza"]["abierta" if p["accion"] == "abrir" else "cerrada"]
                log(f"{pref} PINZA {p['accion']} ({g}°)")
                robot.pinza(g, self.tiempo_pinza())
        elif t == "ESPERA":
            import time
            log(f"{pref} ESPERA {p['ms']} ms")
            time.sleep(p["ms"] / 1000.0)
        else:
            raise ErrorRutina(f"Paso desconocido: {p}")

    def _soltar_en_columna(self, nombre, p, robot, log, operador, num):
        v = self.datos["velocidad"]
        log(f"   {num:2d}. llega 30 mm arriba, baja lento y suelta")
        self._mover(robot, "MOVL", p["x"], p["y"] + ALTURA_APROX_MM, v["traslado"], "arriba")
        self._mover(robot, "MOVL", p["x"], p["y"], v["bajada"], "bajada")
        if self.datos["sin_pinza"]:
            operador(f"Modo sin pinza: suelta TÚ la ficha roja en la columna {nombre[3:]} "
                     f"(Enter para seguir) ")
        else:
            robot.pinza(self.datos["pinza"]["abierta"], self.tiempo_pinza())
        self._mover(robot, "MOVL", p["x"], p["y"] + ALTURA_APROX_MM, v["traslado"], "sube")

    def tiempo_pinza(self) -> int:
        """ms en que la pinza abre o cierra (rampa del firmware)."""
        return int(self.datos["pinza"].get("tiempo_ms", TIEMPO_PINZA_MS))

    def vel(self, v) -> int:
        """Velocidad de un paso, recortada al límite de la rutina. Bajar el
        límite baja también la aceleración (el firmware la escala con la
        velocidad): menos fuerza sobre la banda del codo, menos patinado."""
        return max(1, min(int(v), int(self.datos["velocidad"]["limite"])))

    def _mover(self, robot, tipo, x, y, vel, _txt=""):
        vel = self.vel(vel)
        if tipo == "MOVL":
            robot.movl(x, y, vel)
        else:
            robot.movj(*K.inversa(x, y), vel)

    def _revisar_movj(self, robot, q1b, q2b):
        """El MOVJ avanza en línea recta en (q1, q2), así que en (x, y) traza una
        curva. Se revisa que ni la ficha ni el codo crucen la caja del tablero
        ANTES de mandar la orden."""
        if not self.caja:
            return
        q1a, q2a = robot.articulaciones()
        c = self.caja
        for i in range(1, MUESTRAS_MOVJ):
            s = i / MUESTRAS_MOVJ
            q1, q2 = q1a + (q1b - q1a) * s, q2a + (q2b - q2a) * s
            xf, yf = K.hombro_a_base(*K.directa(q1, q2))
            xc, yc = K.hombro_a_base(K.L1_MM * math.cos(math.radians(q1)),
                                      K.L1_MM * math.sin(math.radians(q1)))
            for quien, x, y, r in (("la ficha", xf, yf, RADIO_FICHA_MM), ("el codo", xc, yc, 0.0)):
                if c["x_min"] - r <= x <= c["x_max"] + r and y - r < c["y_max"] + HOLGURA_TABLERO_MM:
                    raise ErrorRutina(
                        f"Ese MOVJ haría pasar {quien} por el tablero en ({x:.0f}, {y:.0f}) mm "
                        f"(base). Graba antes un punto más alto, o usa MOVL.")
