"""Puente entre el programa de juego y el robot.

Dos implementaciones con la MISMA interfaz, para que el orquestador y las
subrutinas no sepan si hablan con el robot real o con uno simulado:

    movj(q1, q2, vel)     articular, grados             (marco del hombro)
    movl(x, y, vel)       línea recta, mm                (marco del hombro)
    pinza(grados, ms)     ms = en cuánto tiempo llega (0 = de golpe)
    articulaciones() -> (q1, q2)
    mover(x_base, y_base) para la calibración de la cámara (marco de la BASE)

Todas BLOQUEAN hasta el DONE del ESP32 y lanzan RobotError si el robot rechaza
la orden, no responde o se presiona el paro de emergencia. Nunca se reintenta
un movimiento (regla 10 del proyecto: el robot podría moverse dos veces).

Marcos: el firmware trabaja con el origen en el eje del hombro; la visión y
config.json, con el origen en la base (la mesa, debajo del hombro).
    y_hombro = y_base - 402 mm      (cinematica.base_a_hombro)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cinematica as K  # noqa: E402


class RobotError(RuntimeError):
    pass


class RobotSerial:
    """El robot real, a través de robot.py (protocolo de la U2)."""

    TIMEOUT_MOV_S = 30.0

    def __init__(self, puerto=None, robot=None, latido=True):
        """puerto: abre la conexión. robot: reutiliza una ya abierta (el pendant).
        latido=False cuando otro hilo ya consulta STATUS (el pendant)."""
        import protocolo as P
        from robot import ErrorRobot, Robot, SinRespuesta
        self._P, self._ErrorRobot, self._SinRespuesta = P, ErrorRobot, SinRespuesta
        self.r = robot or Robot.conectar(puerto)
        self.latido = latido
        if robot is None:
            pong = self.r.ping()
            if not pong.firmware_al_dia():
                print(f"AVISO: el ESP32 tiene firmware v{pong.version} y se espera "
                      f"v{P.VERSION_FIRMWARE}: vuelve a flashear (la pinza no hará la rampa).")

    def revisar_listo(self):
        """Antes de jugar: drivers energizados, cero hecho y sin fallos."""
        st = self.r.estado()
        if st.nombre_fallo != "ninguno":
            raise RobotError(f"El robot tiene el fallo {st.nombre_fallo}: corrígelo y manda CLEAR")
        if not st.drivers:
            raise RobotError("Drivers apagados: manda ENABLE desde el pendant")
        if not st.con_cero:
            raise RobotError("Sin cero: pon el brazo en la pose de referencia y manda SETZERO")

    def _esperar(self, seq):
        try:
            self.r.esperar_fin(seq, self.TIMEOUT_MOV_S, latido=self.latido)
        except self._ErrorRobot as e:
            raise RobotError(f"El robot rechazó la orden: {self._P.nombre_error(e.codigo)}") from e
        except self._SinRespuesta as e:
            raise RobotError(f"Sin respuesta del robot: {e}") from e

    def _orden(self, fn, *a, **k):
        try:
            return fn(*a, **k)
        except self._ErrorRobot as e:
            raise RobotError(f"El robot rechazó la orden: {self._P.nombre_error(e.codigo)}") from e
        except self._SinRespuesta as e:
            raise RobotError(f"Sin respuesta del robot: {e}") from e

    def movj(self, q1, q2, vel=40):
        self._esperar(self._orden(self.r.movj, q1, q2, vel=int(vel), avisar=True))

    def movl(self, x, y, vel=15):
        self._esperar(self._orden(self.r.movl, x, y, vel=int(vel), avisar=True))

    def pinza(self, grados, ms=0):
        self._esperar(self._orden(self.r.pinza, int(grados), int(ms), avisar=True))

    def articulaciones(self):
        st = self._orden(self.r.estado)
        return self.r.pasos_a_grados(st.pasos1), self.r.pasos_a_grados(st.pasos2)

    def mover(self, x_base, y_base, vel=60):
        """Para la calibración: línea recta (MOVL) en el marco de la BASE. Recta
        y no MOVJ porque los puntos de calibración están abajo, cerca del piso
        permitido, y la curva de un MOVJ entre ellos se hundiría."""
        self.movl(*K.base_a_hombro(x_base, y_base), vel)

    def cerrar(self):
        self.r.cerrar()


class RobotSimulado:
    """Para probar el orquestador y las subrutinas sin el robot."""

    def __init__(self, verbose=True):
        self.v = verbose
        self.q = (0.0, -90.0)                 # pose de referencia (SETZERO)
        self.historial = []

    def _p(self, txt):
        self.historial.append(txt)
        if self.v:
            print(f"  [robot] {txt}")

    def revisar_listo(self):
        pass

    def movj(self, q1, q2, vel=40):
        self.q = (q1, q2)
        self._p(f"MOVJ q=({q1:.1f}, {q2:.1f})")

    def movl(self, x, y, vel=15):
        self.q = K.inversa(x, y)
        self._p(f"MOVL ({x:.1f}, {y:.1f}) mm")

    def pinza(self, grados, ms=0):
        self._p(f"PINZA {grados}")

    def articulaciones(self):
        return self.q

    def mover(self, x_base, y_base, vel=60):
        self.movl(*K.base_a_hombro(x_base, y_base), vel)

    def cerrar(self):
        pass
