# CLAUDE.md — contexto del proyecto

Firmware de un brazo robótico RR de 2 GDL que juega Conecta 4. Proyecto
universitario de Control de Robots, con tres parciales evaluados.

## Estado

- **Parcial 1** — **entregado y calificado con 10, pero con OTRO firmware.**
  Los NEMA 17 no llegaron a tiempo; se entrego con motorreductores DC
  prestados (GM25-370 ~1:45, encoder Hall, driver TB6612FNG, ESP-32S NodeMCU),
  PID a 200 Hz. Ese firmware vive en la rama `claude/funny-lovelace-jp432u`,
  carpeta `firmware_dc/`, y NO comparte codigo con este. Misma arquitectura
  conceptual: mismo `Setpoint_t`, misma cola, mismas 4 tareas y nucleos.
- **Este firmware (steppers + TB6600)** — es la linea principal desde octubre
  2026. **Validado en el robot montado el 30 oct** (fase 3): JOG, SETZERO,
  MOVJ sincronizado, MOVL, STOP y sostenimiento del hombro horizontal.
- **Parcial 2** (entrega 30 oct 2026) — **implementado el 26 oct.**
  Firmware: `crc16`, `frame` (puros, con tests nativos) y `proto.cpp` dentro
  de TaskComms; la consola de texto sigue disponible (modo dual). PC:
  `pc/protocolo.py`, `pc/robot.py`, `pc/pendant.py`. Verificado de extremo a
  extremo compilando el firmware real contra un simulador del hardware
  (35 casos) y manejando el pendant en una pantalla virtual. La consola de
  texto ya se probo en el robot real; el pendant, en la fase 4 del 30 oct.
- **Parcial 3** — **entregado y calificado con 10 (dic 2026).** Vision
  (calibracion con clics), minimax, pinza MG90S con toma manual asistida,
  paro de emergencia y partida completa contra el profesor. Ver "U3" abajo.

## Plan del Parcial 2 (acordado el 4 oct 2026)

- Linea principal: este firmware, con steppers. Los motores DC hay que
  devolverlos, asi que **no hay plan B con el firmware DC**.
- Plan B real: si la mecanica no esta lista, la demo de la U2 se hace con los
  steppers sueltos en una base con discos indicadores de angulo. La U2 evalua
  el protocolo y que los paquetes validos produzcan movimiento fisico; no
  exige el brazo montado.
- Ruta critica: rehacer las bases mecanicas (el brazo de la U1 era para
  motores de 25 mm; el NEMA 17 con reductor mide 42 mm de lado). La puesta a
  punto electrica en banco va en paralelo, sin esperar a la mecanica.
- Programa de PC: Python + pyserial. Se reutilizara en la U3 (vision con
  OpenCV en Python).
- Material disponible: 2 TB6600, fuente de 24 V, finales de carrera,
  capacitores de 100 uF. Falta: bases mecanicas para los NEMA 17.

| Semana | Banco (usuario) | Codigo | Meta |
|---|---|---|---|
| 1: 5-11 oct | puesta en marcha electrica + bases mecanicas | especificacion del protocolo | MOVJ real |
| 2: 12-18 oct | calibracion: limites, sentidos, TEST | parser binario, CRC, errores, tests nativos | firmware U2 en verde |
| 3: 19-25 oct | integracion | programa de PC en Python | demo completa |
| 4: 26-30 oct | ensayo | documentacion, guion | codigo congelado el 26 |

## Hallazgos del banco (30 oct 2026, robot montado, ESP-32S NodeMCU)

- Cableado OK; DIP 1/16 confirmado (salida a 90 grados exactos).
- Codo giraba al reves: `A2_DIR_HIGH_COUNTS_UP = false`. Hombro bien.
- **El TB6600 baja la corriente a la mitad en reposo**: el hombro subia el
  brazo a horizontal pero, detenido, lo dejaba caer despacio (aun a 2.0 A).
  Con pulsos periodicos se sostiene -> `HOLD_DITHER_*` en config.h: cada
  50 ms, un micropaso alterno a cada eje detenido. Por eso STATUS puede leer
  +-1 micropaso respecto del destino.
- Driver #1 (hombro) a 2.0 A (SW4 ON, SW5 OFF, SW6 OFF); driver #2 a 1.5 A.
- Ambos ejes llegan a 3200 Hz sin rampa; se eligio 1600 Hz como maximo
  (`AXIS_MAX_SPEED_HZ`) y 4000 pasos/s^2 de aceleracion.
