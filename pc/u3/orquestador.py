"""Orquestador de la U3: máquina de estados del juego.

ESPERA_HUMANO -> VALIDA -> DECIDE -> TOMA -> SUELTA -> VERIFICA -> (FIN | ESPERA_HUMANO)
Cualquier error -> PAUSA (el robot no se mueve hasta confirmar).

Los movimientos del robot NO están escritos aquí: el orquestador es el
programa maestro y solo encadena las rutinas enseñadas con el pendant
(rutinas.json):  HOME -> TOMAR_FICHA -> COLn -> HOME. Ver rutinas.py.

Uso:
    python orquestador.py --sim                juego simulado (teclado como cámara)
    python orquestador.py                      juego real (cámara y robot)
    python orquestador.py --calibrar           calibración cámara a robot (ArUco en la pinza)
    python orquestador.py --jugar 4            ciclo a ciegas: toma una ficha y la suelta en la columna 4
    python orquestador.py --rutina COL3        ejecuta una rutina suelta
    python orquestador.py --colores            lectura en vivo para ajustar los colores
"""
from __future__ import annotations

import argparse
import json
import time

import conecta4 as c4
from rutinas import ErrorRutina, Rutinas

CUADROS_FALLIDOS_MAX = 30          # ~1 s sin imagen -> PAUSA con el motivo
ESTADOS = ("ESPERA_HUMANO", "VALIDA", "DECIDE", "TOMA", "SUELTA", "VERIFICA", "FIN", "PAUSA")


class Juego:
    def __init__(self, cfg, robot, leer_tablero, log=print, rutinas=None, reanudar=None,
                 operador=input):
        """rutinas: las rutinas enseñadas (por defecto, rutinas.json; en el modo
        simulado, unas aproximadas de config.json).
        reanudar: función que se llama en PAUSA; si devuelve True se repite el
        estado que falló (tras un paro de emergencia + CLEAR, por ejemplo). Sin
        ella, PAUSA termina la partida."""
        self.cfg, self.robot, self.leer, self.log = cfg, robot, leer_tablero, log
        if rutinas is None:
            simulado = type(robot).__name__ == "RobotSimulado"
            rutinas = Rutinas.desde_config(cfg) if simulado else Rutinas.cargar(config=cfg)
        self.rut = rutinas
        self.operador = operador
        self.reanudar = reanudar
        self.t = c4.tablero_vacio()
        self.estado = "ESPERA_HUMANO" if cfg["empieza"] == "humano" else "DECIDE"
        self.columna = None
        self._antes_de_pausa = None

    # ------------------------------------------------ movimientos (rutinas)
    def _rutina(self, nombre):
        self.rut.ejecutar(nombre, self.robot, log=self.log, operador=self.operador)

    def tomar_ficha(self):
        self._rutina("TOMAR_FICHA")

    def soltar_en(self, col):
        self._rutina(f"COL{col + 1}")
        self._rutina("HOME")

    # ------------------------------------------------ un paso de la máquina
    def paso(self):
        e = self.estado
        try:
            if e == "ESPERA_HUMANO":
                nuevo = self.leer(actual=self.t)          # bloquea hasta lectura estable con cambio
                self._nuevo = nuevo
                self.estado = "VALIDA"
            elif e == "VALIDA":
                d = c4.diferencia(self.t, self._nuevo)
                if d is None:
                    self.estado = "ESPERA_HUMANO"
                elif d[1] != c4.HUMANO:
                    raise ValueError("Apareció una ficha del robot sin que el robot jugara")
                else:
                    self.t = self._nuevo
                    self.log(f"Humano juega columna {d[0] + 1}\n{c4.texto(self.t)}")
                    self.estado = "FIN" if self._terminado() else "DECIDE"
            elif e == "DECIDE":
                t0 = time.time()
                self.columna = c4.mejor_jugada(self.t, self.cfg["profundidad_minimax"])
                self.log(f"Robot elige columna {self.columna + 1} ({time.time() - t0:.2f} s)")
                self.estado = "TOMA"
            elif e == "TOMA":
                self.tomar_ficha()
                self.estado = "SUELTA"
            elif e == "SUELTA":
                self.soltar_en(self.columna)
                self.estado = "VERIFICA"
            elif e == "VERIFICA":
                esperado = c4.soltar(self.t, self.columna, c4.ROBOT)
                leido = self.leer(esperado=esperado, actual=self.t)
                if leido != esperado:
                    raise ValueError("La ficha del robot no quedó donde debía")
                self.t = esperado
                self.log(c4.texto(self.t))
                self.estado = "FIN" if self._terminado() else "ESPERA_HUMANO"
        except Exception as ex:                            # noqa: BLE001
            self.log(f"PAUSA en {e}: {ex}")
            self._antes_de_pausa = e
            self.estado = "PAUSA"
        return self.estado

    def _terminado(self):
        g = c4.ganador(self.t)
        if g:
            self.log("GANA EL ROBOT" if g == c4.ROBOT else "GANA EL HUMANO")
            return True
        if c4.lleno(self.t):
            self.log("EMPATE")
            return True
        return False

    def jugar(self):
        falta = self.rut.faltantes()
        if falta:
            self.log(f"Faltan puntos en las rutinas: {', '.join(falta)}. Grábalos en el pendant.")
            return "PAUSA"
        self._rutina("HOME")
        while True:
            while self.estado not in ("FIN", "PAUSA"):
                self.paso()
            if self.estado == "PAUSA" and self.reanudar and self.reanudar(self._antes_de_pausa):
                self.log(f"Se reanuda en {self._antes_de_pausa}")
                self.estado = self._antes_de_pausa
                continue
            return self.estado


