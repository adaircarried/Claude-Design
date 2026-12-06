import os, sys, json, random
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import conecta4 as c4, orquestador as oq
from robot_adapter import RobotSimulado

def test_partidas_simuladas_terminan():
    cfg = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config.json")))
    cfg["profundidad_minimax"] = 4
    oq.time.sleep = lambda s: None
    random.seed(3)
    resultados = []
    for _ in range(5):
        ref = [None]
        azar = lambda t: random.choice(c4.columnas_validas(t))
        ref[0] = oq.Juego(cfg, RobotSimulado(verbose=False), oq.lector_simulado(ref, azar), log=lambda *a: None)
        assert ref[0].jugar() == "FIN"
        resultados.append(c4.ganador(ref[0].t))
    assert resultados.count(c4.ROBOT) >= 4

def test_pausa_si_aparece_ficha_imposible():
    cfg = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config.json")))
    def leer(esperado=None, actual=None):
        t = c4.tablero_vacio(); t[0][0] = c4.HUMANO; t[0][1] = c4.HUMANO   # dos fichas a la vez
        return t
    j = oq.Juego(cfg, RobotSimulado(verbose=False), leer, log=lambda *a: None)
    assert j.jugar() == "PAUSA"


def test_puntos_de_calibracion_alcanzables():
    """30 nov: con L1 = 192 el punto (235, 90) de la rejilla vieja quedaba a
    391 mm del hombro. Los de config.json deben caber en el alcance."""
    import pytest
    import orquestador as o
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config.json")
    o.revisar_puntos_calibracion(json.load(open(ruta, encoding="utf-8"))["puntos_calibracion"])
    with pytest.raises(o.ErrorRutina, match="391 mm"):
        o.revisar_puntos_calibracion([[235, 90], [160, 130], [205, 130], [245, 130]])


def test_modo_teclado_valida_la_columna(monkeypatch, capsys):
    """Plan B (--teclado): el humano escribe su columna; lo inválido se repite."""
    import builtins
    respuestas = iter(["9", "x", "", "4"])
    monkeypatch.setattr(builtins, "input", lambda *a: next(respuestas))

    class J:
        t = c4.tablero_vacio()
    t = oq.lector_simulado([J()])()
    assert t[0][3] == c4.HUMANO and sum(map(sum, t)) == 1
