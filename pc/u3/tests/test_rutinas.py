"""Rutinas fijas (HOME, TOMAR_FICHA, COL1..COL7) con el robot simulado."""
import json, os, sys
AQUI = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(AQUI, ".."))
sys.path.insert(0, os.path.join(AQUI, "..", ".."))
import pytest
import conecta4 as c4
import orquestador as oq
import rutinas as RU
from robot_adapter import RobotSimulado, RobotError

CFG = json.load(open(os.path.join(AQUI, "..", "config.json"), encoding="utf-8"))


def nuevas():
    r = RU.Rutinas.desde_config(CFG)
    r.datos["pinza"] = {"abierta": 90, "cerrada": 40}
    return r


def test_col_llega_arriba_baja_lento_suelta_y_sube():
    r = nuevas(); robot = RobotSimulado(verbose=False)
    p = r.pasos("COL4")[-1]
    r.ejecutar("COL4", robot, log=lambda *a: None)
    arriba = f"MOVL ({p['x']:.1f}, {p['y'] + 30:.1f}) mm"
    abajo = f"MOVL ({p['x']:.1f}, {p['y']:.1f}) mm"
    assert robot.historial == [arriba, abajo, "PINZA 90", arriba]


def test_puntos_de_paso_de_una_columna_van_antes():
    r = nuevas(); robot = RobotSimulado(verbose=False)
    paso = RU.paso_punto("MOVL", 0, 0, 200.0, -120.0, 40)
    r.pasos("COL7").insert(0, paso)
    r.ejecutar("COL7", robot, log=lambda *a: None)
    assert robot.historial[0] == "MOVL (200.0, -120.0) mm"
    assert robot.historial[-2] == "PINZA 90"


def test_tomar_ficha_en_el_orden_grabado():
    r = nuevas(); robot = RobotSimulado(verbose=False)
    r.ejecutar("TOMAR_FICHA", robot, log=lambda *a: None)
    h = robot.historial
    assert h[0] == "PINZA 90" and h[3] == "PINZA 40" and len(h) == 5


def test_generar_columnas_desde_col1():
    r = nuevas()
    p1 = r.pasos("COL1")[-1]
    via = RU.paso_punto("MOVL", 0, 0, 250.0, -100.0, 40)
    r.pasos("COL5").insert(0, via)
    hechas, fuera = r.generar_columnas()
    assert hechas == [f"COL{k}" for k in range(2, 8)] and fuera == []
    for k in range(2, 8):
        pk = r.pasos(f"COL{k}")[-1]
        assert pk["x"] == pytest.approx(p1["x"] + 28 * (k - 1), abs=0.1)
        assert pk["y"] == pytest.approx(p1["y"], abs=0.1)
        assert pk.get("generado")
    assert r.pasos("COL5")[0] == via                       # el punto de paso se conserva
    assert r.por_validar() == [f"COL{k}" for k in range(2, 8)]


def test_generar_sin_col1_avisa():
    r = RU.Rutinas(None, None, CFG)
    with pytest.raises(RU.ErrorRutina, match="COL1"):
        r.generar_columnas()


def test_rutina_vacia_se_detecta_antes_de_mover():
    r = nuevas(); r.datos["rutinas"]["COL5"] = []
    robot = RobotSimulado(verbose=False)
    assert r.faltantes() == ["COL5"]
    with pytest.raises(RU.ErrorRutina, match="COL5"):
        r.ejecutar("COL5", robot, log=lambda *a: None)
    assert robot.historial == []


def test_modo_sin_pinza():
    r = nuevas(); r.datos["sin_pinza"] = True
    robot = RobotSimulado(verbose=False); avisos = []
    r.ejecutar("TOMAR_FICHA", robot, log=lambda *a: None, operador=avisos.append)
    r.ejecutar("COL6", robot, log=lambda *a: None, operador=avisos.append)
    assert not any(h.startswith("PINZA") for h in robot.historial)
    assert any("columna 6" in a for a in avisos)


def test_movj_que_cruzaria_el_tablero_se_rechaza_antes_de_mover():
    r = nuevas(); robot = RobotSimulado(verbose=False)
    toma = r.pasos("TOMAR_FICHA")[2]
    robot.q = (toma["q1"], toma["q2"])          # en la estación, a la altura del tablero
    p4 = r.pasos("COL4")[-1]
    r.datos["rutinas"]["HOME"] = [RU.paso_punto("MOVJ", p4["q1"], p4["q2"], p4["x"], p4["y"], 40)]
    n = len(robot.historial)
    with pytest.raises(RU.ErrorRutina, match="tablero"):
        r.ejecutar("HOME", robot, log=lambda *a: None)
    assert len(robot.historial) == n


def test_las_7_columnas_sin_tocar_el_tablero():
    for n in range(1, 8):
        r = nuevas(); robot = RobotSimulado(verbose=False)
        for nombre in ("HOME", "TOMAR_FICHA", f"COL{n}", "HOME"):
            r.ejecutar(nombre, robot, log=lambda *a: None)


