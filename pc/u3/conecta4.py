"""Lógica de Conecta 4: tablero, reglas y minimax con poda alfa-beta.

Convención del tablero
    tablero[fila][columna], fila 0 = ABAJO, columna 0 = columna 1 del robot
    0 = vacío, 1 = humano, 2 = robot
"""
from __future__ import annotations

import math
import random

FILAS, COLUMNAS = 6, 7
VACIO, HUMANO, ROBOT = 0, 1, 2
ORDEN_CENTRO = [3, 2, 4, 1, 5, 0, 6]   # explorar primero el centro acelera la poda


def tablero_vacio():
    return [[VACIO] * COLUMNAS for _ in range(FILAS)]


def copiar(t):
    return [fila[:] for fila in t]


def columnas_validas(t):
    return [c for c in range(COLUMNAS) if t[FILAS - 1][c] == VACIO]


def fila_libre(t, c):
    for f in range(FILAS):
        if t[f][c] == VACIO:
            return f
    return None


def soltar(t, c, jugador):
    """Devuelve un tablero nuevo con la ficha soltada en la columna c."""
    f = fila_libre(t, c)
    if f is None:
        raise ValueError(f"Columna {c + 1} llena")
    n = copiar(t)
    n[f][c] = jugador
    return n


def ganador(t):
    """Devuelve 1, 2 o 0 si nadie ha ganado."""
    for f in range(FILAS):
        for c in range(COLUMNAS):
            j = t[f][c]
            if j == VACIO:
                continue
            for df, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                ok = True
                for k in range(1, 4):
                    ff, cc = f + df * k, c + dc * k
                    if not (0 <= ff < FILAS and 0 <= cc < COLUMNAS) or t[ff][cc] != j:
                        ok = False
                        break
                if ok:
                    return j
    return 0


def lleno(t):
    return not columnas_validas(t)


def _ventanas(t):
    for f in range(FILAS):
        for c in range(COLUMNAS):
            for df, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                celdas = []
                for k in range(4):
                    ff, cc = f + df * k, c + dc * k
                    if not (0 <= ff < FILAS and 0 <= cc < COLUMNAS):
                        break
                    celdas.append(t[ff][cc])
                if len(celdas) == 4:
                    yield celdas


def evaluar(t, yo=ROBOT):
    """Heurística: ventanas de 4 abiertas y control del centro."""
    rival = HUMANO if yo == ROBOT else ROBOT
    puntos = 3 * sum(1 for f in range(FILAS) if t[f][3] == yo)
    for v in _ventanas(t):
        mios, suyos, vacios = v.count(yo), v.count(rival), v.count(VACIO)
        if mios == 3 and vacios == 1:
            puntos += 5
        elif mios == 2 and vacios == 2:
            puntos += 2
        if suyos == 3 and vacios == 1:
            puntos -= 4
    return puntos


def minimax(t, prof, alfa, beta, maximiza, yo=ROBOT):
    rival = HUMANO if yo == ROBOT else ROBOT
    g = ganador(t)
    if g == yo:
        return None, 1_000_000 + prof        # ganar antes vale más
    if g == rival:
        return None, -1_000_000 - prof
    if lleno(t):
        return None, 0
    if prof == 0:
        return None, evaluar(t, yo)

    validas = [c for c in ORDEN_CENTRO if c in columnas_validas(t)]
    mejor_col = validas[0]
    if maximiza:
        valor = -math.inf
        for c in validas:
            _, v = minimax(soltar(t, c, yo), prof - 1, alfa, beta, False, yo)
            if v > valor:
                valor, mejor_col = v, c
            alfa = max(alfa, valor)
            if alfa >= beta:
                break
    else:
        valor = math.inf
        for c in validas:
            _, v = minimax(soltar(t, c, rival), prof - 1, alfa, beta, True, yo)
            if v < valor:
                valor, mejor_col = v, c
            beta = min(beta, valor)
            if alfa >= beta:
                break
    return mejor_col, valor


def mejor_jugada(t, profundidad=6, yo=ROBOT):
    """Columna (0 a 6) que juega el robot."""
    col, _ = minimax(t, profundidad, -math.inf, math.inf, True, yo)
    return col


def diferencia(antes, despues):
    """Compara dos lecturas del tablero.

    Devuelve (columna, jugador) si hay exactamente una ficha nueva válida,
    o None si no hay cambio, y lanza ValueError si el cambio es imposible
    (más de una ficha, ficha flotando o ficha que desapareció).
    """
    nuevas = []
    for f in range(FILAS):
        for c in range(COLUMNAS):
            if antes[f][c] != despues[f][c]:
                if antes[f][c] != VACIO:
                    raise ValueError(f"Cambió una ficha existente en fila {f + 1}, columna {c + 1}")
                nuevas.append((f, c, despues[f][c]))
    if not nuevas:
        return None
    if len(nuevas) > 1:
        raise ValueError(f"{len(nuevas)} fichas nuevas a la vez")
    f, c, j = nuevas[0]
    if f > 0 and despues[f - 1][c] == VACIO:
        raise ValueError(f"Ficha flotando en fila {f + 1}, columna {c + 1}")
    return c, j


def texto(t):
    s = {VACIO: ".", HUMANO: "H", ROBOT: "R"}
    lineas = [" ".join(s[t[f][c]] for c in range(COLUMNAS)) for f in reversed(range(FILAS))]
    return "\n".join(lineas + ["1 2 3 4 5 6 7"])