- Positivo = antihorario visto de lado con el tablero a la DERECHA.

## Paros en puntos validos (reportado el 31 oct, corregido)

- **Causa principal**: el supervisor vigilaba la posicion actual SIN margen.
  Un destino justo en un borde (y = -250, q1 = 90, q2 = -135, r = 340) es
  valido, pero el redondeo a micropasos y el `HOLD_DITHER` lo sacan un
  micropaso; ~1 s despues saltaba `FUERA_DE_ESPACIO`/`LIMITE_ARTICULAR` con
  el robot quieto, y todo lo siguiente fallaba con `FALLO_ACTIVO` hasta un
  CLEAR. Reproducido en el simulador con el firmware de la demo (9 de 11
  casos fallan) y corregido: `SUPERVISOR_TOL_DEG` 0.5 / `SUPERVISOR_TOL_MM`
  2.0 en config.h. Las ORDENES se siguen validando sin margen.
- El MOVL usa ese mismo margen al partir de la posicion actual.
- El MOVJ ahora valida su curva antes de arrancar (`MOVJ_VALIDATE_SAMPLES`):
  si pasaria bajo la mesa, `FAILED TRAYECTORIA` sin moverse, en vez de
  frenar a medio camino.
- PC: escrituras al puerto serializadas (`_lock_tx` en robot.py) y el hilo de
  sondeo del pendant ya no puede morir (antes, una excepcion lo mataba, se
  acababa el latido y el watchdog frenaba los movimientos largos). Tras un
  ABORTADO, el registro dice el motivo.

## U3 (29 nov 2026): pinza, paro y medidas nuevas

- Medidas del robot montado: L1 = 220 (corregido a 192 el 30 nov, ver abajo),
  L2 = 190 mm (al centro de la ficha),
  H = 402 mm (mesa a eje del hombro), pared en X = -35 mm. Limites nuevos:
  r <= 400, Y >= -380 (22 mm sobre la mesa), punta y codo con X >= -30.
- El firmware sigue en el marco del HOMBRO. La PC (u3) usa el marco de la
  BASE y convierte con `y_hombro = y_base - 402` (`cinematica.base_a_hombro`).
- Pinza: SG90 en GPIO 13 (330 ohm en serie), alimentado por LM2596 a 5.0 V
  con 100 uF junto al servo. `GRIPPER 0x13` (u8 angulo, u16 espera) por la
  cola; consola `GRIP`, `OPEN`, `CLOSE`. Angulos en `GRIP_*_DEG`.
- Paro: hongo NC en GPIO 18 con pull-up INTERNO (no habia 10k ni 100 nF);
  confirmacion por 5 lecturas y 2 ticks seguidos de TaskMotion (10 ms) contra
  el ruido de un servo trabado. Frena con 8x la aceleracion sin
  soltar los motores, rechaza todo con `ERR_PARO_EMERGENCIA` (0x11) y solo
  sale con el hongo liberado + CLEAR. Fallo `FAULT_EMERGENCY` (9).
- ELBOW_UP ya es la solucion de "codo lejos de la pared" para todo punto
  bajo el hombro (test `test_codo_lejos_de_la_pared`).
- Sin finales de carrera: se sigue con SETZERO (pose q1 = 0, q2 = -90). En la
  limpieza del 30 nov se RETIRARON del firmware el homing con interruptores
  (homing.cpp), el comando TEST, los pines 16/17, la API de poses en NVS y
  funciones sin uso (~550 lineas). Los codigos de fallo 1 y 2 y el estado
  REFERENCIANDO quedan reservados: viajan por numero en STATUS.
- Tablero a 140 mm de la pared (col 1 en x = 126, col 7 en x = 294, marco de la
  base); estacion de toma entre la pared y el tablero (x ~ 70, y ~ 199).
- Rutinas FIJAS en `pc/u3/rutinas.json` (`rutinas.py`), editadas en el panel
  Rutinas del pendant: HOME, TOMAR_FICHA, COL1..COL7, cada una con sus puntos
  en orden. En una COL el ultimo punto es el de soltar: llega 30 mm arriba,
  baja lento, suelta y sube. "Generar" calcula COL2..COL7 desde COL1 (+28 mm,
  marcados por validar). Maestro: HOME -> TOMAR_FICHA -> COLn -> HOME. La PC
  revisa cada MOVJ contra la caja del tablero. Modo sin pinza en el mismo json.
  Sobre la estacion la ficha no sube mas de ~260 mm de la mesa.
