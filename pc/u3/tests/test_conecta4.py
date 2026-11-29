import os, sys, time, random
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import conecta4 as c4

def test_ganador_horizontal_vertical_diagonal():
    t = c4.tablero_vacio()
    for c in range(4):
        t = c4.soltar(t, c, c4.HUMANO)
    assert c4.ganador(t) == c4.HUMANO
    t = c4.tablero_vacio()
    for _ in range(4):
        t = c4.soltar(t, 6, c4.ROBOT)
    assert c4.ganador(t) == c4.ROBOT
    t = c4.tablero_vacio()
    for c, relleno in enumerate([0, 1, 2, 3]):
        for _ in range(relleno):
            t = c4.soltar(t, c, c4.HUMANO)
        t = c4.soltar(t, c, c4.ROBOT)
    assert c4.ganador(t) == c4.ROBOT

def test_gana_si_puede():
    t = c4.tablero_vacio()
    for c in (0, 1, 2):
        t = c4.soltar(t, c, c4.ROBOT)
    assert c4.mejor_jugada(t, 4) == 3

def test_bloquea():
    t = c4.tablero_vacio()
    for c in (2, 3, 4):
        t = c4.soltar(t, c, c4.HUMANO)
    t = c4.soltar(t, 5, c4.ROBOT)
    assert c4.mejor_jugada(t, 4) == 1

def test_diferencia():
    a = c4.tablero_vacio()
    b = c4.soltar(a, 4, c4.HUMANO)
    assert c4.diferencia(a, b) == (4, c4.HUMANO)
    assert c4.diferencia(a, a) is None
    flot = c4.copiar(a); flot[2][1] = c4.HUMANO
    try:
        c4.diferencia(a, flot); assert False
    except ValueError:
        pass

def test_tiempo_y_contra_aleatorio():
    random.seed(1)
    victorias, tmax = 0, 0.0
    for _ in range(10):
        t = c4.tablero_vacio(); turno = c4.HUMANO
        while not c4.ganador(t) and not c4.lleno(t):
            if turno == c4.HUMANO:
                t = c4.soltar(t, random.choice(c4.columnas_validas(t)), c4.HUMANO)
            else:
                t0 = time.time(); col = c4.mejor_jugada(t, 5); tmax = max(tmax, time.time() - t0)
                t = c4.soltar(t, col, c4.ROBOT)
            turno = c4.ROBOT if turno == c4.HUMANO else c4.HUMANO
        victorias += c4.ganador(t) == c4.ROBOT
    print(f"victorias {victorias}/10, peor tiempo {tmax:.2f} s")
    assert victorias >= 9 and tmax < 5