# ---------------------------------------------------------------- modos
def lector_simulado(juego_ref, auto_humano=None):
    """Simula la cámara: el humano juega por teclado (o al azar en pruebas)."""
    def leer(esperado=None, actual=None):
        if esperado is not None:                 # verificación: el robot siempre atina en simulación
            return esperado
        t = juego_ref[0].t
        if auto_humano:
            col = auto_humano(t)
        else:
            col = int(input("Columna del humano (1 a 7): ")) - 1
        return c4.soltar(t, col, c4.HUMANO)
    return leer


def tablero_real(cfg) -> dict:
    """Geometría del tablero para la visión: la de config.json, pero con la
    columna 1 donde se grabó COL1 (si ya se grabó), por si el tablero se movió."""
    try:
        return Rutinas.cargar(config=cfg).tablero() or cfg["tablero"]
    except (ErrorRutina, OSError, ValueError):
        return cfg["tablero"]


def lector_camara(cfg):
    import cv2
    import vision as vi
    cal = vi.Calibracion.cargar("calibracion.json")
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    col = vi.Colores(humano=cfg["colores"]["humano"], robot=cfg["colores"]["robot"])
    cam = abrir_camara(cfg)
    est = vi.LectorEstable(n=8)
    confirmar = cfg.get("confirmar_turno", True)

    def leer(esperado=None, actual=None, timeout=300):
        # Turno del humano: con confirmar_turno, solo se lee después de que el
        # humano presiona ESPACIO en la ventana "tablero" (ya soltó su ficha).
        # Así lo que se mueva detrás del tablero no se toma como jugada.
        listo = esperado is not None or not confirmar
        if not listo:
            print("Tira tu ficha y presiona ESPACIO en la ventana 'tablero'")
        t0 = time.time()
        fallos = 0
        while time.time() - t0 < timeout:
            ok, frame = cam.read()
            if not ok:
                # Sin esto, una cámara desconectada dejaba el juego esperando
                # 300 s en silencio antes de caer en PAUSA.
                fallos += 1
                if fallos >= CUADROS_FALLIDOS_MAX:
                    raise RuntimeError("La cámara dejó de entregar imágenes: revisa el USB")
                continue
            fallos = 0
            t = est.alimentar(vi.leer_jugada(frame, actual, cal, geo, col))
            cv2.imshow("tablero", vi.dibujar_lectura(frame, t or actual or [[0] * 7] * 6, cal, geo))
            tecla = cv2.waitKey(1) & 0xFF
            if not listo:
                if tecla == ord(" "):
                    listo = True
                    est._ultima, est._cuenta = None, 0
                continue
            if t is None:
                continue
            if esperado is not None and t == esperado:
                return t
            # Turno del humano: se devuelve la primera lectura estable que
            # difiere del tablero conocido. (Antes se comparaba con la lectura
            # anterior, que en el primer turno era None: nunca regresaba y a los
            # 300 s la partida caia en PAUSA.)
            if esperado is None and t != actual:
                return t
        raise TimeoutError("Sin lectura válida del tablero")
    return leer