def test_importa_los_puntos_del_sistema_anterior(tmp_path):
    viejos = {n: {"q1": 1.0, "q2": -90.0, "x": 100.0 + i, "y": -150.0}
              for i, n in enumerate(["home", "aprox_toma", "toma", "seguro", "col1", "col3"])}
    (tmp_path / "puntos.json").write_text(json.dumps(viejos))
    r = RU.Rutinas.cargar(str(tmp_path / "rutinas.json"), CFG, str(tmp_path / "puntos.json"))
    assert [p["tipo"] for p in r.pasos("TOMAR_FICHA")] == ["PINZA", "MOVJ", "MOVL", "PINZA", "MOVL"]
    assert r.faltantes() == ["COL2", "COL4", "COL5", "COL6", "COL7"]
    r.guardar()
    assert RU.Rutinas.cargar(str(tmp_path / "rutinas.json"), CFG).pasos("COL3")[0]["x"] == 105.0


def test_columnas_fuera_de_alcance_no_se_generan():
    """30 nov: tablero a 180 mm de la pared. COL1 grabada en (182.7, -192.4)
    -> COL7 en x = 350.7 quedaria a 400 mm del hombro (maximo 377)."""
    r = nuevas()
    r.pasos("COL1")[-1].update(x=182.7, y=-192.4)
    r.pasos("COL7").append(RU.paso_punto("MOVL", 0, 0, 1.0, 1.0, 15, generado=True))
    hechas, fuera = r.generar_columnas()
    assert hechas == ["COL2", "COL3", "COL4", "COL5", "COL6"]
    assert len(fuera) == 1 and fuera[0].startswith("COL7") and "400 mm" in fuera[0]
    assert r.indice_final(r.pasos("COL7")) is None or not r.pasos("COL7")[-1].get("generado")


def test_la_caja_sigue_a_col1_grabada():
    r = nuevas()
    r.pasos("COL1")[-1].update(x=182.7, y=-192.4)
    assert r.caja["x_min"] == pytest.approx(182.7 - 21.0)
    assert r.tablero()["x_col1"] == pytest.approx(182.7)


def test_caja_del_tablero():
    c = RU.caja_tablero({"x_col1": 126.0, "y_fila1": 30.0})
    assert c == {"x_min": 105.0, "x_max": 315.0, "y_max": 182.0}


def test_reanuda_tras_una_pausa():
    """Paro de emergencia a mitad de la toma: PAUSA, el operador corrige y la
    partida sigue hasta el final."""
    class RobotQueFallaUnaVez(RobotSimulado):
        fallo = True
        def pinza(self, g, ms=0):
            if self.fallo and g == 40:
                self.fallo = False
                raise RobotError("PARO_EMERGENCIA")
            super().pinza(g, ms)
    oq.time.sleep = lambda s: None
    import random; random.seed(5)
    robot = RobotQueFallaUnaVez(verbose=False)
    pausas = []; ref = [None]
    ref[0] = oq.Juego(dict(CFG, profundidad_minimax=3), robot,
                      oq.lector_simulado(ref, lambda t: random.choice(c4.columnas_validas(t))),
                      log=lambda *a: None, rutinas=nuevas(),
                      reanudar=lambda e: pausas.append(e) or True)
    assert ref[0].jugar() == "FIN"
    assert pausas == ["TOMA"]


def test_limite_de_velocidad_recorta_todos_los_pasos():
    """5 dic: la banda del codo patina con los tirones. El límite de la rutina
    recorta la velocidad (y, en el firmware, la aceleración) de cada paso."""
    class Grabador(RobotSimulado):
        def __init__(self):
            super().__init__(verbose=False)
            self.vels = []

        def movj(self, q1, q2, vel=40):
            self.vels.append(vel)
            super().movj(q1, q2, vel)

        def movl(self, x, y, vel=15):
            self.vels.append(vel)
            super().movl(x, y, vel)
    r = nuevas()
    r.datos["velocidad"]["limite"] = 30
    robot = Grabador()
    r.ejecutar("TOMAR_FICHA", robot, log=lambda *a: None)
    r.ejecutar("COL4", robot, log=lambda *a: None)
    assert robot.vels and max(robot.vels) <= 30
    assert 15 in robot.vels                       # la bajada lenta no se toca
    assert RU.Rutinas(None, None, CFG).datos["velocidad"]["limite"] == 100


