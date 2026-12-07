"""--camara y --calibrar con una cámara simulada: el cuadro muestra el ArUco
donde está la pinza del robot simulado, a través de una homografía conocida.
La calibración debe recuperarla y la vista en vivo debe guardar su foto."""
import json
import os
import sys

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import orquestador as oq  # noqa: E402
from robot_adapter import RobotSimulado  # noqa: E402  (pone pc/ en sys.path)
import cinematica as K  # noqa: E402

AQUI = os.path.dirname(os.path.abspath(__file__))
SRC = np.float32([[130, 100], [360, 100], [360, 290], [130, 290]])        # mm, base
DST = np.float32([[180, 660], [1100, 630], [1040, 70], [240, 100]])       # px
H = cv2.getPerspectiveTransform(SRC, DST)


def r2i(pts):
    return cv2.perspectiveTransform(np.float64(pts).reshape(-1, 1, 2), H).reshape(-1, 2)


def cuadro_con_marcador(centro_mm, lado_mm=20):
    img = np.full((720, 1280, 3), 235, np.uint8)
    m = cv2.aruco.generateImageMarker(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), 0, 200)
    m = cv2.copyMakeBorder(m, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    x, y = centro_mm
    h = lado_mm * 280 / 200 / 2
    dst = np.float32(r2i([[x - h, y + h], [x + h, y + h], [x + h, y - h], [x - h, y - h]]))
    W = cv2.getPerspectiveTransform(np.float32([[0, 0], [279, 0], [279, 279], [0, 279]]), dst)
    warp = cv2.warpPerspective(cv2.cvtColor(m, cv2.COLOR_GRAY2BGR), W, (1280, 720))
    mask = cv2.warpPerspective(np.full((280, 280), 255, np.uint8), W, (1280, 720))
    img[mask > 0] = warp[mask > 0]
    return img


class CamaraFalsa:
    def __init__(self, robot):
        self.robot = robot

    def isOpened(self):
        return True

    def set(self, *a):
        return True

    def read(self):
        xb, yb = K.hombro_a_base(*K.directa(*self.robot.articulaciones()))
        return True, cuadro_con_marcador((xb, yb))

    def release(self):
        pass


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    cfg = json.load(open(os.path.join(AQUI, "..", "config.json"), encoding="utf-8"))
    robot = RobotSimulado(verbose=False)
    robot.mover(180, 250)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(oq, "abrir_camara", lambda c: CamaraFalsa(robot))
    monkeypatch.setattr(cv2, "imshow", lambda *a: None)
    monkeypatch.setattr(cv2, "destroyAllWindows", lambda: None)
    return cfg, robot


def test_calibrar_recupera_la_homografia(entorno, monkeypatch):
    cfg, robot = entorno
    teclas = iter([ord(" ")])                       # ESPACIO para empezar
    monkeypatch.setattr(cv2, "waitKey", lambda *a: next(teclas, 255))
    oq.calibrar(cfg, robot)
    import vision as vi
    cal = vi.Calibracion.cargar("calibracion.json")
    assert cal.error_px < 1.0
    # Un punto que no se usó al calibrar cae donde la homografía real dice
    assert np.allclose(cal.robot_a_imagen([[250, 160]])[0], r2i([[250, 160]])[0], atol=2.0)
    assert sum(h.startswith("MOVL") for h in robot.historial) == 1 + len(cfg["puntos_calibracion"])
    # la pinza se vuelve a cerrar antes de cada punto (auto-soltar de 45 s)
    assert sum(h.startswith("PINZA") for h in robot.historial) == len(cfg["puntos_calibracion"])


def test_calibrar_se_cancela_sin_mover(entorno, monkeypatch):
    cfg, robot = entorno
    monkeypatch.setattr(cv2, "waitKey", lambda *a: ord("q"))
    n = len(robot.historial)
    oq.calibrar(cfg, robot)
    assert len(robot.historial) == n and not os.path.exists("calibracion.json")


def test_vista_en_vivo_guarda_foto(entorno, monkeypatch):
    cfg, _ = entorno
    teclas = iter([255, ord("f"), ord("q")])
    monkeypatch.setattr(cv2, "waitKey", lambda *a: next(teclas))
    oq.ver_camara(cfg)
    assert os.path.exists("camara.png")


def test_camara_que_no_abre_se_explica(entorno, monkeypatch):
    cfg, _ = entorno

    class Muerta(CamaraFalsa):
        def read(self):
            return False, None
    monkeypatch.setattr(oq, "abrir_camara", lambda c: Muerta(None))
    monkeypatch.setattr(oq, "buscar_camaras", lambda maximo=5: [(1, 1280, 720)])
    with pytest.raises(RuntimeError, match="Cámaras que sí funcionan: 1"):
        oq.ver_camara(cfg)


def test_cambiar_de_camara_y_guardarla(entorno, monkeypatch):
    """Laptop: la 0 es la integrada. N pasa a la siguiente que dé imagen y G la
    deja guardada en config_local.json, que cargar_config aplica encima."""
    cfg, robot = entorno
    abiertas = []

    def abrir(c):
        abiertas.append(c["camara"])
        return CamaraFalsa(robot)
    monkeypatch.setattr(oq, "abrir_camara", abrir)
    monkeypatch.setattr(oq, "buscar_camaras", lambda maximo=5: [(0, 1280, 720), (1, 1280, 720)])
    teclas = iter([ord("n"), ord("g"), ord("q")])
    monkeypatch.setattr(cv2, "waitKey", lambda *a: next(teclas))
    oq.ver_camara(dict(cfg, camara=0))
    assert abiertas == [0, 1]
    assert json.load(open("config_local.json"))["camara"] == 1
    json.dump(cfg, open("config.json", "w"))
    assert oq.cargar_config()["camara"] == 1


def test_ajustar_luz_y_guardar(entorno, monkeypatch):
    """La imagen salía muy oscura con la exposición fija de -6: + la aclara,
    W cambia el balance y G guarda todo para las siguientes corridas."""
    cfg, _ = entorno
    teclas = iter([ord("+"), ord("+"), ord("w"), ord("g"), ord("q")])
    monkeypatch.setattr(cv2, "waitKey", lambda *a: next(teclas))
    oq.ver_camara(cfg)
    aj = json.load(open("config_local.json"))["camara_ajustes"]
    assert aj["exposicion"] == -3 and aj["balance_blancos_K"] == 3000
    assert oq.ajustes_camara(dict(cfg, camara_ajustes=aj))["exposicion"] == -3


def test_calibrar_con_clics(entorno, monkeypatch):
    """Sin marcador: clic en 4 huecos de las esquinas. Los 42 huecos deben caer
    donde la homografía real los pone, y ENTER guarda calibracion.json."""
    import vision as vi
    cfg, robot = entorno
    geo = vi.GeometriaTablero(**oq.tablero_real(cfg))
    reales = [tuple(r2i([geo.centros()[f, k]])[0]) for f, k in oq.ESQUINAS_CLIC]
    cal = oq.calibracion_por_clics(geo, reales)
    todos = geo.centros().reshape(-1, 2)
    assert np.allclose(cal.robot_a_imagen(todos), r2i(todos), atol=0.5)

    # La ventana: 4 clics (con uno de más que se ignora), R para repetir,
    # otros 4 clics y ENTER.
    cb = {}
    monkeypatch.setattr(cv2, "namedWindow", lambda *a: None)
    monkeypatch.setattr(cv2, "setMouseCallback", lambda w, f: cb.setdefault("f", f))
    # 5 clics en el mismo punto: no hay homografía; ENTER no debe guardar
    acciones = iter([lambda: [cb["f"](cv2.EVENT_LBUTTONDOWN, 1, 1) for _ in range(5)], 13, ord("r")] +
                    [lambda p=p: cb["f"](cv2.EVENT_LBUTTONDOWN, p[0], p[1]) for p in reales] +
                    [13])

    def tecla(*a):
        x = next(acciones)
        if callable(x):
            x()
            return 255
        return x
    monkeypatch.setattr(cv2, "waitKey", tecla)
    assert oq.calibrar_con_clics(cfg)
    guardada = vi.Calibracion.cargar("calibracion.json")
    assert np.allclose(guardada.robot_a_imagen(todos), r2i(todos), atol=1.0)


def test_operador_confirma_en_la_ventana_de_la_camara(entorno, monkeypatch):
    """7 dic (entrega): la ficha manual se confirmaba en la terminal y la
    ventana se quedaba 'sin responder'. Ahora ENTER o ESPACIO en la ventana."""
    import vision as vi
    cfg, _ = entorno
    pr = cfg["puntos_calibracion"]
    vi.Calibracion.desde_pares(pr, r2i(pr)).guardar("calibracion.json")
    teclas = iter([255, 255, 13])
    monkeypatch.setattr(cv2, "waitKey", lambda *a: next(teclas))
    leer = oq.lector_camara(cfg)
    assert leer.operador("Pon la ficha ROJA en la pinza") == ""
    with pytest.raises(StopIteration):          # consumió las tres teclas
        next(teclas)