def abrir_camara(cfg):
    """Abre la C270 con exposición y balance de blancos FIJOS.

    La C270 trae corrección de iluminación automática (RightLight): si se deja
    activa, el mismo amarillo cambia de tono entre jugadas. En Windows,
    DirectShow usa 0.25 para exposición manual y valores negativos de exposición.
    """
    import sys
    import cv2
    api = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
    cam = cv2.VideoCapture(cfg["camara"], api)
    cam.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    aj = cfg.get("camara_ajustes", {})
    cam.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
    cam.set(cv2.CAP_PROP_EXPOSURE, aj.get("exposicion", -6))
    cam.set(cv2.CAP_PROP_AUTO_WB, 0)
    cam.set(cv2.CAP_PROP_WB_TEMPERATURE, aj.get("balance_blancos_K", 4500))
    for _ in range(10):                       # descartar cuadros mientras se estabiliza
        cam.read()
    return cam


def revisar_puntos_calibracion(puntos):
    """Antes de mover nada: cada punto (marco de la BASE) debe caber en el
    alcance que acepta el firmware. Así un punto imposible se avisa aquí y no
    a media calibración, con el robot ya en movimiento."""
    import math
    import cinematica as K
    malos = []
    for x, y in puntos:
        xs, ys = K.base_a_hombro(x, y)
        r = math.hypot(xs, ys)
        if not K.R_MIN_EFECTIVO_MM <= r <= K.R_MAX_MM or ys < K.Y_MIN_MM or x < K.X_MIN_MM:
            malos.append(f"({x}, {y}) a {r:.0f} mm del hombro")
    if malos:
        raise ErrorRutina("Puntos de calibración fuera de alcance (máximo "
                          f"{K.R_MAX_MM:.0f} mm): {', '.join(malos)}. Corrígelos en config.json")
    if len(puntos) < 4:
        raise ErrorRutina("La calibración necesita al menos 4 puntos")


def calibrar(cfg, robot):
    """Mueve la pinza a puntos conocidos y calcula H con el ArUco de la pinza.

    IMPORTANTE (el tablero está en el plano del brazo):
      - Los puntos de calibración caen DONDE ESTÁ EL TABLERO: se calibra con el
        tablero RETIRADO, y después se regresa a su lugar exacto (topes fijos).
      - El centro del ArUco debe estar en el CENTRO DE LA FICHA sujeta, no en
        otra parte de la pinza: la pinza gira de un punto a otro (q1 + q2) y un
        desfase giraría con ella, deformando la homografía. Lo más fácil: pegar
        el marcador en una tarjeta redonda que la pinza sujete como una ficha.
    """
    revisar_puntos_calibracion(cfg["puntos_calibracion"])
    input("Retira el tablero, pon la tarjeta con el ArUco en la pinza y presiona Enter ")
    import vision as vi
    cam = abrir_camara(cfg)
    pares_r, pares_i = [], []
    for p in cfg["puntos_calibracion"]:
        robot.mover(*p)
        time.sleep(1.0)
        uv = None
        for _ in range(15):
            ok, frame = cam.read()
            if ok:
                uv = vi.detectar_marcador(frame, 0)
                if uv is not None:
                    break
        if uv is None:
            print(f"  sin marcador en {p}, se omite")
            continue
        pares_r.append(p)
        pares_i.append(uv)
        print(f"  {p} mm -> ({uv[0]:.1f}, {uv[1]:.1f}) px")
    cal = vi.Calibracion.desde_pares(pares_r, pares_i)
    cal.guardar("calibracion.json")
    print(f"Calibración guardada. Error medio de reproyección: {cal.error_px:.2f} px")
    robot.mover(*cfg["puntos_calibracion"][-1])
    print("Listo. Regresa el tablero a sus topes antes de jugar.")