- Pinza: se calibra desde el pendant (+-5 y +-1 grados y "Guardar como
  ABIERTA / CERRADA"); los angulos viven en `rutinas.json`. El firmware no
  mueve el servo al encender (`GRIP_OPEN_AT_BOOT 0`).
- El SG90 se quemo (29 nov) por quedarse trabado contra el tope zumbando.
  Reemplazo: **MG90S** (engranes de metal, 1 dic). Proteccion nueva:
  `GRIP_AUTO_RELEASE_MS` (45 s sin ordenes de pinza -> servo suelto, aviso
  `EVT PINZA_SUELTA`). En el juego la pinza solo sujeta unos segundos.
- Sin simulador ni PlatformIO en la nube: el firmware se verifica con stubs
  (`-Wall -Wextra -Werror`, core 2.x y 3.x) y los tests nativos.

## Modelo vs robot real (30 nov 2026, medido en el robot)

- Prueba A (q1 = 0 con nivel, q2 = -90): ficha a 227 mm de la pared y 212 de
  la mesa; el modelo decia 255 / 212. La altura cuadra (L2 = 190 y H = 402
  bien), pero L1 + (pared -> eje del hombro) mide 227, no 255.
- Prueba B (q2 = -45): 345 / 252. El antebrazo quedo a ~52 grados bajo la
  horizontal: el codo giro ~38 de los 45 mandados (relacion ~0.85).
- Firmware preparado: `A2_TRANSMISSION_RATIO` en config.h (solo lo usa
  motion.cpp; STATUS, protocolo y PC siguen en grados reales de la
  articulacion) y `WS_R_MAX_MM` ahora se calcula de L1 + L2 - 10 (si quedaba
  por encima de L1 + L2, la inversa aceptaba puntos inalcanzables). Los tests
  de cinematica ya no dependen de L1 (probados con L1 de 192 a 220).
- Pared -> eje del hombro = 35 mm confirmado, asi que **L1 = 192**. Prueba C
  (q2 = -30), tres veces: 375/282, 374/280, 374/280 -> relacion 0.849, 0.838,
  0.838. Las dos poleas tienen los mismos dientes; la relacion es empirica y
  repetible. **Aplicado: `LINK_L1_MM` 192, `A2_TRANSMISSION_RATIO` 0.844,
  margen de R_MAX 5 mm (R_MAX = 377)**. Dispensador (395 de la pared, 320 de
  la mesa) = (360, -82) en el hombro, r = 369, q2 ~ -30. Con L1 = 192 el
  brazo ya no llega al piso de -380: lo mas bajo es y = -377.
- **Verificado en el robot (30 nov, firmware corregido):** prueba C
  (0, -30) -> 393/306 (modelo 391/307); prueba D (20, -90) -> 280/289 (modelo
  280/289): el antebrazo gira con el brazo, **sin acople** hombro-codo. El
  dispensador se alcanza (algo estirado; quedan ~8 mm de radio hasta R_MAX).

## Sin topes y con banda que patina (5 dic 2026)

- No hay tiempo para topes ni marcas. **"Corregir cero aqui"** (pendant,
  panel Rutinas): se elige un punto GRABADO (no calculado), "Ir al paso", se
  corrige con jog hasta que la ficha quede exacta y se manda SETZERO con los
  angulos de ese punto. Re-alinea todos los puntos tras un mal cero o un
  patinazo de la banda. Rechaza correcciones de mas de 10 grados.
- `MOVJ_ACCEL_MIN_PCT` (config.h): la aceleracion del MOVJ se escala con su %
  de velocidad (piso 25 %). Antes un MOVJ lento arrancaba igual de brusco.
- "Vel. max %" del panel Rutinas (`velocidad.limite` en rutinas.json):
  recorta la velocidad de todos los pasos; la bajada lenta no cambia.
- Camara: por defecto exposicion y balance automaticos (imagen normal). Fijos
  solo si con --colores el color cambia entre jugadas.
- Dispensador reimpreso del lado lejano, mas largo y mas alto (recomendado:
  ficha a ~340 de la pared del robot y ~400 de la mesa).

## La fuente estaba en 12 V (6 dic 2026)

- La fuente tiene dos modos (12 V / 5 A y 24 V / 2.5 A) y **se trabajo a 12 V
  desde la U2 sin saberlo**. A 12 V la corriente no alcanza a subir en las
  bobinas al girar: menos par en movimiento -> pasos perdidos (el hombro "se
  soltaba", el codo se iba poco a poco). En 24 V: 23.2 V estables en
  movimiento y el robot regresa a las marcas del cero.
- **Sospecha**: la relacion 0.844 del codo (poleas de dientes iguales) se
  midio a 12 V y podria ser perdida de pasos constante, no mecanica.
  Verificar a 24 V con MOVJ (0, -45): ~361/268 (pared/mesa) = 0.844 es real;
  ~379/288 = la relacion es 1.0. Si cambia: firmware + `python migrar_codo.py
  0.844 1.0` -> ahora `python migrar_puntos.py codo 0.844 1.0` (ajusta q2 de rutinas.json para que cada punto quede en el mismo
  lugar fisico; deja respaldo).
- **Verificado a 24 V (6 dic):** MOVJ (0, -45) -> 361/261. La X cuadra exacta
  con 0.844: la relacion es MECANICA, no era perdida de pasos. No se migra.
  La altura salio 7 mm abajo (268 esperado): con la ficha sujeta como en la
  rutina, L2 podria ser ~195 en vez de 190. Medido en la pose de cero con la
  ficha sujeta: 207 -> **L2 = 195** (config.h y cinematica.py; R_MAX = 382).
  Tras cambiar L1/L2: `python migrar_puntos.py xy` recalcula x, y de cada
  punto de rutinas.json con sus angulos (si no, los MOVL se correrian).

## Movimiento mas suave (6 dic 2026)

- `HOLD_DITHER_MS` 50 -> 200 y por eje, alternando hombro y codo: antes los
  dos ejes daban un micropaso juntos 20 veces/s y agitaban la pinza. Si el
  brazo cede quieto, bajar a 100.
- Pinza con rampa: el u16 de `GRIPPER` ahora es la DURACION del movimiento
  (grado a grado en TaskMotion, EXEC_GRIP) y luego `GRIP_SETTLE_MS`; 0 = de
  golpe. `pinza.tiempo_ms` en rutinas.json (600 por defecto), ajustable en el
  pendant ("Abrir/cerrar en ... ms").
- `PROTO_VERSION` 1 -> 2 por ese cambio de sentido del u16 de GRIPPER. El
  pendant y el orquestador avisan si el ESP32 responde v1 (no se reflasheo):
  con firmware viejo la pinza salta de golpe y solo se retrasa el DONE.

## Calibracion de la camara sin marcador (6 dic 2026)

- `--calibrar-clic`: clic en el centro de 4 huecos de las esquinas del
  tablero; sus mm salen de la misma geometria que usa la lectura (x de COL1
  grabada, pasos 28/24), asi que un error en esa geometria se cancela. Sin
  robot ni impresora. Clics degenerados -> aviso, no guarda.
- La calibracion con el ArUco (`--calibrar`) sigue disponible; la pinza se
  vuelve a cerrar antes de cada punto (auto-soltar de 45 s).
- `--teclado`: partida real sin camara (plan B para evidencia).

## Toma manual (7 dic 2026, vispera de la entrega)

- El dispensador no sostiene la ficha a la salida. Casilla "Toma manual" en
  el panel Rutinas (`toma_manual` en rutinas.json): en vez de TOMAR_FICHA se
  ejecuta TOMAR_MANUAL (sus puntos, o ninguno = recibe en HOME), abre, el
  operador pone la ficha y confirma (Enter / Aceptar) y cierra. TOMAR_FICHA
  queda como respaldo. `faltantes()` solo exige la toma activa.

## Pendientes para la U3

- **La polea del codo patina en ciertas posiciones** (reportado el 30 oct).
  Revisar el diseño mecanico: tension o tensor de la banda, banda dentada
  (GT2) en vez de transmision por friccion, prisionero contra cara plana del
  eje. Mientras patine, el codo pierde la posicion sin que el firmware lo
  sepa (lazo abierto). Banda tensada el 30 nov; la relacion (0.844) ya se
  midio y no hay acople con el hombro (prueba D).

## Convencion del codo (corregida en oct 2026)

`ELBOW_UP` = q2 < 0 = el codo queda fisicamente por encima de la recta
hombro-efector. Es el valor por defecto. Una version anterior tenia las
etiquetas invertidas; la clave NVS paso de `elbow` a `elbow2` para descartar
valores guardados con la convencion vieja. `MOVL` exige que el brazo ya este
en la rama configurada (si no, `ERR MOVL_RAMA`: hacer un `MOVJ` antes).

## Reglas que no se rompen

1. **Nadie mueve motores llamando a funciones.** Todo pasa por
   `xQueueSend(setpointQueue, ...)`. Si para añadir una fuente de comandos
   hace falta tocar `motion.cpp`, el diseño se está rompiendo.
2. **`kinematics.cpp` no incluye `<Arduino.h>`.** Es matemática pura, sin
   efectos secundarios. Eso es lo que permite `pio test -e native`.
3. **Nada de `Serial.print` dentro de `TaskMotion`.** Bloquea cuando el buffer
   de transmisión se llena y desincroniza el lazo. Toda salida va por
   `report_printf`/`report_line`, que serializan con mutex.
4. **Toda tarea cede CPU** con `vTaskDelay` o `vTaskDelayUntil`. Una tarea de
   alta prioridad que no cede dispara el watchdog y reinicia el ESP32.
5. **El paro no se encola.** Va por `sv_request_abort()`. Ver `types.h`.
6. **La posición se guarda en micropasos (`int32_t`)**, nunca en grados.
   44.444 pasos/grado no es entero y el error se acumularía.
7. **Ninguna constante fuera de `config.h`.** Ni un número mágico.
8. **`STOP` mantiene el par de retención.** El brazo es vertical: soltarlo lo
   deja caer. Solo `DISABLE` libera, y avisa.
9. **`frame.cpp` y `crc16.cpp` no incluyen `<Arduino.h>`**, igual que
   `kinematics.cpp`: se prueban en la PC con los mismos vectores que Python.
10. **La PC nunca reintenta sola una orden de movimiento.** Si se perdiera el
    ACK pero la orden se hubiera ejecutado, el robot se moveria dos veces.
11. **TaskMotion no escribe en el puerto**: sus avisos DONE/FAILED van por
    `motionEventQueue` y TaskComms los convierte en tramas.

## Comandos

```bash
pio run                  # compilar el firmware (entorno esp32dev)
pio run -t upload        # flashear
pio device monitor       # consola, 115200 8E1
pio test -e native       # tests de cinematica y de trama, sin hardware
pio run -e bench_motor -t upload   # prueba de banco del cableado

cd pc && python pendant.py                  # teach pendant
cd pc && python -m unittest test_protocolo  # tests del lado de la PC
```

## Hardware

ESP32 DevKit V1 · 2 × NEMA 17 con reductor 5:1 · 2 × TB6600 a 1/16 ·
sin finales de carrera · 44.444 micropasos/grado · l1=192 mm, l2=195 mm · codo con relacion 0.844.

Pines: PUL 25/32, DIR 26/33, ENA 27 (activo bajo), servo 13, hongo de paro 18.

Cableado: PUL-, DIR- y ENA- de los TB6600 al GND del ESP32 (regreso de la
senal). El negativo de la fuente de 24 V NO se une al GND del ESP32: las
entradas son optoacopladas. Micropaso 1/16 = S1 OFF, S2 OFF, S3 ON en la
tabla mas comun; verificarlo con `bench_motor` (tecla 1 = un cuarto de
vuelta exacto de la salida del reductor).

## Cosas que hay que ajustar al montar el mecanismo

Están agrupadas y marcadas en `config.h`:

- `A1_MIN_DEG`, `A1_MAX_DEG`, `A2_MIN_DEG`, `A2_MAX_DEG` — límites reales
- `ZERO_POSE_Q1_DEG`, `ZERO_POSE_Q2_DEG` — la pose de referencia de SETZERO
- `WS_Y_MIN_MM` — altura de la mesa
- `A1_DIR_HIGH_COUNTS_UP`, `A2_DIR_HIGH_COUNTS_UP` — sentido de giro

Al cambiar los límites de `q2`, revisar también el alcance efectivo: el
firmware lo reporta al arrancar (ver README §7).
