"""
pendant.py - Teach pendant del brazo RR (U3: pinza, subrutinas y paro)
=====================================================================

Ejecutar en Windows:      python pendant.py

Nacio en la U2 para hablar con el ESP32 por el protocolo binario; en la U3 es
la herramienta con la que se calibra la pinza, se enseñan los puntos y se
prueban las subrutinas:

  * Jog articular (J1, J2) y cartesiano (X, Y en linea recta), por pasos
  * Ir a una coordenada exacta: angulos (q1, q2) o posicion (X, Y)
  * Estado en vivo: posicion, estado, fallos, cola
  * Puntos enseñados: guardar la pose actual con un nombre, ir a ella
    (se guardan en puntos.json, junto a este archivo)
  * Diagnostico del enlace y panel de INYECCION DE FALLAS para la demo:
    CRC corrupto, trama cortada, fuera de rango, rafagas, desborde, caida
    de la PC

Hilos: la interfaz nunca espera al robot. Cada orden corre en un hilo corto
y el estado se consulta 5 veces por segundo en otro, que ademas hace de
latido para el watchdog del firmware. Los hilos no tocan los widgets: dejan
lo que hay que pintar en una cola que la interfaz vacia cada 100 ms.

Tecla ESC = STOP, desde cualquier parte de la ventana.
"""

from __future__ import annotations

import json
import os
import queue
import random
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "u3"))
import cinematica as K
import protocolo as P
from robot import ErrorRobot, Robot, SinRespuesta

# Pose de referencia de SETZERO. DEBE COINCIDIR con ZERO_POSE_Q1_DEG y
# ZERO_POSE_Q2_DEG de src/config.h: brazo horizontal, antebrazo colgando.
POSE_CERO = (0.0, -90.0)

ARCHIVO_PUNTOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "puntos.json")
PERIODO_ESTADO_S = 0.2
PERIODO_DIAG_S = 1.0


