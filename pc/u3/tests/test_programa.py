"""Subrutinas enseñadas y programa maestro, con el robot simulado."""
import json, os, sys
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, ".."))
sys.path.insert(0, os.path.join(AQUI, "..", ".."))
import pytest
import conecta4 as c4
import orquestador as oq
import programa as PG
from robot_adapter import RobotSimulado, RobotError

CFG = json.load(open(os.path.join(AQUI, "..", "config.json"), encoding="utf-8"))
PROG = json.load(open(os.path.join(AQUI, "..", "programas.json"), encoding="utf-8"))
PROG_ARCHIVO = json.load(open(os.path.join(AQUI, "..", "programas.json"), encoding="utf-8"))
PROG["pinza"] = {"abierta": 90, "cerrada": 40}      # el archivo trae 90/90 hasta calibrar la pinza


def programa(robot=None, puntos=None, prog=None):
    robot = robot or RobotSimulado(verbose=False)
    return PG.Programa(robot, prog or PROG, puntos or PG.puntos_desde_config(CFG),
                       PG.caja_tablero(CFG["tablero"]), log=lambda *a: None), robot


def test_jugada_usa_los_puntos_ensenados_de_la_columna():
    p, r = programa()
    p.ejecutar("JUGADA", n=4)
    h = r.historial
    cerrar = h.index(f"PINZA {PROG['pinza']['cerrada']}")
    assert h[0] == f"PINZA {PROG['pinza']['abierta']}"
    assert cerrar > 0 and h[-3] == f"PINZA {PROG['pinza']['abierta']}"   # suelta, sube y vuelve a home
    col4 = p.puntos["col4"]
    assert f"MOVL ({col4['x']:.1f}, {col4['y']:.1f}) mm" in h      # baja exactamente al punto
    assert f"MOVL ({col4['x']:.1f}, {col4['y'] + 30:.1f}) mm" in h # y se aproxima 30 mm arriba


def test_las_7_columnas_sin_tocar_el_tablero():
    for n in range(1, 8):
        p, _ = programa()
        p.ejecutar("INICIO")
        p.ejecutar("JUGADA", n=n)


def test_punto_sin_ensenar_se_detecta_antes_de_mover():
    puntos = PG.puntos_desde_config(CFG)
    del puntos["col5"]
    p, r = programa(puntos=puntos)
    with pytest.raises(PG.ErrorPrograma, match="col5"):
        p.ejecutar("JUGADA", n=5)
    assert r.historial == []                                       # ni un movimiento


def test_movj_que_cruzaria_el_tablero_se_rechaza_antes_de_mover():
    prog = json.loads(json.dumps(PROG))
    # De arriba de la toma directo a la altura de soltar de la columna 4: la
    # curva del MOVJ se hunde y la ficha rozaria la parte de arriba del tablero.
    prog["subrutinas"]["MALA"] = [{"MOVJ": "toma", "dy": 30}, {"MOVJ": "col4"}]
    p, r = programa(prog=prog)
    with pytest.raises(PG.ErrorPrograma, match="tablero"):
        p.ejecutar("MALA")
    assert len(r.historial) == 1                                   # solo el primer MOVJ


def test_caja_del_tablero():
    c = PG.caja_tablero({"x_col1": 126.0, "y_fila1": 30.0})
    assert c == {"x_min": 105.0, "x_max": 315.0, "y_max": 182.0}  # 140 mm de la pared, 172 de alto + 10 de patas


def test_reanuda_tras_una_pausa():
    """Un paro de emergencia a mitad de la toma: la partida queda en PAUSA, el
    operador corrige y la partida sigue hasta el final."""
    class RobotQueFallaUnaVez(RobotSimulado):
        fallo = True
        def pinza(self, g):
            if self.fallo and g == PROG["pinza"]["cerrada"]:
                self.fallo = False
                raise RobotError("PARO_EMERGENCIA")
            super().pinza(g)
    prog = PROG
    oq.time.sleep = lambda s: None
    import random; random.seed(5)
    robot = RobotQueFallaUnaVez(verbose=False)
    p, _ = programa(robot=robot, prog=prog)
    pausas = []
    ref = [None]
    ref[0] = oq.Juego(dict(CFG, profundidad_minimax=3), robot,
                      oq.lector_simulado(ref, lambda t: random.choice(c4.columnas_validas(t))),
                      log=lambda *a: None, programa=p,
                      reanudar=lambda e: pausas.append(e) or True)
    assert ref[0].jugar() == "FIN"
    assert pausas == ["TOMA"]


def test_modo_sin_pinza_pide_al_operador_y_no_usa_el_servo():
    mensajes = []
    robot = RobotSimulado(verbose=False)
    p = PG.Programa(robot, PROG_ARCHIVO, PG.puntos_desde_config(CFG),
                    PG.caja_tablero(CFG["tablero"]), log=lambda *a: None,
                    operador=mensajes.append)
    p.ejecutar("TOMAR_FICHA_MANUAL")
    p.ejecutar("SOLTAR_EN_COLUMNA_MANUAL", n=6)
    assert not any(h.startswith("PINZA") for h in robot.historial)
    assert any("columna 6" in m for m in mensajes)


def test_camino_propio_solo_para_la_columna_que_lo_tiene():
    prog = json.loads(json.dumps(PROG_ARCHIVO))
    prog["subrutinas"]["CAMINO_COL7"] = [{"MOVL": "paso7a"}, {"MOVL": "paso7b"}]
    puntos = PG.puntos_desde_config(CFG)
    puntos["paso7a"] = dict(puntos["seguro"])
    puntos["paso7b"] = dict(puntos["col7"], y=puntos["col7"]["y"] + 60)
    for n, espera_paso in ((7, True), (3, False)):
        robot = RobotSimulado(verbose=False)
        p = PG.Programa(robot, prog, puntos, PG.caja_tablero(CFG["tablero"]), log=lambda *a: None)
        p.ejecutar("SOLTAR_EN_COLUMNA", n=n)
        b = puntos["paso7b"]
        assert (f"MOVL ({b['x']:.1f}, {b['y']:.1f}) mm" in robot.historial) == espera_paso
    # y si falta un punto del camino, se detiene antes de mover
    del puntos["paso7b"]
    p = PG.Programa(RobotSimulado(verbose=False), prog, puntos, PG.caja_tablero(CFG["tablero"]),
                    log=lambda *a: None)
    with pytest.raises(PG.ErrorPrograma, match="paso7b"):
        p.ejecutar("SOLTAR_EN_COLUMNA", n=7)
    assert PG.puntos_requeridos(prog, ["SOLTAR_EN_COLUMNA"]).count("paso7a") == 1
