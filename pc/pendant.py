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
import math
import queue
import random
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "u3"))
import cinematica as K
import rutinas as RU
import protocolo as P
from robot import ErrorRobot, Robot, SinRespuesta

# Pose de referencia de SETZERO. DEBE COINCIDIR con ZERO_POSE_Q1_DEG y
# ZERO_POSE_Q2_DEG de src/config.h: brazo horizontal, antebrazo colgando.
POSE_CERO = (0.0, -90.0)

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
        self.rut = self._cargar_rutinas()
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

        # Pruebas del protocolo de la U2 (aqui hay espacio libre)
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
        fg = ttk.LabelFrame(f, text="Pinza (servo MG90S)", padding=6)
        fg.pack(fill="x", pady=(0, 6))
        guardado = self.rut.datos["pinza"]
        self.pinza_abierta = tk.IntVar(value=guardado.get("abierta", 90))
        self.pinza_cerrada = tk.IntVar(value=guardado.get("cerrada", 90))
        self.pinza_libre = tk.IntVar(value=90)
        ttk.Label(fg, text="Ángulo", width=8).grid(row=0, column=0, sticky="w")
        # ±5 para acercarse, ±1 para el último tramo al cerrar sobre la ficha
        for col, d in ((1, -5), (2, -1), (4, +1), (5, +5)):
            ttk.Button(fg, text=f"{d:+d}".replace("-", "−"), width=3,
                       command=lambda d=d: self.paso_pinza(d)).grid(row=0, column=col)
        ttk.Spinbox(fg, from_=0, to=180, increment=1, textvariable=self.pinza_libre, width=4
                    ).grid(row=0, column=3, padx=1, pady=2)
        ttk.Button(fg, text="Mover", width=6, command=lambda: self.mover_pinza(self.pinza_libre, "Mover")
                   ).grid(row=0, column=6, padx=1)
        ttk.Button(fg, text="Soltar", width=6, command=self.soltar_pinza
                   ).grid(row=0, column=7, padx=1)
        fb = ttk.Frame(fg)
        fb.grid(row=1, column=0, columnspan=8, sticky="ew", pady=(2, 4))
        ttk.Button(fb, text="Guardar como ABIERTA", command=lambda: self.guardar_pinza("abierta")
                   ).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(fb, text="Guardar como CERRADA", command=lambda: self.guardar_pinza("cerrada")
                   ).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(fg, text="Probar servo SIN la pinza montada (90→60→90→120)",
                   command=self.probar_servo).grid(row=4, column=0, columnspan=8, sticky="ew", pady=(4, 0))
        ft = ttk.Frame(fg)
        ft.grid(row=6, column=0, columnspan=8, sticky="w", pady=(2, 0))
        ttk.Label(ft, text="Abrir/cerrar en").pack(side="left")
        self.pinza_tiempo = tk.IntVar(value=self.rut.datos["pinza"]["tiempo_ms"])
        ttk.Spinbox(ft, from_=0, to=3000, increment=100, width=5, textvariable=self.pinza_tiempo,
                    command=self._guardar_tiempo_pinza).pack(side="left", padx=2)
        ttk.Label(ft, text="ms (0 = de golpe; más = más suave)").pack(side="left")
        ttk.Label(fg, text="Si zumba fuerte: Soltar al instante y regresa 2-3°. "
                           "Sin órdenes, se suelta solo a los 45 s.",
                  foreground="#666", wraplength=330).grid(row=5, column=0, columnspan=8, sticky="w")
        for fila, (texto, var, accion) in enumerate((
                ("Abierta", self.pinza_abierta, "Abrir"),
                ("Cerrada", self.pinza_cerrada, "Cerrar")), start=2):
            ttk.Label(fg, text=texto, width=8).grid(row=fila, column=0, sticky="w")
            ttk.Label(fg, textvariable=var, width=4, font=("Consolas", 10, "bold")
                      ).grid(row=fila, column=3)
            ttk.Label(fg, text="°").grid(row=fila, column=4, sticky="w")
            ttk.Button(fg, text=accion, width=7, command=lambda v=var, a=accion: self.mover_pinza(v, a)
                       ).grid(row=fila, column=6, padx=2, pady=1)

        # --- Rutinas (U3): HOME, TOMAR_FICHA, COL1..COL7 con sus puntos -------
        fr = ttk.LabelFrame(f, text="Rutinas (programa del robot)", padding=6)
        fr.pack(fill="both", expand=True)
        arriba = ttk.Frame(fr)
        arriba.pack(fill="x")
        self.rut_nombre = tk.StringVar(value="HOME")
        cb = ttk.Combobox(arriba, textvariable=self.rut_nombre, state="readonly", width=14,
                          values=RU.NOMBRES)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda _e: self._refrescar_rutina())
        ttk.Button(arriba, text="▶ Ejecutar rutina", command=self.ejecutar_rutina).pack(side="left", padx=4)
        # Segunda fila: opciones de las rutinas (no caben junto al selector)
        arriba = ttk.Frame(fr)
        arriba.pack(fill="x", pady=(3, 0))
        self.var_sin_pinza = tk.BooleanVar(value=self.rut.datos["sin_pinza"])
        ttk.Checkbutton(arriba, text="Sin pinza", variable=self.var_sin_pinza,
                        command=self._cambiar_sin_pinza).pack(side="left", padx=4)
        self.var_toma_manual = tk.BooleanVar(value=self.rut.datos["toma_manual"])
        ttk.Checkbutton(arriba, text="Toma manual", variable=self.var_toma_manual,
                        command=self._cambiar_toma_manual).pack(side="left", padx=2)
        # Límite de velocidad de TODAS las rutinas (y con ella la aceleración):
        # bajarlo cuida la banda del codo, que patina con los tirones.
        self.var_vel_lim = tk.IntVar(value=self.rut.datos["velocidad"]["limite"])
        ttk.Label(arriba, text="Vel. máx %").pack(side="left", padx=(6, 1))
        ttk.Spinbox(arriba, from_=10, to=100, increment=5, width=4, textvariable=self.var_vel_lim,
                    command=self._cambiar_vel_lim).pack(side="left")
        self.lb_ayuda_rut = ttk.Label(fr, foreground="gray", wraplength=430, justify="left")
        self.lb_ayuda_rut.pack(fill="x", pady=(4, 2))
        self.lst_pasos = tk.Listbox(fr, height=7, font=("Consolas", 9), exportselection=False)
        self.lst_pasos.pack(fill="both", expand=True)
        filas = (
            [("+ MOVJ", lambda: self.agregar_punto("MOVJ")), ("+ MOVL", lambda: self.agregar_punto("MOVL")),
             ("+ Abrir", lambda: self.agregar_pinza("abrir")), ("+ Cerrar", lambda: self.agregar_pinza("cerrar")),
             ("+ Espera", self.agregar_espera)],
            [("Re-grabar", self.regrabar_paso), ("Ir al paso", self.ir_al_paso),
             ("▲", lambda: self.mover_paso(-1)), ("▼", lambda: self.mover_paso(+1)),
             ("Borrar", self.borrar_paso)])
        for fila in filas:
            fb = ttk.Frame(fr)
            fb.pack(fill="x", pady=(3, 0))
            for t, fn in fila:
                ttk.Button(fb, text=t, width=8, command=fn).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(fr, text="Generar COL2 a COL7 desde el punto de soltar de COL1",
                   command=self.generar_columnas).pack(fill="x", pady=(4, 0))
        ttk.Button(fr, text="Corregir cero aquí (el robot está EXACTO en el punto seleccionado)",
                   command=self.corregir_cero).pack(fill="x", pady=(4, 0))
        self.lb_rut = ttk.Label(fr, wraplength=430, justify="left")
        self.lb_rut.pack(fill="x", pady=(3, 0))
        self._refrescar_rutina()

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

    def _operador(self, mensaje):
        """Instruccion OPERADOR de una subrutina: el aviso se muestra en el hilo
        de Tk y la subrutina (en su propio hilo) espera a que se acepte."""
        listo = threading.Event()
        def mostrar():
            messagebox.showinfo("Subrutina", mensaje, parent=self.raiz)
            listo.set()
        self.cola_gui.put(("fn", mostrar))
        listo.wait()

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

    def _tiempo_pinza(self) -> int:
        try:
            return max(0, min(3000, int(self.pinza_tiempo.get())))
        except (tk.TclError, ValueError):
            return 0

    def _guardar_tiempo_pinza(self):
        self.rut.datos["pinza"]["tiempo_ms"] = self._tiempo_pinza()
        self._guardar_rutinas()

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
        """Guarda el angulo actual como abierta o cerrada en u3/rutinas.json,
        que es de donde lo toman las rutinas."""
        try:
            ang = int(self.pinza_libre.get())
        except (tk.TclError, ValueError):
            self.log("✗ Escribe un ángulo entero", "err")
            return
        self.rut.datos["pinza"][cual] = ang
        self._guardar_rutinas()
        (self.pinza_abierta if cual == "abierta" else self.pinza_cerrada).set(ang)
        self.log(f"✓ Pinza {cual} = {ang}° guardada en u3/rutinas.json", "ok")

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
                self.robot.grip(ang, self._tiempo_pinza())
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
            if not pong.firmware_al_dia():
                self.log(f"✗ El ESP32 tiene firmware VIEJO (v{pong.version}; este programa espera "
                         f"v{P.VERSION_FIRMWARE}). Vuelve a flashear: sin eso la pinza no abre ni "
                         f"cierra lento y faltan las últimas correcciones.", "err")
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

    @staticmethod
    def _fuera_de_alcance(x: float, y: float) -> str | None:
        """Explica por que el firmware rechazaria (x, y), antes de mandarlo.
        El firmware sigue siendo el que decide; esto solo da el motivo claro
        en lugar de un FUERA_DE_RANGO generico."""
        r = math.hypot(x, y)
        if r > K.R_MAX_MM:
            return (f"({x:.1f}, {y:.1f}) queda a {r:.1f} mm del hombro y el máximo es "
                    f"{K.R_MAX_MM:.0f}: el brazo ya va casi estirado (L1 + L2 = "
                    f"{K.L1_MM + K.L2_MM:.0f}). Acerca primero X hacia la pared y luego baja.")
        if r < K.R_MIN_EFECTIVO_MM:
            return (f"({x:.1f}, {y:.1f}) queda a {r:.1f} mm del hombro: el codo no se "
                    f"cierra tanto (mínimo {K.R_MIN_EFECTIVO_MM:.0f} mm)")
        if y < K.Y_MIN_MM:
            return f"Y = {y:.1f} queda bajo el piso permitido ({K.Y_MIN_MM:.0f})"
        if x < K.X_MIN_MM:
            return f"X = {x:.1f} queda demasiado cerca de la pared (mínimo {K.X_MIN_MM:.0f})"
        return None

    def jog_cart(self, eje: str, signo: int):
        st = self.est
        if not st or not st.con_cero:
            self.log("✗ El jog cartesiano necesita el cero fijado (SETZERO)", "err")
            return
        d = signo * self.paso_mm.get()
        x, y = (st.x_mm + d, st.y_mm) if eje == "X" else (st.x_mm, st.y_mm + d)
        motivo = self._fuera_de_alcance(x, y)
        if motivo:
            self.log(f"✗ MOVL {eje}{d:+g} mm: {motivo}", "err")
            return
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
        if modo != "Q":
            motivo = self._fuera_de_alcance(a, b)
            if motivo:
                self.log(f"✗ {motivo}", "err")
                return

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
    # Rutinas (U3): cada rutina guarda sus propios puntos, en orden
    # =========================================================================
    AYUDA_RUTINA = {
        "HOME": "Un punto alto y libre donde descansa el robot (usa + MOVJ).",
        "TOMAR_FICHA": "En orden, por ejemplo: + Abrir, acercarse (+ MOVJ), bajar a la ficha "
                       "(+ MOVL), + Cerrar, subir a un lugar seguro (+ MOVL).",
        "TOMAR_MANUAL": "Respaldo del dispensador (marca 'Toma manual'): el robot va a estos "
                        "puntos, abre, TÚ le pones la ficha, confirmas y cierra. Puede quedar "
                        "vacía: entonces recibe la ficha donde esté (en HOME). No pongas "
                        "+ Abrir ni + Cerrar: los hace solo.",
    }
    AYUDA_COL = ("El ÚLTIMO punto es el de SOLTAR (ficha 5 mm sobre el embudo): llega 30 mm "
                 "arriba, baja lento y suelta solo. Los anteriores son puntos de paso.")

    def _cargar_rutinas(self):
        u3 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "u3")
        try:
            with open(os.path.join(u3, "config.json"), encoding="utf-8") as fh:
                cfg = json.load(fh)
        except (OSError, ValueError):
            cfg = {}
        return RU.Rutinas.cargar(config=cfg)

    def _guardar_rutinas(self):
        try:
            self.rut.guardar()
        except OSError as e:
            self.log(f"✗ No se pudo guardar u3/rutinas.json: {e}", "err")

    def _refrescar_rutina(self, seleccion: int | None = None):
        nombre = self.rut_nombre.get()
        pasos = self.rut.pasos(nombre)
        final = self.rut.indice_final(pasos) if nombre.startswith("COL") else None
        self.lst_pasos.delete(0, "end")
        for i, p in enumerate(pasos):
            self.lst_pasos.insert("end", RU.describir(p, i + 1, es_final=(i == final)))
        if not pasos:
            self.lst_pasos.insert("end", "   (vacía: lleva el robot con jog y pulsa + MOVJ o + MOVL)")
        if seleccion is not None and 0 <= seleccion < len(pasos):
            self.lst_pasos.selection_set(seleccion)
            self.lst_pasos.see(seleccion)
        self.lb_ayuda_rut.configure(text=self.AYUDA_RUTINA.get(nombre, self.AYUDA_COL))
        faltan, validar = self.rut.faltantes(), self.rut.por_validar()
        if faltan:
            self.lb_rut.configure(text="Faltan puntos en: " + ", ".join(faltan), foreground="#b00020")
        elif validar:
            self.lb_rut.configure(text="Calculadas, por validar: " + ", ".join(validar)
                                  + " (ve a cada punto, ajústalo con jog y pulsa Re-grabar)",
                                  foreground="#a05a00")
        else:
            self.lb_rut.configure(text="✓ Todas las rutinas tienen sus puntos", foreground="#1b7a1b")

    def _paso_sel(self) -> int | None:
        sel = self.lst_pasos.curselection()
        n = len(self.rut.pasos(self.rut_nombre.get()))
        if not sel or sel[0] >= n:
            return None
        return sel[0]

    def _insertar_paso(self, nombre, paso, despues_de):
        pasos = self.rut.pasos(nombre)
        i = len(pasos) if despues_de is None else despues_de + 1
        pasos.insert(i, paso)
        self._guardar_rutinas()
        if self.rut_nombre.get() == nombre:
            self._refrescar_rutina(i)

    def agregar_punto(self, tipo):
        """Graba la posicion ACTUAL del robot como un paso nuevo, despues del
        paso seleccionado (o al final)."""
        if not self.robot:
            self.log("✗ Primero conecta el robot", "err")
            return
        nombre, despues = self.rut_nombre.get(), self._paso_sel()
        vel = self.vel_movj.get() if tipo == "MOVJ" else self.vel_movl.get()   # en el hilo de Tk
        def tarea():
            st = self.robot.estado()                    # lectura fresca, no la del sondeo
            if not st.con_cero:
                raise ErrorRobot(P.Err.SIN_CERO, P.Cmd.GET_STATUS, "un punto sin cero no significa nada")
            r = self.robot
            paso = RU.paso_punto(tipo, r.pasos_a_grados(st.pasos1), r.pasos_a_grados(st.pasos2),
                                 st.x_mm, st.y_mm, vel)
            self.cola_gui.put(("fn", lambda: self._insertar_paso(nombre, paso, despues)))
            return f"{tipo} ({st.x_mm:.1f}, {st.y_mm:.1f}) en {nombre}"
        self._en_hilo("Grabar punto", tarea)

    def agregar_pinza(self, accion):
        self._insertar_paso(self.rut_nombre.get(), {"tipo": "PINZA", "accion": accion}, self._paso_sel())

    def agregar_espera(self):
        ms = simpledialog.askinteger("Espera", "Milisegundos:", initialvalue=500,
                                     minvalue=50, maxvalue=10000, parent=self.raiz)
        if ms:
            self._insertar_paso(self.rut_nombre.get(), {"tipo": "ESPERA", "ms": ms}, self._paso_sel())

    def regrabar_paso(self):
        """Reemplaza el punto seleccionado por la posicion actual del robot
        (conserva su tipo y velocidad). Asi se validan los puntos calculados."""
        nombre, i = self.rut_nombre.get(), self._paso_sel()
        if i is None or not RU.es_movimiento(self.rut.pasos(nombre)[i]):
            self.log("✗ Selecciona un punto (MOVJ o MOVL) de la lista", "err")
            return
        if not self.robot:
            self.log("✗ Primero conecta el robot", "err")
            return
        viejo = self.rut.pasos(nombre)[i]
        def tarea():
            st = self.robot.estado()
            r = self.robot
            nuevo = RU.paso_punto(viejo["tipo"], r.pasos_a_grados(st.pasos1), r.pasos_a_grados(st.pasos2),
                                  st.x_mm, st.y_mm, viejo["vel"])
            def poner():
                self.rut.pasos(nombre)[i] = nuevo
                self._guardar_rutinas()
                self._refrescar_rutina(i)
            self.cola_gui.put(("fn", poner))
            return f"paso {i + 1} de {nombre} = ({st.x_mm:.1f}, {st.y_mm:.1f})"
        self._en_hilo("Re-grabar", tarea)

    def mover_paso(self, d):
        nombre, i = self.rut_nombre.get(), self._paso_sel()
        pasos = self.rut.pasos(nombre)
        if i is None or not 0 <= i + d < len(pasos):
            return
        pasos[i], pasos[i + d] = pasos[i + d], pasos[i]
        self._guardar_rutinas()
        self._refrescar_rutina(i + d)

    def borrar_paso(self):
        nombre, i = self.rut_nombre.get(), self._paso_sel()
        if i is None:
            self.log("✗ Selecciona un paso de la lista", "err")
            return
        if messagebox.askyesno("Borrar", f"¿Borrar el paso {i + 1} de {nombre}?", parent=self.raiz):
            del self.rut.pasos(nombre)[i]
            self._guardar_rutinas()
            self._refrescar_rutina(min(i, len(self.rut.pasos(nombre)) - 1))

    def _robot_rutinas(self):
        from robot_adapter import RobotSerial
        # latido=False: el hilo de sondeo del pendant ya alimenta el watchdog
        return RobotSerial(robot=self.robot, latido=False)

    def ir_al_paso(self):
        nombre, i = self.rut_nombre.get(), self._paso_sel()
        if i is None or not RU.es_movimiento(self.rut.pasos(nombre)[i]):
            self.log("✗ Selecciona un punto (MOVJ o MOVL) de la lista", "err")
            return
        self._en_hilo(f"Ir al paso {i + 1} de {nombre}",
                      lambda: self.rut.ejecutar_paso(nombre, i, self._robot_rutinas(), log=self.log))

    def ejecutar_rutina(self):
        nombre = self.rut_nombre.get()
        self._en_hilo(f"Rutina {nombre}",
                      lambda: self.rut.ejecutar(nombre, self._robot_rutinas(), log=self.log,
                                                operador=self._operador))

    def generar_columnas(self):
        if not messagebox.askyesno(
                "Generar columnas",
                "Se calcula el punto de SOLTAR de COL2 a COL7 a partir del de COL1 "
                "(28 mm más en X cada una). Si esas columnas ya tenían punto de soltar, "
                "se reemplaza; sus puntos de paso se conservan. ¿Continuar?", parent=self.raiz):
            return
        try:
            hechas, fuera = self.rut.generar_columnas()
        except RU.ErrorRutina as e:
            self.log(f"✗ {e}", "err")
            return
        self._guardar_rutinas()
        self._refrescar_rutina()
        if hechas:
            self.log(f"✓ Calculadas: {', '.join(hechas)}. Valida cada una: Ir al paso, ajusta "
                     f"con jog y Re-grabar.", "ok")
        for f in fuera:
            self.log(f"✗ {f}: el brazo no llega. Acerca el tablero a la pared o súbelo, "
                     f"y vuelve a grabar COL1.", "err")

    def _cambiar_vel_lim(self):
        try:
            v = max(10, min(100, int(self.var_vel_lim.get())))
        except (ValueError, tk.TclError):
            return
        self.rut.datos["velocidad"]["limite"] = v
        self._guardar_rutinas()
        self.log(f"Rutinas: velocidad máxima {v} %")

    CORRECCION_MAX_DEG = 10.0     # más que esto: casi seguro es el punto equivocado

    def corregir_cero(self):
        """Re-cero con un punto grabado como referencia, sin topes ni marcas.

        El punto guardado dice qué ángulos TIENE el brazo cuando la ficha está
        en ese lugar. Si después de 'Ir al paso' la ficha quedó corrida (cero
        mal hecho o la banda patinó), se corrige con jog hasta que quede
        exacta y se le dice al robot: "ahora estás en esos ángulos" (SETZERO
        con los ángulos del punto). Todos los demás puntos quedan alineados."""
        nombre, i = self.rut_nombre.get(), self._paso_sel()
        pasos = self.rut.pasos(nombre)
        if i is None or not RU.es_movimiento(pasos[i]):
            self.log("✗ Selecciona en la lista el punto que usarás de referencia", "err")
            return
        p, st, r = pasos[i], self.est, self.robot
        if not r or not st:
            self.log("✗ Primero conecta el robot", "err")
            return
        if p.get("generado"):
            self.log("✗ Ese punto es calculado, no grabado a mano: usa uno que hayas grabado", "err")
            return
        d1 = p["q1"] - r.pasos_a_grados(st.pasos1)
        d2 = p["q2"] - r.pasos_a_grados(st.pasos2)
        if max(abs(d1), abs(d2)) > self.CORRECCION_MAX_DEG:
            self.log(f"✗ La corrección sería de {d1:+.1f}° / {d2:+.1f}°: demasiado grande. "
                     f"¿Seleccionaste el punto correcto? Si el cero está muy mal, haz SETZERO "
                     f"en la pose de referencia primero.", "err")
            return
        if not messagebox.askyesno(
                "Corregir cero",
                f"¿La ficha está EXACTAMENTE donde debe ir en el paso {i + 1} de {nombre}?\n\n"
                f"El robot pasará a considerar que está en q1 = {p['q1']:.2f}°, q2 = {p['q2']:.2f}° "
                f"(corrección {d1:+.2f}° / {d2:+.2f}°). Todos los puntos quedan alineados "
                f"con este.", parent=self.raiz):
            return
        self._en_hilo("Corregir cero", lambda: (r.fijar_cero(p["q1"], p["q2"]),
                                                f"corregido {d1:+.2f}° / {d2:+.2f}°")[1])

    def _cambiar_toma_manual(self):
        self.rut.datos["toma_manual"] = bool(self.var_toma_manual.get())
        self._guardar_rutinas()
        self._refrescar_rutina()
        self.log("Toma: " + ("MANUAL, el robot espera a que le pongas la ficha (TOMAR_MANUAL)"
                             if self.rut.datos["toma_manual"] else "del dispensador (TOMAR_FICHA)"))

    def _cambiar_sin_pinza(self):
        self.rut.datos["sin_pinza"] = bool(self.var_sin_pinza.get())
        self._guardar_rutinas()
        self.log("Modo sin pinza: " + ("ACTIVADO, el operador pone y suelta la ficha"
                                       if self.rut.datos["sin_pinza"] else "desactivado"))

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