class Pendant:
    def __init__(self, raiz: tk.Tk, fabrica_transporte=None):
        """fabrica_transporte(puerto) -> transporte. Por defecto, el serial
        real; los tests lo sustituyen por el firmware simulado."""
        self.raiz = raiz
        self.fabrica_transporte = fabrica_transporte
        self.robot: Robot | None = None
        self.est: P.Status | None = None
        self.diag: P.Diag | None = None
        self.latido = tk.BooleanVar(value=True)
        # Copia en un bool de Python para el hilo de sondeo: Tkinter no es
        # seguro entre hilos, y leer una variable de Tk desde otro hilo puede
        # bloquearse o lanzar una excepcion que mataria el latido.
        self._latido_activo = True
        self.latido.trace_add("write", lambda *_: setattr(self, "_latido_activo", self.latido.get()))
        self._t_estado = 0.0            # instante del ultimo STATUS recibido
        self._ultimo_error_sondeo = ""
        self.cola_gui: "queue.Queue" = queue.Queue()
        self.puntos = self._cargar_puntos()
        self._vivo = True
        self._pinza_lock = threading.Lock()
        self._pinza_objetivo = None
        self._pinza_ocupada = False

        raiz.title("Teach pendant - Brazo RR 2 GDL (U3)")
        raiz.minsize(1040, 640)
        raiz.bind("<Escape>", lambda e: self.parar())
        raiz.protocol("WM_DELETE_WINDOW", self.salir)
        self._construir()
        raiz.after(100, self._bombear)
        threading.Thread(target=self._sondeo, daemon=True).start()

    # =========================================================================
    # Interfaz
    # =========================================================================
    def _construir(self):
        r = self.raiz
        r.columnconfigure(0, weight=1)
        r.rowconfigure(2, weight=1)

        # --- conexion ---------------------------------------------------------
        fc = ttk.Frame(r, padding=6)
        fc.grid(row=0, column=0, sticky="ew")
        ttk.Label(fc, text="Puerto:").pack(side="left")
        self.cb_puerto = ttk.Combobox(fc, width=12, values=self._puertos())
        self.cb_puerto.pack(side="left", padx=4)
        if self.cb_puerto["values"]:
            self.cb_puerto.current(0)
        ttk.Button(fc, text="↻", width=3,
                   command=lambda: self.cb_puerto.configure(values=self._puertos())).pack(side="left")
        self.bt_conectar = ttk.Button(fc, text="Conectar", command=self.conectar)
        self.bt_conectar.pack(side="left", padx=6)
        self.lb_bus = ttk.Label(fc, text="sin conexión", foreground="gray")
        self.lb_bus.pack(side="left", padx=10)
        self.lb_rtt = ttk.Label(fc, text="")
        self.lb_rtt.pack(side="right")

        # --- cuerpo: tres columnas ----------------------------------------------
        cuerpo = ttk.Frame(r, padding=(6, 0))
        cuerpo.grid(row=1, column=0, sticky="nsew")
        for c in range(3):
            cuerpo.columnconfigure(c, weight=1, uniform="col")

        self._col_estado(ttk.Frame(cuerpo)).grid(row=0, column=0, sticky="nsew", padx=4)
        self._col_jog(ttk.Frame(cuerpo)).grid(row=0, column=1, sticky="nsew", padx=4)
        self._col_puntos(ttk.Frame(cuerpo)).grid(row=0, column=2, sticky="nsew", padx=4)

        # --- registro --------------------------------------------------------------
        fr = ttk.LabelFrame(r, text="Registro", padding=4)
        fr.grid(row=2, column=0, sticky="nsew", padx=10, pady=6)
        fr.columnconfigure(0, weight=1)
        fr.rowconfigure(0, weight=1)
        self.tx_log = tk.Text(fr, height=9, font=("Consolas", 9), state="disabled", wrap="none")
        self.tx_log.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(fr, command=self.tx_log.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tx_log.configure(yscrollcommand=sb.set)
        self.tx_log.tag_configure("err", foreground="#b00020")
        self.tx_log.tag_configure("ok", foreground="#1b6e20")

    def _col_estado(self, f):
        fe = ttk.LabelFrame(f, text="Estado del robot", padding=6)
        fe.pack(fill="x")
        self.v_estado = {}
        for i, (clave, texto) in enumerate([
                ("estado", "Estado"), ("fallo", "Fallo"), ("cero", "Cero fijado"),
                ("drivers", "Drivers"), ("q1", "q1 (hombro)"), ("q2", "q2 (codo)"),
                ("xy", "Efector X, Y"), ("cola", "En cola")]):
            ttk.Label(fe, text=texto + ":").grid(row=i, column=0, sticky="w")
            v = tk.StringVar(value="—")
            lb = ttk.Label(fe, textvariable=v, font=("Consolas", 10, "bold"))
            lb.grid(row=i, column=1, sticky="w", padx=6)
            self.v_estado[clave] = v
            if clave == "fallo":
                self.lb_fallo = lb

        fo = ttk.LabelFrame(f, text="Operación", padding=6)
        fo.pack(fill="x", pady=6)
        for i, (t, fn) in enumerate([("ENABLE", self.habilitar), ("DISABLE", self.liberar),
                                     ("SETZERO", self.fijar_cero), ("CLEAR", self.limpiar)]):
            ttk.Button(fo, text=t, command=fn).grid(row=i // 2, column=i % 2, sticky="ew", padx=2, pady=2)
        fo.columnconfigure((0, 1), weight=1)
        tk.Button(fo, text="STOP  (Esc)", bg="#c62828", fg="white", activebackground="#8e0000",
                  font=("Segoe UI", 14, "bold"), height=2,
                  command=self.parar).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        return f

    def _col_jog(self, f):
        fj = ttk.LabelFrame(f, text="Jog articular (por pasos)", padding=6)
        fj.pack(fill="x")
        self.paso_grados = tk.DoubleVar(value=1.0)
        fp = ttk.Frame(fj)
        fp.grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(fp, text="Paso:").pack(side="left")
        for v in (0.1, 1.0, 5.0, 10.0):
            ttk.Radiobutton(fp, text=f"{v:g}°", value=v, variable=self.paso_grados).pack(side="left")
        for fila, eje, nombre in ((1, 1, "J1 hombro"), (2, 2, "J2 codo")):
            ttk.Label(fj, text=nombre, width=10).grid(row=fila, column=0, sticky="w")
            ttk.Button(fj, text="−", width=6, command=lambda e=eje: self.jog(e, -1)).grid(row=fila, column=1, pady=2)
            ttk.Button(fj, text="+", width=6, command=lambda e=eje: self.jog(e, +1)).grid(row=fila, column=2, pady=2)

        fl = ttk.LabelFrame(f, text="Jog cartesiano (MOVL en línea recta)", padding=6)
        fl.pack(fill="x", pady=6)
        self.paso_mm = tk.DoubleVar(value=5.0)
        fp = ttk.Frame(fl)
        fp.grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(fp, text="Paso:").pack(side="left")
        for v in (0.5, 1.0, 5.0, 10.0):
            ttk.Radiobutton(fp, text=f"{v:g} mm", value=v, variable=self.paso_mm).pack(side="left")
        for fila, eje in ((1, "X"), (2, "Y")):
            ttk.Label(fl, text=f"{eje} ({'horizontal' if eje == 'X' else 'vertical'})", width=14).grid(row=fila, column=0, sticky="w")
            ttk.Button(fl, text="−", width=6, command=lambda e=eje: self.jog_cart(e, -1)).grid(row=fila, column=1, pady=2)
            ttk.Button(fl, text="+", width=6, command=lambda e=eje: self.jog_cart(e, +1)).grid(row=fila, column=2, pady=2)

        fv = ttk.LabelFrame(f, text="Velocidad", padding=6)
        fv.pack(fill="x")
        self.vel_movj = tk.IntVar(value=40)
        self.vel_movl = tk.IntVar(value=15)
        for fila, (t, var) in enumerate((("MOVJ (viajes)", self.vel_movj), ("MOVL (tramos finos)", self.vel_movl))):
            ttk.Label(fv, text=t).grid(row=fila, column=0, sticky="w")
            ttk.Scale(fv, from_=1, to=100, variable=var, orient="horizontal",
                      command=lambda _v, x=var: x.set(round(float(_v)))).grid(row=fila, column=1, sticky="ew", padx=4)
            ttk.Label(fv, textvariable=var, width=4).grid(row=fila, column=2)
        fv.columnconfigure(1, weight=1)

        # --- ir a una coordenada exacta ---------------------------------------
        fc = ttk.LabelFrame(f, text="Ir a coordenada", padding=6)
        fc.pack(fill="x", pady=6)
        self.e_q1, self.e_q2, self.e_x, self.e_y = (tk.StringVar() for _ in range(4))
        for fila, (t1, v1, t2, v2, unidad) in enumerate((("q1", self.e_q1, "q2", self.e_q2, "°"),
                                                         ("X", self.e_x, "Y", self.e_y, "mm"))):
            ttk.Label(fc, text=t1).grid(row=fila, column=0, sticky="e")
            ttk.Entry(fc, textvariable=v1, width=7).grid(row=fila, column=1, padx=2, pady=2)
            ttk.Label(fc, text=t2).grid(row=fila, column=2, sticky="e")
            ttk.Entry(fc, textvariable=v2, width=7).grid(row=fila, column=3, padx=2, pady=2)
            ttk.Label(fc, text=unidad).grid(row=fila, column=4, sticky="w")
        ttk.Button(fc, text="MOVJ a q1, q2", command=lambda: self.ir_a_coordenada("Q")
                   ).grid(row=0, column=5, sticky="ew", padx=2)
        fb = ttk.Frame(fc)
        fb.grid(row=1, column=5, sticky="ew")
        ttk.Button(fb, text="MOVJ", width=6, command=lambda: self.ir_a_coordenada("XYJ")).pack(side="left", padx=1)
        ttk.Button(fb, text="MOVL", width=6, command=lambda: self.ir_a_coordenada("XYL")).pack(side="left", padx=1)
        ttk.Button(fc, text="Copiar la posición actual", command=self.copiar_actual
                   ).grid(row=2, column=0, columnspan=6, sticky="ew", pady=(4, 0))
        ttk.Label(fc, foreground="gray",
                  text=f"Alcance: radio {K.R_MIN_EFECTIVO_MM:.0f}–{K.R_MAX_MM:.0f} mm, "
                       f"Y ≥ {K.Y_MIN_MM:.0f} mm, X ≥ {K.X_MIN_MM:.0f} mm (pared)").grid(row=3, column=0, columnspan=6, sticky="w")
        return f

    def _col_puntos(self, f):
        # --- Pinza (U3) ---------------------------------------------------
        # Calibracion a mano: se mueve el servo de 5 en 5 grados viendo la pinza
        # y se guarda el angulo de abierta y el de cerrada, sean los que sean
        # (el servo no dice donde esta: no hay forma de "leer" la posicion).
        fg = ttk.LabelFrame(f, text="Pinza (servo SG90)", padding=6)
        fg.pack(fill="x", pady=(0, 6))
        guardado = self._leer_pinza()
        self.pinza_abierta = tk.IntVar(value=guardado.get("abierta", 90))
        self.pinza_cerrada = tk.IntVar(value=guardado.get("cerrada", 90))
        self.pinza_libre = tk.IntVar(value=90)
        ttk.Label(fg, text="Ángulo", width=8).grid(row=0, column=0, sticky="w")
        ttk.Button(fg, text="−5", width=4, command=lambda: self.paso_pinza(-5)).grid(row=0, column=1)
        ttk.Spinbox(fg, from_=0, to=180, increment=1, textvariable=self.pinza_libre, width=5
                    ).grid(row=0, column=2, padx=2, pady=2)
        ttk.Button(fg, text="+5", width=4, command=lambda: self.paso_pinza(+5)).grid(row=0, column=3)
        ttk.Button(fg, text="Mover", width=7, command=lambda: self.mover_pinza(self.pinza_libre, "Mover")
                   ).grid(row=0, column=4, padx=2)
        ttk.Button(fg, text="Soltar", width=7, command=self.soltar_pinza
                   ).grid(row=0, column=5, padx=2)
        fb = ttk.Frame(fg)
        fb.grid(row=1, column=0, columnspan=6, sticky="ew", pady=(2, 4))
        ttk.Button(fb, text="Guardar como ABIERTA", command=lambda: self.guardar_pinza("abierta")
                   ).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(fb, text="Guardar como CERRADA", command=lambda: self.guardar_pinza("cerrada")
                   ).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(fg, text="Probar servo (90 → 60 → 90 → 120, y lo suelta)", command=self.probar_servo
                   ).grid(row=4, column=0, columnspan=6, sticky="ew", pady=(4, 0))
        for fila, (texto, var, accion) in enumerate((
                ("Abierta", self.pinza_abierta, "Abrir"),
                ("Cerrada", self.pinza_cerrada, "Cerrar")), start=2):
            ttk.Label(fg, text=texto, width=8).grid(row=fila, column=0, sticky="w")
            ttk.Label(fg, textvariable=var, width=4, font=("Consolas", 10, "bold")
                      ).grid(row=fila, column=2)
            ttk.Label(fg, text="°").grid(row=fila, column=3, sticky="w")
            ttk.Button(fg, text=accion, width=7, command=lambda v=var, a=accion: self.mover_pinza(v, a)
                       ).grid(row=fila, column=4, padx=2, pady=1)

        # --- Subrutinas (U3): programas.json + los puntos de abajo ------------
        fs = ttk.LabelFrame(f, text="Subrutinas (u3/programas.json)", padding=6)
        fs.pack(fill="x", pady=(0, 6))
        self.sub_nombre = tk.StringVar()
        self.sub_n = tk.IntVar(value=4)
        self.cb_sub = ttk.Combobox(fs, textvariable=self.sub_nombre, state="readonly", width=20)
        self.cb_sub.grid(row=0, column=0, padx=2, pady=2)
        ttk.Label(fs, text="col").grid(row=0, column=1)
        ttk.Spinbox(fs, from_=1, to=7, textvariable=self.sub_n, width=3).grid(row=0, column=2, padx=2)
        ttk.Button(fs, text="Ejecutar", command=self.ejecutar_subrutina).grid(row=0, column=3, padx=2)
        ttk.Button(fs, text="↻", width=3, command=self._cargar_subrutinas).grid(row=0, column=4)
        self._cargar_subrutinas()

        fp = ttk.LabelFrame(f, text="Puntos enseñados", padding=6)
        fp.pack(fill="both", expand=True)
        self.lst_puntos = tk.Listbox(fp, height=7, font=("Consolas", 9), exportselection=False)
        self.lst_puntos.pack(fill="both", expand=True)
        self.lb_faltan = ttk.Label(fp, wraplength=420)
        self.lb_faltan.pack(fill="x", pady=(2, 0))
        fb = ttk.Frame(fp)
        fb.pack(fill="x", pady=(4, 0))
        for i, (t, fn) in enumerate([("Guardar pose actual…", self.guardar_punto), ("Borrar", self.borrar_punto),
                                     ("Ir (MOVJ)", lambda: self.ir_a_punto("MOVJ")),
                                     ("Ir (MOVL)", lambda: self.ir_a_punto("MOVL"))]):
            ttk.Button(fb, text=t, command=fn).grid(row=i // 2, column=i % 2, sticky="ew", padx=2, pady=2)
        fb.columnconfigure((0, 1), weight=1)
        self._refrescar_puntos()

        fd = ttk.LabelFrame(f, text="Diagnóstico del enlace", padding=6)
        fd.pack(fill="x", pady=6)
        self.v_diag = tk.StringVar(value="—")
        ttk.Label(fd, textvariable=self.v_diag, font=("Consolas", 9), justify="left").pack(anchor="w")
        fi = ttk.LabelFrame(f, text="Inyección de fallas", padding=6)
        fi.pack(fill="x")
        pruebas = [("CRC corrupto", self.f_crc), ("Trama cortada", self.f_cortada),
                   ("Sin EOF", self.f_sin_eof), ("Fuera de rango", self.f_rango),
                   ("Motor inválido", self.f_motor), ("Cmd desconocido", self.f_cmd),
                   ("Ráfaga 2 KB", self.f_rafaga), ("Desborde", self.f_desborde)]
        for i, (t, fn) in enumerate(pruebas):
            ttk.Button(fi, text=t, command=fn).grid(row=i // 2, column=i % 2, sticky="ew", padx=2, pady=1)
        fi.columnconfigure((0, 1), weight=1)
        ttk.Checkbutton(fi, text="Latido activo (desmarca para simular PC caída)",
                        variable=self.latido).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        return f

    # =========================================================================
    # Infraestructura: hilos, cola de la interfaz, registro
    # =========================================================================
    def _puertos(self):
        try:
            from robot import puertos_disponibles
            return puertos_disponibles()
        except Exception:
            return []

    def log(self, texto: str, tag: str = ""):
        """Seguro desde cualquier hilo."""
        self.cola_gui.put(("log", texto, tag))

    def _bombear(self):
        try:
            while True:
                item = self.cola_gui.get_nowait()
                if item[0] == "log":
                    _, texto, tag = item
                    self.tx_log.configure(state="normal")
                    self.tx_log.insert("end", texto + "\n", tag)
                    self.tx_log.see("end")
                    self.tx_log.configure(state="disabled")
                elif item[0] == "fn":
                    item[1]()
        except queue.Empty:
            pass
        self._pintar_estado()
        if self._vivo:
            self.raiz.after(100, self._bombear)

    def _en_hilo(self, nombre: str, fn, *, requiere=True):
        """Ejecuta una orden sin congelar la ventana y registra el resultado."""
        if requiere and not self.robot:
            self.log(f"✗ {nombre}: primero conecta el robot", "err")
            return
        def tarea():
            try:
                res = fn()
                self.log(f"✓ {nombre}" + (f": {res}" if res else ""), "ok")
            except ErrorRobot as e:
                self.log(f"✗ {nombre}: rechazado por el robot, {P.nombre_error(e.codigo)}", "err")
                self._explicar_fallo(e.codigo)
            except SinRespuesta as e:
                self.log(f"✗ {nombre}: {e}", "err")
            except Exception as e:
                self.log(f"✗ {nombre}: {type(e).__name__}: {e}", "err")
        threading.Thread(target=tarea, daemon=True).start()

    def _cargar_subrutinas(self):
        try:
            with open(self.ARCHIVO_PROGRAMAS, encoding="utf-8") as fh:
                nombres = list(json.load(fh)["subrutinas"])
        except Exception as e:                          # noqa: BLE001
            self.log(f"✗ No se pudo leer u3/programas.json: {e}", "err")
            nombres = []
        self.cb_sub.configure(values=nombres)
        if nombres and self.sub_nombre.get() not in nombres:
            self.sub_nombre.set(nombres[0])

    def _operador(self, mensaje):
        """Instruccion OPERADOR de una subrutina: el aviso se muestra en el hilo
        de Tk y la subrutina (en su propio hilo) espera a que se acepte."""
        listo = threading.Event()
        def mostrar():
            messagebox.showinfo("Subrutina", mensaje, parent=self.raiz)
            listo.set()
        self.cola_gui.put(("fn", mostrar))
        listo.wait()

    def ejecutar_subrutina(self):
        nombre = self.sub_nombre.get()                  # en el hilo de Tk
        try:
            n = int(self.sub_n.get())
        except (tk.TclError, ValueError):
            n = 1
        if not nombre:
            return
        def tarea():
            from programa import Programa
            from robot_adapter import RobotSerial
            u3 = os.path.join(os.path.dirname(ARCHIVO_PUNTOS), "u3")
            with open(os.path.join(u3, "config.json"), encoding="utf-8") as fh:
                cfg = json.load(fh)
            # latido=False: el hilo de sondeo del pendant ya alimenta el watchdog
            robot = RobotSerial(robot=self.robot, latido=False)
            prog = Programa.desde_archivos(robot, cfg, log=self.log, operador=self._operador)
            prog.ejecutar(nombre, n=n)
        self._en_hilo(f"Subrutina {nombre} (col {n})", tarea)

    ARCHIVO_PROGRAMAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "u3", "programas.json")

    def _leer_pinza(self) -> dict:
        try:
            with open(self.ARCHIVO_PROGRAMAS, encoding="utf-8") as fh:
                return json.load(fh).get("pinza", {})
        except Exception:                               # noqa: BLE001
            return {}

    PRUEBA_SERVO = (90, 60, 90, 120)      # grados; 90 es donde ya se vio cerrar
    PRUEBA_SERVO_PAUSA_S = 1.5

    def probar_servo(self):
        """Diagnostico: el servo va a cada angulo, espera 1.5 s y al final queda
        suelto. Si funciona, la pinza abre hacia un lado (60 o 120) y cierra en
        90. Si solo zumba sin moverse, el servo esta danado. Nunca se queda
        trabado mas de 1.5 s."""
        if not self.robot:
            self.log("✗ Primero conecta el robot", "err")
            return
        def tarea():
            try:
                for ang in self.PRUEBA_SERVO:
                    self.log(f"   prueba: servo a {ang}°... observa la pinza")
                    self.robot.grip(ang)
                    time.sleep(self.PRUEBA_SERVO_PAUSA_S)
            finally:
                self.robot.soltar_pinza()
            return "terminada; el servo quedó suelto. ¿Se movió la pinza?"
        self._en_hilo("Prueba del servo", tarea)

    def soltar_pinza(self):
        """Corta la senal del servo: queda suelto y deja de zumbar."""
        self._en_hilo("Pinza: soltar (sin fuerza)", lambda: self.robot.soltar_pinza())

    def paso_pinza(self, d):
        try:
            v = int(self.pinza_libre.get()) + d
        except (tk.TclError, ValueError):
            v = 90
        self.pinza_libre.set(max(0, min(180, v)))
        self.mover_pinza(self.pinza_libre, f"{d:+d}°")

    def guardar_pinza(self, cual):
        """Guarda el angulo actual como abierta o cerrada en u3/programas.json,
        que es de donde lo toman las subrutinas."""
        try:
            ang = int(self.pinza_libre.get())
            with open(self.ARCHIVO_PROGRAMAS, encoding="utf-8") as fh:
                texto = fh.read()
            prog = json.loads(texto)
            prog.setdefault("pinza", {})[cual] = ang
            # Se reescribe solo el bloque "pinza" para no desordenar el archivo
            import re
            bloque = json.dumps(prog["pinza"], indent=4, ensure_ascii=False).replace("\n}", "\n  }")
            nuevo, n = re.subn(r'"pinza":\s*\{[^}]*\}', '"pinza": ' + bloque, texto, count=1)
            if n != 1:
                nuevo = json.dumps(prog, indent=2, ensure_ascii=False) + "\n"
            with open(self.ARCHIVO_PROGRAMAS, "w", encoding="utf-8") as fh:
                fh.write(nuevo)
        except Exception as e:                          # noqa: BLE001
            self.log(f"✗ No se pudo guardar la pinza: {e}", "err")
            return
        (self.pinza_abierta if cual == "abierta" else self.pinza_cerrada).set(ang)
        self.log(f"✓ Pinza {cual} = {ang}° guardada en u3/programas.json", "ok")

    def mover_pinza(self, var, accion):
        """Manda la pinza a un angulo SIN acumular ordenes.

        Cada orden de pinza tarda 0.3 s. Con clics rapidos, antes se formaban
        en la cola del robot y el servo iba varios clics atras de lo que se
        veia en pantalla (y "Guardar como..." guardaba un angulo que el servo
        aun no alcanzaba). Ahora solo hay UNA orden en vuelo: los clics que
        llegan mientras tanto solo cambian el objetivo, y al terminar se manda
        el ultimo. El servo siempre termina en el angulo de la pantalla."""
        try:
            ang = int(var.get())                 # se lee aqui, en el hilo de Tk
        except (tk.TclError, ValueError):
            self.log("✗ Pinza: escribe un ángulo entero de 0 a 180", "err")
            return
        if not self.robot:
            self.log("✗ Pinza: primero conecta el robot", "err")
            return
        with self._pinza_lock:
            self._pinza_objetivo = ang
            if self._pinza_ocupada:
                return                           # el hilo en curso lo recoge
            self._pinza_ocupada = True
        threading.Thread(target=self._hilo_pinza, daemon=True).start()

    def _hilo_pinza(self):
        enviado = None
        while True:
            with self._pinza_lock:
                ang = self._pinza_objetivo
                if ang == enviado:
                    self._pinza_ocupada = False
                    return
            try:
                self.robot.grip(ang)
                self.log(f"✓ Pinza en {ang}°", "ok")
            except ErrorRobot as e:
                self.log(f"✗ Pinza {ang}°: rechazado por el robot, {P.nombre_error(e.codigo)}", "err")
                self._explicar_fallo(e.codigo)
            except Exception as e:                      # noqa: BLE001
                self.log(f"✗ Pinza {ang}°: {e}", "err")
            enviado = ang

    MOTIVOS = {
        "PARO_EMERGENCIA": "se presionó el hongo: libéralo (girándolo) y pulsa CLEAR",
        "ENLACE_PERDIDO": "el watchdog no recibió latido en el plazo: la PC dejó de mandar STATUS",
        "PARO_USUARIO": "se pulsó STOP (Esc); pulsa CLEAR para seguir",
        "FUERA_DE_ESPACIO": "la trayectoria pasó fuera del espacio de trabajo",
        "LIMITE_ARTICULAR": "una articulación pasó su límite",
    }

    def _explicar_fallo(self, codigo: int):
        """Tras un ABORTADO o un FALLO_ACTIVO, pregunta al robot por que y lo
        deja escrito: la proxima vez no hay que adivinar la causa."""
        if codigo == P.Err.PARO_EMERGENCIA:
            self.log("   motivo: paro de emergencia. Libera el hongo (girándolo) y pulsa CLEAR", "err")
            return
        if codigo not in (P.Err.ABORTADO, P.Err.FALLO_ACTIVO) or not self.robot:
            return
        try:
            f = self.robot.estado().nombre_fallo
        except Exception:                               # noqa: BLE001
            return
        if f != "ninguno":
            self.log(f"   motivo: fallo {f}, {self.MOTIVOS.get(f, 'ver STATUS')}", "err")

    def _sondeo(self):
        """Pide STATUS 5 veces por segundo y DIAG una vez por segundo.
        Es tambien el LATIDO del watchdog: si se desmarca 'Latido activo', el
        firmware deja de recibir tramas y para el robot.

        ESTE HILO NO PUEDE MORIR. Si muere, se acaba el latido y el watchdog
        del firmware frena cada movimiento largo: paros "sin motivo" yendo a
        puntos validos. Por eso atrapa CUALQUIER excepcion, la registra una
        vez y sigue."""
        ultimo_diag = 0.0
        seguidos = 0                                   # STATUS perdidos seguidos
        while self._vivo:
            time.sleep(PERIODO_ESTADO_S)
            r = self.robot
            if not r or not self._latido_activo:
                continue
            try:
                self.est = r.estado()
                self._t_estado = time.monotonic()
                self._ultimo_error_sondeo = ""
                seguidos = 0
                if time.monotonic() - ultimo_diag > PERIODO_DIAG_S:
                    self.diag = r.diag()
                    ultimo_diag = time.monotonic()
            except Exception as e:                      # noqa: BLE001 - a proposito
                # Una respuesta perdida suelta es normal (p. ej. en la prueba
                # de desborde); dos seguidas ya acercan al watchdog (1 s).
                seguidos += 1
                if isinstance(e, SinRespuesta) and seguidos < 2:
                    continue
                texto = f"{type(e).__name__}: {e}"
                if texto != self._ultimo_error_sondeo:  # no inundar el registro
                    self._ultimo_error_sondeo = texto
                    self.log(f"⚠ Sondeo de estado: {texto} (el latido sigue intentándolo)", "err")

    def _pintar_estado(self):
        r, st, d = self.robot, self.est, self.diag
        if not r or not st:
            return
        v = self.v_estado
        v["estado"].set(st.nombre_estado)
        v["fallo"].set(st.nombre_fallo)
        self.lb_fallo.configure(foreground="" if st.nombre_fallo == "ninguno" else "#b00020")
        v["cero"].set("sí" if st.con_cero else "NO (haz SETZERO)")
        v["drivers"].set("energizados" if st.drivers else "LIBRES")
        v["q1"].set(f"{r.pasos_a_grados(st.pasos1):+8.2f}°  ({st.pasos1} pasos)")
        v["q2"].set(f"{r.pasos_a_grados(st.pasos2):+8.2f}°  ({st.pasos2} pasos)")
        v["xy"].set(f"{st.x_mm:+7.1f}, {st.y_mm:+7.1f} mm")
        v["cola"].set(f"{st.en_cola}" + ("  (moviendo)" if st.en_movimiento else ""))
        edad = time.monotonic() - self._t_estado
        if self._latido_activo and edad > 1.0:
            self.lb_rtt.configure(text=f"⚠ sin STATUS hace {edad:.0f} s: el latido no llega",
                                  foreground="#b00020")
        else:
            self.lb_rtt.configure(text=f"ida y vuelta {r.rtt_ms:.1f} ms", foreground="")
        if d:
            self.v_diag.set(
                f"tramas OK   {d.ok:6d}    rechazadas {d.rechazadas:5d}\n"
                f"err CRC     {d.crc:6d}    err trama  {d.trama:5d}\n"
                f"err timeout {d.timeout:6d}    desbordes  {d.desborde:5d}\n"
                f"err paridad {d.paridad:6d}\n"
                f"latencia en el ESP32: última {d.lat_ultima_us} µs, máx {d.lat_max_us} µs")

    # =========================================================================
    # Conexion
    # =========================================================================
    def conectar(self):
        if self.robot:
            self.robot.cerrar()
            self.robot, self.est, self.diag = None, None, None
            self.bt_conectar.configure(text="Conectar")
            self.lb_bus.configure(text="sin conexión", foreground="gray")
            self.log("Desconectado")
            return
        puerto = self.cb_puerto.get().strip()
        if not puerto and not self.fabrica_transporte:
            messagebox.showwarning("Puerto", "Elige el puerto COM del ESP32")
            return
        def tarea():
            try:
                if self.fabrica_transporte:
                    r = Robot(self.fabrica_transporte(puerto), al_evento=self.log)
                else:
                    r = Robot.conectar(puerto, al_evento=self.log)
                pong = r.ping()
            except ImportError:
                self.log("✗ Falta pyserial: ejecuta  pip install -r requirements.txt", "err")
                return
            except Exception as e:
                self.log(f"✗ No se pudo conectar en {puerto}: {e}", "err")
                return
            self.robot = r
            sinc = pong.coincide_con_pc()
            def ok():
                self.bt_conectar.configure(text="Desconectar")
                self.lb_bus.configure(
                    text=f"Bus {pong.bus()}  " + ("✓ sincronizado" if sinc else "✗ NO COINCIDE con la PC"),
                    foreground="#1b6e20" if sinc else "#b00020")
            self.cola_gui.put(("fn", ok))
            self.log(f"✓ Conectado en {puerto}: firmware v{pong.version}, bus {pong.bus()}, "
                     f"{pong.pasos_por_vuelta} pasos por vuelta", "ok")
        threading.Thread(target=tarea, daemon=True).start()

    # =========================================================================
    # Operacion
    # =========================================================================
    def habilitar(self): self._en_hilo("ENABLE", lambda: self.robot.habilitar())
    def limpiar(self):   self._en_hilo("CLEAR", lambda: self.robot.limpiar())

    def parar(self):
        self._en_hilo("STOP", lambda: self.robot.parar() or "frena con rampa y mantiene el par; CLEAR para seguir")

    def liberar(self):
        if messagebox.askyesno("DISABLE", "Se liberan los motores: el brazo CAERÁ por gravedad "
                               "y se perderá el cero.\n\n¿Continuar?"):
            self._en_hilo("DISABLE", lambda: self.robot.liberar())

    def fijar_cero(self):
        q1, q2 = POSE_CERO
        if messagebox.askyesno("SETZERO", f"¿El brazo está en la pose de referencia?\n\n"
                               f"q1 = {q1:g}°: brazo horizontal\nq2 = {q2:g}°: antebrazo colgando\n\n"
                               f"Los motores deben estar energizados (ENABLE) para sostenerla."):
            self._en_hilo("SETZERO", lambda: self.robot.fijar_cero(q1, q2))

    def jog(self, eje: int, signo: int):
        g = signo * self.paso_grados.get()
        self._en_hilo(f"JOG J{eje} {g:+g}°", lambda: self.robot.jog(eje, g) and None)

    def jog_cart(self, eje: str, signo: int):
        st = self.est
        if not st or not st.con_cero:
            self.log("✗ El jog cartesiano necesita el cero fijado (SETZERO)", "err")
            return
        d = signo * self.paso_mm.get()
        x, y = (st.x_mm + d, st.y_mm) if eje == "X" else (st.x_mm, st.y_mm + d)
        vel = self.vel_movl.get()                    # se lee aqui, en el hilo de Tk
        self._en_hilo(f"MOVL {eje}{d:+g} mm -> ({x:.1f}, {y:.1f})",
                      lambda: self.robot.movl(x, y, vel=vel) and None)

    # =========================================================================
    # Ir a una coordenada exacta
    # =========================================================================
    def copiar_actual(self):
        """Rellena los cuatro campos con la posicion actual: punto de partida
        comodo para editar solo el valor que se quiere cambiar."""
        st, r = self.est, self.robot
        if not st or not r:
            self.log("✗ Sin estado del robot: conecta primero", "err")
            return
        self.e_q1.set(f"{r.pasos_a_grados(st.pasos1):.2f}")
        self.e_q2.set(f"{r.pasos_a_grados(st.pasos2):.2f}")
        self.e_x.set(f"{st.x_mm:.1f}")
        self.e_y.set(f"{st.y_mm:.1f}")

    def ir_a_coordenada(self, modo: str):
        """modo "Q": MOVJ a (q1, q2).  "XYJ": cinematica inversa en la PC y
        MOVJ, que llega por cualquier camino.  "XYL": MOVL, en linea recta."""
        st = self.est
        if not st or not st.con_cero:
            self.log("✗ Ir a coordenada necesita el cero fijado (SETZERO)", "err")
            return
        try:
            if modo == "Q":
                a, b = float(self.e_q1.get()), float(self.e_q2.get())
            else:
                a, b = float(self.e_x.get()), float(self.e_y.get())
        except ValueError:
            self.log("✗ Escribe números en los campos (punto decimal, no coma)", "err")
            return

        if modo == "XYJ":
            try:
                q1, q2 = K.inversa(a, b, codo_arriba=True)
            except ValueError as e:
                self.log(f"✗ {e}", "err")
                return
            nombre = f"MOVJ a X,Y ({a:.1f}, {b:.1f}) -> q = ({q1:.2f}, {q2:.2f})"
        elif modo == "Q":
            q1, q2 = a, b
            x, y = K.directa(q1, q2)
            nombre = f"MOVJ a q = ({q1:.2f}, {q2:.2f}) -> X,Y = ({x:.1f}, {y:.1f})"
        else:
            nombre = f"MOVL en línea recta a X,Y ({a:.1f}, {b:.1f})"

        vel_j, vel_l = self.vel_movj.get(), self.vel_movl.get()   # en el hilo de Tk
        def tarea():
            r = self.robot
            if modo == "XYL":
                seq = r.movl(a, b, vel=vel_l, avisar=True)
            else:
                seq = r.movj(q1, q2, vel=vel_j, avisar=True)
            r.esperar_fin(seq, timeout=60, latido=False)
            return "llegó"
        self._en_hilo(nombre, tarea)

    # =========================================================================
    # Puntos enseñados
    # =========================================================================
    def _cargar_puntos(self) -> dict:
        try:
            with open(ARCHIVO_PUNTOS, encoding="utf-8") as fh:
                return json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _guardar_archivo(self):
        if os.path.exists(ARCHIVO_PUNTOS):
            os.replace(ARCHIVO_PUNTOS, ARCHIVO_PUNTOS + ".bak")     # copia de seguridad
        with open(ARCHIVO_PUNTOS, "w", encoding="utf-8") as fh:
            json.dump(self.puntos, fh, indent=2, ensure_ascii=False)

    PUNTOS_U3 = ["home", "aprox_toma", "toma", "seguro"] + [f"col{k}" for k in range(1, 8)]

    def _puntos_requeridos(self) -> list[str]:
        """Los puntos que usan las subrutinas del juego, leídos de
        u3/programas.json y u3/config.json (si cambias una subrutina, la
        lista cambia sola)."""
        try:
            from programa import puntos_requeridos
            u3 = os.path.dirname(self.ARCHIVO_PROGRAMAS)
            with open(self.ARCHIVO_PROGRAMAS, encoding="utf-8") as fh:
                prog = json.load(fh)
            with open(os.path.join(u3, "config.json"), encoding="utf-8") as fh:
                sj = json.load(fh).get("subrutinas_juego", {})
            return puntos_requeridos(prog, ["INICIO", sj.get("tomar", "TOMAR_FICHA"),
                                            sj.get("soltar", "SOLTAR_EN_COLUMNA")])
        except Exception:                               # noqa: BLE001
            return self.PUNTOS_U3

    def _refrescar_puntos(self):
        self.lst_puntos.delete(0, "end")
        for nombre, p in self.puntos.items():
            self.lst_puntos.insert("end", f"{nombre[:14]:<14} q({p['q1']:+.1f},{p['q2']:+.1f}) "
                                          f"xy({p['x']:.0f},{p['y']:.0f})")
        requeridos = self._puntos_requeridos()
        faltan = [n for n in requeridos if n not in self.puntos]
        if faltan:
            self.lb_faltan.configure(text="Faltan para jugar: " + ", ".join(faltan), foreground="#b00020")
        else:
            self.lb_faltan.configure(text=f"✓ Están los {len(requeridos)} puntos que usan las subrutinas",
                                     foreground="#1b7a1b")

    def _seleccionado(self) -> str | None:
        sel = self.lst_puntos.curselection()
        if not sel:
            self.log("✗ Selecciona un punto de la lista", "err")
            return None
        return list(self.puntos)[sel[0]]

    def guardar_punto(self):
        if not self.robot:
            self.log("✗ Primero conecta el robot", "err")
            return
        nombre = simpledialog.askstring(
            "Guardar punto", "Nombre del punto. Los que usan las subrutinas de la U3:\n"
            "home, aprox_toma, toma, seguro, col1, col2, ... col7", parent=self.raiz)
        if not nombre:
            return
        nombre = nombre.strip().replace(" ", "_")
        def tarea():
            st = self.robot.estado()                  # lectura fresca, no la del sondeo
            if not st.con_cero:
                raise ErrorRobot(P.Err.SIN_CERO, P.Cmd.GET_STATUS, "un punto sin cero no significa nada")
            r = self.robot
            self.puntos[nombre] = {"q1": round(r.pasos_a_grados(st.pasos1), 3),
                                   "q2": round(r.pasos_a_grados(st.pasos2), 3),
                                   "pasos1": st.pasos1, "pasos2": st.pasos2,
                                   "x": st.x_mm, "y": st.y_mm}
            self._guardar_archivo()
            self.cola_gui.put(("fn", self._refrescar_puntos))
            return f"'{nombre}' en {os.path.basename(ARCHIVO_PUNTOS)}"
        self._en_hilo("Guardar punto", tarea)

    def borrar_punto(self):
        n = self._seleccionado()
        if n and messagebox.askyesno("Borrar", f"¿Borrar el punto '{n}'?"):
            del self.puntos[n]
            self._guardar_archivo()
            self._refrescar_puntos()
            self.log(f"✓ Punto '{n}' borrado", "ok")

    def ir_a_punto(self, modo: str):
        n = self._seleccionado()
        if not n:
            return
        p = self.puntos[n]
        vel_j, vel_l = self.vel_movj.get(), self.vel_movl.get()   # en el hilo de Tk
        def tarea():
            r = self.robot
            if modo == "MOVJ":
                seq = r.movj(p["q1"], p["q2"], vel=vel_j, avisar=True)
            else:
                seq = r.movl(p["x"], p["y"], vel=vel_l, avisar=True)
            # latido=False: el latido lo da el hilo de sondeo, y asi la casilla
            # "Latido activo" puede demostrar el watchdog en plena trayectoria.
            r.esperar_fin(seq, timeout=60, latido=False)
            return f"llegó a '{n}'"
        self._en_hilo(f"{modo} a '{n}'", tarea)

    # =========================================================================
    # Inyeccion de fallas (demo de los criterios de la U2)
    # =========================================================================
    def _crudo(self, nombre: str, construir):
        """construir(seq) -> (bytes, cmd). Espera la respuesta a ese SEQ."""
        def tarea():
            seq = self.robot.reservar_seq()
            datos, cmd = construir(seq)
            self.log(f"-> {nombre}: {datos.hex(' ')}")
            try:
                self.robot.pedir_crudo(datos, seq, cmd)
                return "el robot la ACEPTÓ (no debería)"
            except ErrorRobot as e:
                return f"el robot la rechazó con {P.nombre_error(e.codigo)} y sigue operando"
        self._en_hilo(nombre, tarea)

    def f_crc(self):
        def c(seq):
            t = bytearray(P.construir(seq, P.Cmd.GET_STATUS)); t[4] ^= 0x10
            return bytes(t), P.Cmd.GET_STATUS
        self._crudo("CRC corrupto (1 bit cambiado)", c)

    def f_cortada(self):
        self._crudo("Trama cortada a la mitad",
                    lambda s: (P.construir(s, P.Cmd.JOG, 1, 0, P.pl_jog(100))[:7], P.Cmd.JOG))

    def f_sin_eof(self):
        def c(seq):
            t = bytearray(P.construir(seq, P.Cmd.GET_STATUS)); t[-1] = 0
            return bytes(t), P.Cmd.GET_STATUS
        self._crudo("Trama sin EOF", c)

    def f_rango(self):
        self._crudo("MOVJ a q1 = 999°",
                    lambda s: (P.construir(s, P.Cmd.MOVJ, 0, 0, P.pl_movj(44400, 0, 50)), P.Cmd.MOVJ))

    def f_motor(self):
        self._crudo("JOG al motor 3 (no existe)",
                    lambda s: (P.construir(s, P.Cmd.JOG, 3, 0, P.pl_jog(10)), P.Cmd.JOG))

    def f_cmd(self):
        self._crudo("Comando 0x7E (no existe)", lambda s: (P.construir(s, 0x7E), 0x7E))

    def f_rafaga(self):
        def tarea():
            basura = bytes(random.randrange(256) for _ in range(2048))
            self.robot.escribir_crudo(basura)
            time.sleep(0.4)                           # 2 KB tardan ~180 ms a 115200
            self.robot.ping()
            return "2 KB de basura enviados; el robot responde al PING"
        self._en_hilo("Ráfaga de basura", tarea)

    def f_desborde(self):
        def tarea():
            antes = self.robot.diag().desborde
            self.robot.pausa(800)                     # TaskComms deja de leer 800 ms...
            self.robot.escribir_crudo(bytes(3000))    # ...mientras se inunda el puerto
            time.sleep(1.2)
            despues = self.robot.diag().desborde
            return (f"contador de desbordes {antes} -> {despues}; el firmware descartó, "
                    f"se resincronizó y sigue vivo")
        self._en_hilo("Desborde de buffer", tarea)

    # =========================================================================
    def salir(self):
        self._vivo = False
        if self.robot:
            self.robot.cerrar()
        self.raiz.destroy()


def main():
    raiz = tk.Tk()
    try:
        ttk.Style().theme_use("vista")      # en Windows
    except tk.TclError:
        pass
    Pendant(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    main()