def test_migrar_relacion_del_codo_conserva_el_lugar_fisico():
    """Si la relación del codo pasa de 0.844 a 1.0, cada punto debe seguir en
    el mismo lugar físico: mismos pasos del motor con la relación nueva."""
    import migrar_puntos as M
    r = nuevas()
    antes = [dict(p) for p in r.pasos("COL4") if RU.es_movimiento(p)]
    M.migrar(r.datos, 0.844, 1.0)
    despues = [p for p in r.pasos("COL4") if RU.es_movimiento(p)]
    for a, d in zip(antes, despues):
        assert d["q1"] == a["q1"]
        # pasos del motor desde la pose de referencia: (q2 + 90) / relación
        assert (a["q2"] + 90) / 0.844 == pytest.approx((d["q2"] + 90) / 1.0, abs=1e-2)
    # la pose de referencia no se mueve
    d = {"rutinas": {"X": [RU.paso_punto("MOVJ", 0.0, -90.0, 0, 0, 40)]}}
    M.migrar(d, 0.844, 1.0)
    assert d["rutinas"]["X"][0]["q2"] == -90.0


def test_recalcular_xy_tras_cambiar_l2():
    """6 dic: L2 pasó de 190 a 195. x, y de cada punto se recalculan con sus
    ángulos (lo que el robot tenía al grabar), que no cambian."""
    import migrar_puntos as M
    d = {"rutinas": {"X": [RU.paso_punto("MOVL", 10.0, -95.0, 0.0, 0.0, 40),
                           {"tipo": "PINZA", "accion": "abrir"}]}}
    assert M.recalcular_xy(d) == 1
    p = d["rutinas"]["X"][0]
    x, y = RU.K.directa(10.0, -95.0)
    assert (p["q1"], p["q2"]) == (10.0, -95.0)
    assert p["x"] == pytest.approx(x, abs=0.1) and p["y"] == pytest.approx(y, abs=0.1)


def test_la_pinza_abre_y_cierra_con_su_tiempo():
    """6 dic: la pinza abre y cierra en tiempo_ms (rampa del firmware) para no
    aventar la ficha. Las rutinas mandan ese tiempo en cada orden de pinza."""
    class Grabador(RobotSimulado):
        def __init__(self):
            super().__init__(verbose=False)
            self.pinzas = []

        def pinza(self, g, ms=0):
            self.pinzas.append((g, ms))
    r = nuevas()
    r.datos["pinza"]["tiempo_ms"] = 800
    robot = Grabador()
    r.ejecutar("TOMAR_FICHA", robot, log=lambda *a: None)
    r.ejecutar("COL4", robot, log=lambda *a: None)
    assert robot.pinzas and all(ms == 800 for _, ms in robot.pinzas)
    del r.datos["pinza"]["tiempo_ms"]                  # rutinas.json viejo
    assert r.tiempo_pinza() == RU.TIEMPO_PINZA_MS


def test_toma_manual_respaldo_del_dispensador():
    """7 dic: el dispensador no sostiene la ficha. Con toma_manual el robot no
    va al dispensador: abre, el operador pone la ficha y confirma, y cierra.
    TOMAR_FICHA queda guardada como respaldo."""
    class Grabador(RobotSimulado):
        def __init__(self):
            super().__init__(verbose=False)
            self.pinzas = []

        def pinza(self, g, ms=0):
            self.pinzas.append(g)
            super().pinza(g, ms)
    r = nuevas()
    tomar_ficha = list(r.pasos("TOMAR_FICHA"))
    r.datos["toma_manual"] = True
    r.datos["rutinas"]["TOMAR_FICHA"] = []          # ni siquiera hace falta
    assert "TOMAR_FICHA" not in r.faltantes() and "TOMAR_MANUAL" not in r.faltantes()
    robot, avisos = Grabador(), []
    r.tomar(robot, log=lambda *a: None, operador=avisos.append)
    assert avisos and "ficha" in avisos[0].lower()
    assert robot.pinzas == [r.datos["pinza"]["abierta"], r.datos["pinza"]["cerrada"]]
    assert not any(h.startswith(("MOVJ", "MOVL")) for h in robot.historial)   # recibe donde está
    # con un punto grabado en TOMAR_MANUAL, va primero ahí
    r.pasos("TOMAR_MANUAL").append(RU.paso_punto("MOVJ", 10.0, -100.0, 0, 0, 40))
    robot = Grabador()
    r.tomar(robot, log=lambda *a: None, operador=lambda *a: None)
    assert robot.historial[0].startswith("MOVJ")
    # y desactivada, vuelve el dispensador
    r.datos["toma_manual"] = False
    r.datos["rutinas"]["TOMAR_FICHA"] = tomar_ficha
    assert r.nombre_toma() == "TOMAR_FICHA" and "TOMAR_FICHA" not in r.faltantes()


def test_partida_simulada_con_toma_manual():
    import random
    oq.time.sleep = lambda s: None
    random.seed(7)
    r = nuevas()
    r.datos["toma_manual"] = True
    avisos = []
    ref = [None]
    ref[0] = oq.Juego(dict(CFG, profundidad_minimax=3), RobotSimulado(verbose=False),
                      oq.lector_simulado(ref, lambda t: random.choice(c4.columnas_validas(t))),
                      log=lambda *a: None, rutinas=r, operador=avisos.append)
    assert ref[0].jugar() == "FIN"
    assert avisos and all("ficha" in a.lower() for a in avisos)
