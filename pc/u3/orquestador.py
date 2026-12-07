"""Orquestador de la U3: máquina de estados del juego.

ESPERA_HUMANO -> VALIDA -> DECIDE -> TOMA -> SUELTA -> VERIFICA -> (FIN | ESPERA_HUMANO)
Cualquier error -> PAUSA (el robot no se mueve hasta confirmar).

Los movimientos del robot NO están escritos aquí: el orquestador es el
programa maestro y solo encadena las rutinas enseñadas con el pendant
(rutinas.json):  HOME -> TOMAR_FICHA (o TOMAR_MANUAL) -> COLn -> HOME. Ver rutinas.py.

Uso:
    python orquestador.py --sim                juego simulado (teclado como cámara)
    python orquestador.py                      juego real (cámara y robot)
    python orquestador.py --calibrar           calibración cámara a robot (ArUco en la pinza)
    python orquestador.py --calibrar-clic      calibración sin marcador: clic en 4 huecos
    python orquestador.py --jugar 4            ciclo a ciegas: toma una ficha y la suelta en la columna 4
    python orquestador.py --rutina COL3        ejecuta una rutina suelta
    python orquestador.py --colores            lectura en vivo para ajustar los colores
    python orquestador.py --teclado            juego real SIN cámara: el robot juega y tú
                                               escribes la columna del humano (plan B)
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
        self.rut.tomar(self.robot, log=self.log, operador=self.operador)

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
            return c4.soltar(t, auto_humano(t), c4.HUMANO)
        print(c4.texto(t))
        validas = [c + 1 for c in c4.columnas_validas(t)]
        while True:
            r = input(f"¿En qué columna tiró el humano? {validas}: ").strip()
            if r.isdigit() and int(r) in validas:
                return c4.soltar(t, int(r) - 1, c4.HUMANO)
            print("  Escribe solo el número de una columna con espacio")
    return leer


LOCAL = "config_local.json"


def cargar_config(ruta="config.json") -> dict:
    """config.json (en git) + config_local.json (de ESTA computadora, fuera de
    git): ahí van la cámara y el puerto elegidos, para que un git pull no
    choque con ellos."""
    import os
    with open(ruta, encoding="utf-8") as f:
        cfg = json.load(f)
    local = os.path.join(os.path.dirname(os.path.abspath(ruta)), LOCAL)
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def guardar_local(**valores):
    import os
    d = {}
    if os.path.exists(LOCAL):
        with open(LOCAL, encoding="utf-8") as f:
            d = json.load(f)
    d.update(valores)
    with open(LOCAL, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)


def tablero_real(cfg) -> dict:
    """Geometría del tablero para la visión: la de config.json, pero con la
    columna 1 donde se grabó COL1 (si ya se grabó), por si el tablero se movió."""
    try:
        return Rutinas.cargar(config=cfg).tablero() or cfg["tablero"]
    except (ErrorRutina, OSError, ValueError):
        return cfg["tablero"]


def colores_de(cfg):
    """vision.Colores con lo que diga config.json["colores"]: quién es quién y,
    si se ajustaron, los rangos HSV (sat_min, val_min, rojo, amarillo)."""
    import dataclasses
    import vision as vi
    campos = {f.name for f in dataclasses.fields(vi.Colores)}
    return vi.Colores(**{k: (tuple(tuple(r) for r in v) if isinstance(v, list) else v)
                         for k, v in cfg["colores"].items() if k in campos})


def lector_camara(cfg):
    import cv2
    import vision as vi
    cal = vi.Calibracion.cargar("calibracion.json")
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    col = colores_de(cfg)
    cam = abrir_camara_o_explicar(cfg)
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

    def operador(mensaje):
        """Pide algo al operador (p. ej. poner la ficha en la pinza) EN la
        ventana "tablero", que sigue en vivo: se confirma con ENTER o
        ESPACIO ahí mismo, sin ir a la terminal."""
        print(mensaje)
        while True:
            ok, frame = cam.read()
            if ok:
                img = frame.copy()
                _texto(img, [(mensaje.strip(), (0, 255, 255)),
                             ("Presiona ENTER o ESPACIO en esta ventana", (255, 255, 255))])
                cv2.imshow("tablero", img)
            if (cv2.waitKey(30) & 0xFF) in (13, 10, 32):
                return ""

    leer.operador = operador
    return leer


EXPOSICION_DEFECTO = -5            # 2^-5 s = 1/32 s: deja 30 fps
EXPOSICION_RANGO = (-11, -2)       # -2 = 1/4 s (muy clara y lenta), -11 = muy oscura
BALANCES = ["auto", 3000, 4000, 5000, 6500]


def ajustes_camara(cfg) -> dict:
    aj = {"exposicion": "auto", "balance_blancos_K": "auto"}
    aj.update(cfg.get("camara_ajustes", {}))
    return aj


def aplicar_ajustes(cam, aj):
    """Exposición y balance de blancos: un número = FIJO, "auto" = automático.
    Fijos para jugar: en automático (RightLight de la C270) el mismo amarillo
    cambia de tono entre jugadas. En Windows, DirectShow usa 0.25 = manual y
    0.75 = automático, y la exposición en potencias de 2: -5 = 1/32 s."""
    import cv2
    if aj["exposicion"] == "auto":
        cam.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)
    else:
        cam.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
        cam.set(cv2.CAP_PROP_EXPOSURE, aj["exposicion"])
    if aj["balance_blancos_K"] == "auto":
        cam.set(cv2.CAP_PROP_AUTO_WB, 1)
    else:
        cam.set(cv2.CAP_PROP_AUTO_WB, 0)
        cam.set(cv2.CAP_PROP_WB_TEMPERATURE, aj["balance_blancos_K"])


def abrir_camara(cfg):
    """Abre la webcam a 1280x720 en MJPG (sin comprimir, por USB 2 solo da
    ~8 fps a esa resolución) con los ajustes de exposición elegidos."""
    import sys
    import cv2
    api = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
    cam = cv2.VideoCapture(cfg["camara"], api)
    cam.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cam.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    aplicar_ajustes(cam, ajustes_camara(cfg))
    for _ in range(10):                       # descartar cuadros mientras se estabiliza
        cam.read()
    return cam


# ------------------------------------------------------------- vista en vivo
def buscar_camaras(maximo=5):
    """Índices de cámara que abren y entregan imagen: [(indice, ancho, alto)]."""
    import sys
    import cv2
    api = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
    hay = []
    for i in range(maximo):
        cam = cv2.VideoCapture(i, api)
        if cam.isOpened():
            ok, f = cam.read()
            if ok:
                hay.append((i, f.shape[1], f.shape[0]))
        cam.release()
    return hay


def abrir_camara_o_explicar(cfg):
    """abrir_camara, pero si no entrega imagen dice qué índices sí funcionan."""
    cam = abrir_camara(cfg)
    if cam.isOpened() and cam.read()[0]:
        return cam
    cam.release()
    hay = buscar_camaras()
    if not hay:
        raise RuntimeError("No hay ninguna cámara que entregue imagen. Revisa el cable USB, "
                           "que otra app (Zoom, Cámara de Windows) no la esté usando, y "
                           "los permisos de cámara de Windows.")
    lista = ", ".join(f"{i} ({w}x{h})" for i, w, h in hay)
    raise RuntimeError(f"La cámara {cfg['camara']} de config.json no entrega imagen. "
                       f"Cámaras que sí funcionan: {lista}. Prueba con "
                       f"python orquestador.py --camara N")


def _texto(img, lineas):
    """Líneas de texto arriba a la izquierda, con fondo oscuro para leerlas."""
    import cv2
    for n, (txt, color) in enumerate(lineas):
        y = 28 + 30 * n
        (w, h), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
        cv2.rectangle(img, (6, y - h - 8), (16 + w, y + 8), (0, 0, 0), -1)
        cv2.putText(img, txt, (11, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)


def dibujar_ayudas(frame, cfg, cal=None, geo=None, lineas=()):
    """Cuadro con guías: centro y tercios, el ArUco si se ve, y si ya hay
    calibración, las celdas del tablero y los puntos de calibración."""
    import cv2
    import vision as vi
    out = frame.copy()
    h, w = out.shape[:2]
    gris = (120, 120, 120)
    for k in (1, 2):
        cv2.line(out, (w * k // 3, 0), (w * k // 3, h), gris, 1)
        cv2.line(out, (0, h * k // 3), (w, h * k // 3), gris, 1)
    cv2.drawMarker(out, (w // 2, h // 2), gris, cv2.MARKER_CROSS, 30, 1)
    texto = list(lineas)
    uv = vi.detectar_marcador(frame, 0)
    if uv is not None:
        cv2.circle(out, (int(uv[0]), int(uv[1])), 14, (0, 255, 0), 3)
        texto.append((f"ArUco visto en ({uv[0]:.0f}, {uv[1]:.0f}) px", (0, 255, 0)))
    else:
        texto.append(("ArUco: no se ve", (0, 165, 255)))
    if cal is not None:
        for p in cfg["puntos_calibracion"]:
            u, v = cal.robot_a_imagen([p])[0]
            cv2.drawMarker(out, (int(u), int(v)), (255, 128, 0), cv2.MARKER_SQUARE, 14, 2)
        if geo is not None:
            for fila in geo.centros():
                for c in fila:
                    u, v = cal.robot_a_imagen([c])[0]
                    cv2.circle(out, (int(u), int(v)), 8, (255, 255, 0), 2)
        texto.append((f"Calibrada (error {cal.error_px:.1f} px): circulos = celdas", (255, 255, 255)))
    else:
        texto.append(("Sin calibrar todavia", (200, 200, 200)))
    _texto(out, texto)
    return out


def ver_camara(cfg, indice=None):
    """--camara [N]: vista en vivo para conectar y acomodar la cámara. No
    necesita el robot ni la calibración.
    N = siguiente cámara, G = usar esta (la guarda en config_local.json),
    F = guardar foto (camara.png), Q = salir."""
    import os
    import cv2
    import vision as vi
    cfg = dict(cfg)
    if indice is not None:
        cfg["camara"] = indice
    cam = abrir_camara_o_explicar(cfg)
    cal = vi.Calibracion.cargar("calibracion.json") if os.path.exists("calibracion.json") else None
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    aj = ajustes_camara(cfg)
    print("Ventana 'camara': N = otra cámara, + / - = más clara / más oscura, A = exposición "
          "automática, W = balance de blancos, G = guardar, F = foto, Q = salir")
    t0, n, fps = time.time(), 0, 0.0
    while True:
        ok, frame = cam.read()
        if not ok:
            print("La cámara dejó de entregar imagen")
            break
        n += 1
        if time.time() - t0 >= 1.0:
            fps, t0, n = n / (time.time() - t0), time.time(), 0
        h, w = frame.shape[:2]
        e = aj["exposicion"]
        txt_e = "auto" if e == "auto" else f"{e} (1/{2 ** -e} s)"
        b = aj["balance_blancos_K"]
        img = dibujar_ayudas(frame, cfg, cal, geo, [
            (f"Camara {cfg['camara']}  {w}x{h}  {fps:.0f} fps", (255, 255, 255)),
            (f"Exposicion {txt_e}   Balance {b}{'' if b == 'auto' else ' K'}", (255, 255, 255)),
            ("N camara  +/- luz  A auto  W balance  G guardar  F foto  Q salir", (255, 255, 255))])
        cv2.imshow("camara", img)
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("n"), ord("N")):
            cam.release()                    # liberarla antes de buscar las demás
            hay = [i for i, _, _ in buscar_camaras()]
            if not hay:
                print("No hay ninguna cámara que entregue imagen")
                break
            siguientes = [i for i in hay if i > cfg["camara"]]
            cfg["camara"] = siguientes[0] if siguientes else hay[0]
            print(f"Cámaras con imagen: {hay}. Mostrando la {cfg['camara']}")
            cam = abrir_camara(dict(cfg, camara_ajustes=aj))
        elif k in (ord("+"), ord("="), ord("-"), ord("_")):
            mas = k in (ord("+"), ord("="))
            e = EXPOSICION_DEFECTO if aj["exposicion"] == "auto" else aj["exposicion"]
            aj["exposicion"] = max(EXPOSICION_RANGO[0], min(EXPOSICION_RANGO[1], e + (1 if mas else -1)))
            aplicar_ajustes(cam, aj)
        elif k in (ord("a"), ord("A")):
            aj["exposicion"] = EXPOSICION_DEFECTO if aj["exposicion"] == "auto" else "auto"
            aplicar_ajustes(cam, aj)
        elif k in (ord("w"), ord("W")):
            i = BALANCES.index(aj["balance_blancos_K"]) if aj["balance_blancos_K"] in BALANCES else 0
            aj["balance_blancos_K"] = BALANCES[(i + 1) % len(BALANCES)]
            aplicar_ajustes(cam, aj)
        elif k in (ord("g"), ord("G")):
            guardar_local(camara=cfg["camara"], camara_ajustes=aj)
            print(f"Listo: cámara {cfg['camara']}, exposición {aj['exposicion']}, balance "
                  f"{aj['balance_blancos_K']} (guardado en {os.path.abspath(LOCAL)})")
            if aj["exposicion"] == "auto":
                print("  Aviso: para jugar conviene exposición FIJA (+ o -): en automático "
                      "los colores cambian entre jugadas")
        elif k in (ord("f"), ord("F")):
            cv2.imwrite("camara.png", img)
            print("Foto guardada en", os.path.abspath("camara.png"))
        elif k in (ord("q"), ord("Q"), 27):
            break
    cam.release()
    cv2.destroyAllWindows()


def _mostrar(cam, cfg, segundos, lineas):
    """Mantiene la ventana viva unos segundos (mientras el robot se asienta)."""
    import cv2
    fin, frame = time.time() + segundos, None
    while time.time() < fin:
        ok, f = cam.read()
        if ok:
            frame = f
            cv2.imshow("calibracion", dibujar_ayudas(f, cfg, lineas=lineas))
        cv2.waitKey(1)
    return frame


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
    import cv2
    import vision as vi
    revisar_puntos_calibracion(cfg["puntos_calibracion"])
    cam = abrir_camara_o_explicar(cfg)
    print("Retira el tablero y pon la tarjeta con el ArUco en la pinza.\n"
          "Mira la ventana 'calibracion': cuando el ArUco salga en verde, "
          "ESPACIO = empezar, Q = cancelar")
    while True:
        ok, frame = cam.read()
        if ok:
            cv2.imshow("calibracion", dibujar_ayudas(frame, cfg, lineas=[
                ("ESPACIO = empezar   Q = cancelar", (255, 255, 255))]))
        k = cv2.waitKey(1) & 0xFF
        if k == ord(" "):
            break
        if k in (ord("q"), ord("Q"), 27):
            cam.release()
            cv2.destroyAllWindows()
            print("Calibración cancelada")
            return
    pares_r, pares_i = [], []
    total = len(cfg["puntos_calibracion"])
    # La pinza sostiene la ficha con el ArUco: se vuelve a cerrar antes de
    # cada punto, porque el firmware la suelta sola a los 45 s sin órdenes y
    # el recorrido completo dura más que eso.
    try:
        rut = Rutinas.cargar(config=cfg)
        cerrada = None if rut.datos["sin_pinza"] else rut.datos["pinza"]["cerrada"]
    except (ErrorRutina, OSError, ValueError):
        cerrada = None
    for n, p in enumerate(cfg["puntos_calibracion"], 1):
        aviso = [(f"Punto {n}/{total}: {p} mm", (255, 255, 255))]
        _mostrar(cam, cfg, 0.1, aviso + [("moviendo...", (0, 165, 255))])
        if cerrada is not None:
            robot.pinza(cerrada)
        robot.mover(*p)
        _mostrar(cam, cfg, 1.0, aviso + [("asentando...", (255, 255, 255))])
        uv = None
        for _ in range(15):
            ok, frame = cam.read()
            if ok:
                cv2.imshow("calibracion", dibujar_ayudas(frame, cfg, lineas=aviso))
                cv2.waitKey(1)
                uv = vi.detectar_marcador(frame, 0)
                if uv is not None:
                    break
        if uv is None:
            print(f"  sin marcador en {p}, se omite")
            continue
        pares_r.append(p)
        pares_i.append(uv)
        print(f"  {p} mm -> ({uv[0]:.1f}, {uv[1]:.1f}) px")
    if len(pares_r) < 4:
        cam.release()
        cv2.destroyAllWindows()
        raise RuntimeError(f"Solo se vio el ArUco en {len(pares_r)} de {total} puntos (hacen "
                           f"falta 4). Acomoda la cámara con --camara para que vea toda la zona.")
    cal = vi.Calibracion.desde_pares(pares_r, pares_i)
    cal.guardar("calibracion.json")
    print(f"Calibración guardada. Error medio de reproyección: {cal.error_px:.2f} px "
          f"(bien si es menor de 3 px)")
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    ok, frame = cam.read()
    if ok:
        cv2.imshow("calibracion", dibujar_ayudas(frame, cfg, cal, geo, [
            ("Cuadros = puntos medidos. Presiona una tecla", (255, 255, 255))]))
        cv2.waitKey(0)
    cam.release()
    cv2.destroyAllWindows()
    print("Listo. Regresa el tablero a sus topes y revisa con --colores que los "
          "círculos caigan en las celdas.")


# ------------------------------------------------ calibración con clics
# Huecos que se marcan, en orden: (fila, columna) con fila 0 = abajo y
# columna 0 = columna 1 (la más cercana a la pared del robot).
ESQUINAS_CLIC = ((0, 0), (0, 6), (5, 6), (5, 0))
NOMBRES_ESQUINA = ("columna 1, fila de ABAJO", "columna 7, fila de ABAJO",
                   "columna 7, fila de ARRIBA", "columna 1, fila de ARRIBA")


def calibracion_por_clics(geo, clics):
    """Homografía robot (mm, marco de la base) -> imagen (px) con los centros
    de 4 huecos marcados a mano. La posición de cada hueco en mm sale de la
    misma geometría que usa la lectura (x de COL1 grabada, pasos del tablero),
    así que un error en esa geometría se cancela: se muestrea donde se marcó."""
    import vision as vi
    c = geo.centros()
    return vi.Calibracion.desde_pares([c[f, k] for f, k in ESQUINAS_CLIC], clics)


def calibrar_con_clics(cfg):
    """--calibrar-clic: sin marcador ni robot. Clic en el centro de 4 huecos
    de las esquinas; luego se dibujan los 42 huecos para comprobar.
    ENTER = guardar, R = repetir, Q = salir sin guardar."""
    import cv2
    import vision as vi
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    cam = abrir_camara_o_explicar(cfg)
    clics = []

    def al_clic(evento, x, y, *_):
        if evento == cv2.EVENT_LBUTTONDOWN and len(clics) < len(ESQUINAS_CLIC):
            clics.append((float(x), float(y)))

    cv2.namedWindow("calibrar")
    cv2.setMouseCallback("calibrar", al_clic)
    print("Columna 1 = la más cercana a la pared del robot (puede salir a la derecha en la imagen).")
    guardada = False
    while True:
        ok, frame = cam.read()
        if not ok:
            continue
        img = frame.copy()
        for u, v in clics:
            cv2.drawMarker(img, (int(u), int(v)), (0, 255, 0), cv2.MARKER_CROSS, 24, 2)
        if len(clics) < len(ESQUINAS_CLIC):
            lineas = [(f"Clic en el CENTRO del hueco: {NOMBRES_ESQUINA[len(clics)]}", (0, 255, 255)),
                      ("R = empezar de nuevo   Q = salir", (255, 255, 255))]
        else:
            try:
                cal = calibracion_por_clics(geo, clics)
            except ValueError:
                cal = None
            if cal is None:
                lineas = [("Esos 4 clics no sirven (repetidos o en linea): R = repetir", (0, 0, 255))]
            else:
                img = dibujar_ayudas(frame, cfg, cal, geo)
                lineas = [("Los circulos deben caer en el centro de los 42 huecos", (0, 255, 255)),
                          ("ENTER = guardar   R = repetir   Q = salir sin guardar", (255, 255, 255))]
        _texto(img, lineas)
        cv2.imshow("calibrar", img)
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("r"), ord("R")):
            clics.clear()
        elif k in (13, 10) and len(clics) == len(ESQUINAS_CLIC) and cal is not None:
            cal.guardar("calibracion.json")
            print("Calibración guardada en calibracion.json. Revisa la lectura con --colores.")
            guardada = True
            break
        elif k in (ord("q"), ord("Q"), 27):
            print("Salida sin guardar")
            break
    cam.release()
    cv2.destroyAllWindows()
    return guardada


def ver_colores(cfg):
    """Muestra la lectura en vivo sobre la imagen. Tecla C: imprime el H/S/V
    medio de cada celda (para ajustar los rangos de vision.Colores).
    Tecla Q: salir."""
    import cv2
    import vision as vi
    import os
    if not os.path.exists("calibracion.json"):
        print("Todavía no hay calibracion.json: primero python orquestador.py --calibrar")
        return
    cal = vi.Calibracion.cargar("calibracion.json")
    geo = vi.GeometriaTablero(**tablero_real(cfg))
    col = colores_de(cfg)
    cam = abrir_camara_o_explicar(cfg)
    print("C = imprimir H/S/V de cada celda (fila de arriba primero), Q = salir")
    while True:
        ok, frame = cam.read()
        if not ok:
            continue
        t = vi.leer_tablero(frame, cal, geo, col)
        cv2.imshow("tablero", vi.dibujar_lectura(frame, t, cal, geo))
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("c"), ord("C")):
            vi.calibrar_colores(frame, cal, geo, col)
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
    ap.add_argument("--calibrar-clic", action="store_true",
                    help="calibración sin marcador: clic en 4 huecos de las esquinas (sin robot)")
    ap.add_argument("--jugar", type=int, metavar="COL", help="ciclo a ciegas: toma y suelta en COL (1 a 7)")
    ap.add_argument("--rutina", metavar="NOMBRE", help="ejecuta una rutina: HOME, TOMAR_FICHA, COL1..COL7")
    ap.add_argument("--colores", action="store_true", help="lectura en vivo para ajustar colores (sin robot)")
    ap.add_argument("--teclado", action="store_true",
                    help="juego con el robot real pero sin cámara: escribes la columna del humano")
    ap.add_argument("--camara", nargs="?", type=int, const=-1, metavar="N",
                    help="vista en vivo para elegir y acomodar la cámara (sin robot ni "
                         "calibración); N = probar la cámara N")
    a = ap.parse_args()
    cfg = cargar_config()
    if a.camara is not None:
        try:
            ver_camara(cfg, None if a.camara < 0 else a.camara)
        except RuntimeError as e:
            print(e)
        return
    if a.calibrar_clic:
        try:
            calibrar_con_clics(cfg)
        except RuntimeError as e:
            print(e)
        return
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
            nombres = [a.rutina] if a.rutina else [rut.nombre_toma(), f"COL{a.jugar}", "HOME"]
            for nombre in nombres:
                rut.ejecutar(nombre, robot)
            print("Terminado")
        elif a.teclado:
            ref = [None]
            ref[0] = Juego(cfg, robot, lector_simulado(ref), reanudar=preguntar_reanudar)
            print(ref[0].jugar())
        else:
            lector = lector_camara(cfg)
            print(Juego(cfg, robot, lector, reanudar=preguntar_reanudar,
                        operador=lector.operador).jugar())
    except (ErrorRutina, Exception) as e:                  # noqa: BLE001
        print(f"Detenido: {e}")
    finally:
        robot.cerrar()


if __name__ == "__main__":
    main()
