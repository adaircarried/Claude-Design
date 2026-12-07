"""Visión para el robot de Conecta 4.

Idea central: el tablero está DENTRO del plano del brazo. Por eso una sola
homografía relaciona exactamente los pixeles de la cámara con las
coordenadas X, Y del robot (marco de la base, en mm).

    p_imagen ~ H · p_robot        (coordenadas homogéneas)

Calibración cámara a robot:
  1. Se pega un marcador ArUco (DICT_4X4_50, id 0) en la pinza, mirando a la cámara.
  2. El robot visita N puntos conocidos de su plano (mínimo 4, recomendado 9).
  3. En cada punto se detecta el centro del marcador en la imagen.
  4. cv2.findHomography(puntos_robot, puntos_imagen) da H.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import cv2
import numpy as np

VACIO, HUMANO, ROBOT = 0, 1, 2
FILAS, COLUMNAS = 6, 7


# ----------------------------------------------------------------- ArUco
def _detector():
    dic = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    return cv2.aruco.ArucoDetector(dic, cv2.aruco.DetectorParameters())


_DET = None


def detectar_marcador(frame, marker_id=0):
    """Centro (u, v) en pixeles del marcador pedido, o None."""
    global _DET
    if _DET is None:
        _DET = _detector()
    gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    esquinas, ids, _ = _DET.detectMarkers(gris)
    if ids is None:
        return None
    for e, i in zip(esquinas, ids.flatten()):
        if int(i) == marker_id:
            return tuple(e.reshape(4, 2).mean(axis=0))
    return None


# ----------------------------------------------------------- Calibración
@dataclass
class Calibracion:
    H: np.ndarray                      # robot (mm) -> imagen (px)
    error_px: float = 0.0

    @classmethod
    def desde_pares(cls, puntos_robot_mm, puntos_imagen_px):
        r = np.asarray(puntos_robot_mm, dtype=np.float64)
        p = np.asarray(puntos_imagen_px, dtype=np.float64)
        if len(r) < 4:
            raise ValueError("Se necesitan al menos 4 pares")
        H, _ = cv2.findHomography(r, p, cv2.RANSAC if len(r) > 4 else 0, 3.0)
        if H is None:
            raise ValueError("Puntos degenerados (repetidos o en línea): no hay homografía")
        cal = cls(H)
        cal.error_px = float(np.mean(np.linalg.norm(cal.robot_a_imagen(r) - p, axis=1)))
        return cal

    def robot_a_imagen(self, xy_mm):
        pts = np.asarray(xy_mm, dtype=np.float64).reshape(-1, 1, 2)
        return cv2.perspectiveTransform(pts, self.H).reshape(-1, 2)

    def imagen_a_robot(self, uv_px):
        pts = np.asarray(uv_px, dtype=np.float64).reshape(-1, 1, 2)
        return cv2.perspectiveTransform(pts, np.linalg.inv(self.H)).reshape(-1, 2)

    def guardar(self, ruta):
        with open(ruta, "w") as f:
            json.dump({"H": self.H.tolist(), "error_px": self.error_px}, f, indent=2)

    @classmethod
    def cargar(cls, ruta):
        with open(ruta) as f:
            d = json.load(f)
        return cls(np.array(d["H"]), d.get("error_px", 0.0))


# ------------------------------------------------------ Geometría tablero
@dataclass
class GeometriaTablero:
    """Centros de celda en el marco de la base del robot, en mm."""
    x_col1: float          # centro de la columna 1
    y_fila1: float         # centro de la fila de abajo
    paso_col: float = 28.0
    paso_fila: float = 24.0
    # Ventanas de Ø18 en las DOS caras: una celda vacía deja ver lo que hay
    # detrás del tablero. Se muestrea un círculo de 7 mm de radio (dentro de la
    # ventana de 9 mm) y la protección contra lecturas falsas la dan
    # leer_jugada (reglas del juego) y la confirmación de turno del orquestador.
    r_int: float = 0.0             # mm; 0 = círculo completo
    r_ext: float = 7.0             # mm; menor que el radio de la ventana (9)

    def centros(self):
        c = np.zeros((FILAS, COLUMNAS, 2))
        for f in range(FILAS):
            for k in range(COLUMNAS):
                c[f, k] = (self.x_col1 + k * self.paso_col, self.y_fila1 + f * self.paso_fila)
        return c


# ------------------------------------------------------ Lectura de color
@dataclass
class Colores:
    """Rangos HSV de OpenCV (H de 0 a 179). Ajustar con calibrar_colores()."""
    sat_min: int = 90
    val_min: int = 70
    rojo: tuple = ((0, 10), (170, 180))   # matiz circular: 180 = 0
    amarillo: tuple = ((18, 38),)
    humano: str = "amarillo"
    robot: str = "rojo"
    # Votación: una celda es de un color si al menos esta fracción de sus
    # píxeles lo es. Más robusto que el promedio, que se "deslava" cuando el
    # círculo toca el borde gris del tablero o el fondo (7 dic: amarillas que
    # se leían como vacías).
    fraccion_min: float = 0.35

    def fracciones(self, px):
        """px: N x 3 (H, S, V). Fracción de píxeles rojos y amarillos."""
        h, s, v = px[:, 0], px[:, 1], px[:, 2]
        con_color = (s >= self.sat_min) & (v >= self.val_min)
        out = {}
        for nombre in ("rojo", "amarillo"):
            en = np.zeros(len(px), bool)
            for a, b in getattr(self, nombre):
                en |= (h >= a) & (h <= b)
            out[nombre] = float((en & con_color).mean()) if len(px) else 0.0
        return out

    def clasificar_pixeles(self, px):
        f = self.fracciones(px)
        mejor = max(f, key=f.get)
        if f[mejor] < self.fraccion_min:
            return VACIO
        return HUMANO if mejor == self.humano else ROBOT

    def clasificar(self, hsv_medio):
        h, s, v = hsv_medio
        if s < self.sat_min or v < self.val_min:
            return VACIO
        for nombre in ("rojo", "amarillo"):
            if any(a <= h <= b for a, b in getattr(self, nombre)):
                return HUMANO if nombre == self.humano else ROBOT
        return VACIO


def _hsv_medio(hsv, u, v, r, r_int=0.0):
    m = np.zeros(hsv.shape[:2], np.uint8)
    cv2.circle(m, (int(round(u)), int(round(v))), max(2, int(round(r))), 255, -1)
    if r_int > 0:
        cv2.circle(m, (int(round(u)), int(round(v))), int(round(r_int)), 0, -1)
    h = hsv[..., 0][m > 0].astype(np.float64)
    # matiz circular: el rojo vive en 0 y en 179
    ang = h * (2 * np.pi / 180.0)
    hm = (np.degrees(np.arctan2(np.sin(ang).mean(), np.cos(ang).mean())) % 360) / 2.0
    return hm, hsv[..., 1][m > 0].mean(), hsv[..., 2][m > 0].mean()


def _pixeles(hsv, u, v, r, r_int=0.0):
    """Píxeles HSV (N x 3) dentro del círculo (o anillo) de la celda."""
    m = np.zeros(hsv.shape[:2], np.uint8)
    cv2.circle(m, (int(round(u)), int(round(v))), max(2, int(round(r))), 255, -1)
    if r_int > 0:
        cv2.circle(m, (int(round(u)), int(round(v))), int(round(r_int)), 0, -1)
    return hsv[m > 0].astype(np.float64)


def leer_tablero(frame, cal: Calibracion, geo: GeometriaTablero, col: Colores):
    """Matriz 6 x 7 (fila 0 abajo) con 0, 1 (humano) o 2 (robot)."""
    return [[leer_celda(frame, cal, geo, col, f, k) for k in range(COLUMNAS)] for f in range(FILAS)]


_CACHE_HSV = {"frame": None, "hsv": None}


def leer_celda(frame, cal, geo, col, f, k):
    # Se convierte a HSV una sola vez por cuadro. El caché guarda el CUADRO
    # MISMO y compara identidad con `is`. Antes guardaba solo id(frame): al
    # liberarse un cuadro, Python reutiliza su dirección para el siguiente y
    # el caché devolvía el HSV del cuadro ANTERIOR (la mitad de las lecturas
    # salían de una imagen vieja; ver tests/test_vision_sintetica.py).
    if _CACHE_HSV["frame"] is not frame:
        _CACHE_HSV["frame"] = frame
        _CACHE_HSV["hsv"] = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hsv = _CACHE_HSV["hsv"]
    c = geo.centros()[f, k]
    u, v = cal.robot_a_imagen([c])[0]
    esc = np.linalg.norm(cal.robot_a_imagen([c + [1.0, 0]])[0] - (u, v))   # px por mm
    return col.clasificar_pixeles(_pixeles(hsv, u, v, geo.r_ext * esc, geo.r_int * esc))


def leer_jugada(frame, actual, cal, geo, col):
    """Lectura con reglas del juego: solo puede cambiar la celda libre más baja
    de cada columna. Las demás conservan su valor conocido, así que nada de lo
    que se vea a través de celdas superiores vacías puede inventar fichas."""
    t = [fila[:] for fila in actual]
    for k in range(COLUMNAS):
        f = next((ff for ff in range(FILAS) if actual[ff][k] == VACIO), None)
        if f is not None:
            t[f][k] = leer_celda(frame, cal, geo, col, f, k)
    return t


def calibrar_colores(frame, cal, geo, col=None):
    """Imprime, por celda (fila de arriba primero), el H/S/V medio y, si se
    pasa `col`, el % de píxeles amarillos (A) y rojos (R) que ve la votación."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    centros = geo.centros()
    for f in reversed(range(FILAS)):
        fila = []
        for k in range(COLUMNAS):
            u, v = cal.robot_a_imagen([centros[f, k]])[0]
            h, s, vv = _hsv_medio(hsv, u, v, 6)
            txt = f"{h:3.0f}/{s:3.0f}/{vv:3.0f}"
            if col is not None:
                esc = np.linalg.norm(cal.robot_a_imagen([centros[f, k] + [1.0, 0]])[0] - (u, v))
                fr = col.fracciones(_pixeles(hsv, u, v, geo.r_ext * esc, geo.r_int * esc))
                txt += f" A{100 * fr['amarillo']:3.0f}% R{100 * fr['rojo']:3.0f}%"
            fila.append(txt)
        print(" | ".join(fila))


def dibujar_lectura(frame, t, cal, geo):
    """Copia del cuadro con la lectura superpuesta, para la demostración."""
    out = frame.copy()
    centros = geo.centros()
    color = {VACIO: (200, 200, 200), HUMANO: (0, 220, 255), ROBOT: (0, 0, 255)}
    for f in range(FILAS):
        for k in range(COLUMNAS):
            u, v = cal.robot_a_imagen([centros[f, k]])[0]
            cv2.circle(out, (int(u), int(v)), 6, color[t[f][k]], -1)
            cv2.circle(out, (int(u), int(v)), 7, (0, 0, 0), 1)
    return out


# ------------------------------------------------- Lectura estable
@dataclass
class LectorEstable:
    """Acepta una lectura solo si se repite en n cuadros seguidos.

    Evita leer una ficha a medio caer o una mano frente al tablero.
    """
    n: int = 8
    _ultima: list = field(default=None, repr=False)
    _cuenta: int = 0

    def alimentar(self, t):
        if t == self._ultima:
            self._cuenta += 1
        else:
            self._ultima, self._cuenta = t, 1
        return t if self._cuenta >= self.n else None