def ver_colores(cfg):
    """Muestra la lectura en vivo sobre la imagen. Tecla C: imprime el H/S/V
    medio de cada celda (para ajustar los rangos de vision.Colores).
    Tecla Q: salir."""
    import cv2
    import vision as vi
    cal = vi.Calibracion.cargar("calibracion.json")
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    col = vi.Colores(humano=cfg["colores"]["humano"], robot=cfg["colores"]["robot"])
    cam = abrir_camara(cfg)
    print("C = imprimir H/S/V de cada celda (fila de arriba primero), Q = salir")
    while True:
        ok, frame = cam.read()
        if not ok:
            continue
        t = vi.leer_tablero(frame, cal, geo, col)
        cv2.imshow("tablero", vi.dibujar_lectura(frame, t, cal, geo))
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("c"), ord("C")):
            vi.calibrar_colores(frame, cal, geo)
            print(c4.texto(t))
        elif k in (ord("q"), ord("Q")):
            break
    cam.release()
    cv2.destroyAllWindows()


def preguntar_reanudar(estado):
    r = input(f"PAUSA en {estado}. Corrige (por ejemplo: libera el hongo y manda CLEAR "
              f"en el pendant) y presiona Enter para repetir ese paso, o 'q' para salir: ")
    return r.strip().lower() != "q"


def main():
    import os
    os.chdir(os.path.dirname(os.path.abspath(__file__)))   # config.json y calibracion.json aqui
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true", help="juego simulado, sin robot ni cámara")
    ap.add_argument("--calibrar", action="store_true", help="calibración cámara a robot")
    ap.add_argument("--jugar", type=int, metavar="COL", help="ciclo a ciegas: toma y suelta en COL (1 a 7)")
    ap.add_argument("--rutina", metavar="NOMBRE", help="ejecuta una rutina: HOME, TOMAR_FICHA, COL1..COL7")
    ap.add_argument("--colores", action="store_true", help="lectura en vivo para ajustar colores (sin robot)")
    a = ap.parse_args()
    cfg = json.load(open("config.json", encoding="utf-8"))
    if a.colores:
        ver_colores(cfg)
        return
    if a.sim:
        from robot_adapter import RobotSimulado
        ref = [None]
        ref[0] = Juego(cfg, RobotSimulado(), lector_simulado(ref), reanudar=preguntar_reanudar)
        print(ref[0].jugar())
        return
    from robot_adapter import RobotSerial
    robot = RobotSerial(cfg["puerto_serial"])
    try:
        robot.revisar_listo()
        if a.calibrar:
            calibrar(cfg, robot)
        elif a.jugar or a.rutina:
            rut = Rutinas.cargar(config=cfg)
            nombres = [a.rutina] if a.rutina else ["TOMAR_FICHA", f"COL{a.jugar}", "HOME"]
            for nombre in nombres:
                rut.ejecutar(nombre, robot)
            print("Terminado")
        else:
            print(Juego(cfg, robot, lector_camara(cfg), reanudar=preguntar_reanudar).jugar())
    except (ErrorRutina, Exception) as e:                  # noqa: BLE001
        print(f"Detenido: {e}")
    finally:
        robot.cerrar()


if __name__ == "__main__":
    main()
