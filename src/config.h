/* =============================================================================
 * config.h  -  Constantes de configuracion del brazo RR de 2 GDL
 * =============================================================================
 *
 * TODO LO AJUSTABLE VIVE AQUI. Ningun otro archivo debe tener numeros magicos.
 *
 * Este archivo NO incluye <Arduino.h> a proposito: kinematics.cpp lo incluye y
 * se compila tambien para el entorno "native" (tests en la PC, sin ESP32).
 * Si agregas algo dependiente de Arduino aqui, rompes los tests unitarios.
 * ---------------------------------------------------------------------------*/

#pragma once
#include <stdint.h>

/* ===========================================================================
 * 1. ASIGNACION DE PINES  (ESP32 DevKit V1 / ESP32-WROOM-32)
 * ===========================================================================
 * Restricciones respetadas:
 *   - GPIO 6..11  -> conectados a la flash SPI, INUTILIZABLES.
 *   - GPIO 34..39 -> solo entrada, SIN pull-up interno (no sirven para el
 *                    hongo de paro, que usa el pull-up interno).
 *   - GPIO 0,2,12,15 -> pines de arranque (strapping). GPIO 12 es el mas
 *                    peligroso: si esta en alto al arrancar, el ESP32 fija el
 *                    voltaje de la flash en 1.8 V y no bootea. Ninguno se usa.
 *   - GPIO 1 (TX) y 3 (RX) -> consola serial, no tocar.
 * -------------------------------------------------------------------------*/
#define PIN_A1_PUL          25      /* Motor 1 (hombro) - pulso            */
#define PIN_A1_DIR          26      /* Motor 1 (hombro) - direccion        */
#define PIN_A2_PUL          32      /* Motor 2 (codo)   - pulso            */
#define PIN_A2_DIR          33      /* Motor 2 (codo)   - direccion        */
#define PIN_ENABLE          27      /* ENA compartido, ACTIVO EN BAJO      */
#define PIN_GRIPPER_SERVO   13      /* SG90 de la pinza (U3), via 330 ohm   */
#define PIN_ESTOP           18      /* Hongo de paro, contacto NC a GND (U3).
                                       Los candidatos 27/32/33 ya estaban
                                       ocupados por ENA y el codo.          */

/* ===========================================================================
 * 2. RESOLUCION DE LA TRANSMISION
 * ===========================================================================
 *   200 pasos/vuelta (motor 1.8 deg)  x  5 (reductor)  x  16 (micropaso)
 *   = 16000 micropasos por vuelta de ARTICULACION
 *   = 44.4444... micropasos por grado de articulacion
 *
 * OJO: 44.444 NO es entero. Por eso la posicion se guarda SIEMPRE en
 * micropasos (int32_t) y los grados son solo la representacion de entrada y
 * salida. Si acumularas movimientos relativos en grados, el error de redondeo
 * se sumaria movimiento a movimiento hasta desalinear el brazo.
 * -------------------------------------------------------------------------*/
#define MOTOR_STEPS_PER_REV     200.0f
#define GEARBOX_RATIO           5.0f
#define MICROSTEPS              16.0f
#define STEPS_PER_JOINT_REV     (MOTOR_STEPS_PER_REV * GEARBOX_RATIO * MICROSTEPS) /* 16000 */
#define STEPS_PER_DEG           (STEPS_PER_JOINT_REV / 360.0f)                     /* 44.4444 */
#define DEG_PER_STEP            (1.0f / STEPS_PER_DEG)                             /* 0.0225 deg */

/* TRANSMISION DEL CODO (30 nov). Grados que gira la ARTICULACION del codo por
 * cada grado que gira la salida del reductor de su motor. 1.0 = acople
 * directo. Si la polea del motor y la del codo no son iguales (o la banda es
 * por friccion), aqui va su relacion: d_motor / d_codo, o dientes_motor /
 * dientes_codo. Las dos poleas tienen los mismos dientes y aun asi, medido
 * con nivel y flexometro, el codo gira 0.838-0.849 de lo mandado, repetible
 * (q2 de -90 a -45: 38.2 grados; de -90 a -30: 50.3-51.0). Se calibra con
 * la medida, no con la teoria. Si la banda vuelve a patinar, esto no lo
 * corrige: el error cambiaria de una vez a otra.
 *
 * Solo lo usa motion.cpp al hablar con FastAccelStepper. Todo lo demas
 * (protocolo, STATUS, limites, cinematica, PC) sigue en grados reales de la
 * articulacion: en STATUS los "pasos" del codo son grados x STEPS_PER_DEG. */
#define A2_TRANSMISSION_RATIO   0.844f  /* 30 nov: pruebas B y C, 4 medidas 0.838-0.849 */

/* Backlash del reductor: 15 arcmin = 0.25 deg = ~11 micropasos.
 * ES EL FACTOR DOMINANTE DE PRECISION, no el micropaso:
 *   1 micropaso  -> 0.0225 deg -> 0.14 mm a 350 mm de alcance
 *   backlash     -> 0.25   deg -> 1.53 mm a 350 mm de alcance
 * Conclusion practica: aproxima siempre las poses desde la MISMA direccion.
 * La compensacion por software esta desactivada por defecto porque introduce
 * errores peores si el valor no esta bien medido (ver README). */
#define BACKLASH_DEG            0.25f
#define BACKLASH_COMPENSATION   0       /* 0 = desactivada (recomendado en P1) */

/* Sentido de giro. Si un eje se mueve al reves de lo esperado, invierte aqui
 * en vez de recablear el motor (NUNCA desconectes un motor con el driver
 * energizado: destruye el TB6600). */
#define A1_DIR_HIGH_COUNTS_UP   true
#define A2_DIR_HIGH_COUNTS_UP   false   /* medido en banco (30 oct): con true el
                                           codo giraba al reves */

/* El TB6600 exige ~5 us de establecimiento de DIR antes del flanco de PUL.
 * 20 us da margen de sobra para los optoacopladores, que son lentos. */
#define DIR_CHANGE_DELAY_US     20

/* ===========================================================================
 * 3. GEOMETRIA
 * ===========================================================================*/
/* Medidas del robot montado para la U3 (29 nov 2026, con regla):
 *   L1 = eje del hombro -> eje del codo
 *   L2 = eje del codo   -> CENTRO DE LA FICHA sujeta en la pinza
 * Antes eran 200 y 150 mm (brazo de la U2, sin pinza). */
#define LINK_L1_MM              192.0f  /* 30 nov: 227 (pared->codo) - 35 (pared->hombro) */
#define LINK_L2_MM              195.0f  /* 6 dic: 402 - 207 (ficha sujeta como en la rutina) */

/* Marco de referencia del firmware: origen en el EJE DEL HOMBRO, +X alejandose
 * de la pared, +Y hacia arriba. El programa de la PC usa el marco de la BASE
 * (origen en la mesa, justo debajo del hombro) y convierte con
 *      y_hombro = y_base - SHOULDER_HEIGHT_MM      (x es la misma)
 * La constante vive aqui solo como referencia: el firmware no la usa. */
#define SHOULDER_HEIGHT_MM      402.0f  /* H: mesa -> eje del hombro, medido */

/* Espacio de trabajo util: anillo entre R_MIN y R_MAX.
 * El limite teorico es [|l1-l2|, l1+l2] = [3, 387] mm, pero se recorta con
 * margen: en r = 387 el brazo esta completamente estirado y la cinematica
 * inversa es singular (acos de un argumento que roza 1.0, cond. numerica
 * pesima y velocidades articulares que se disparan). En el otro extremo
 * manda el limite de q2 (ver kin_effective_r_min). */
#define WS_R_MIN_MM             60.0f
/* Se calcula desde los eslabones: si se corrige L1 o L2, el radio maximo se
 * corrige solo. Si quedara por encima de l1+l2, la inversa aceptaria puntos
 * que el brazo no alcanza. Con 192 + 195 da 382 mm: el dispensador (r = 369)
 * entra con holgura; con el codo a -19 grados la inversa sigue bien
 * condicionada. */
#define WS_R_MAX_MARGIN_MM      5.0f
#define WS_R_MAX_MM             (LINK_L1_MM + LINK_L2_MM - WS_R_MAX_MARGIN_MM)

/* Piso: el centro de la ficha no baja de 22 mm sobre la mesa
 * (y_base = 402 - 380 = 22 mm; la ficha mide 24 mm de diametro). */
#define WS_Y_MIN_MM             (-380.0f)

/* Pared: el brazo esta montado en una pared que queda en X = -35 mm. Ni la
 * punta ni el codo pueden pasar de X = -30 mm (5 mm de holgura). */
#define WALL_X_MM               (-35.0f)
#define WS_X_MIN_MM             (-30.0f)

/* Margen del SUPERVISOR al vigilar la posicion actual (no el de las ordenes:
 * una orden fuera de limites se sigue rechazando sin margen).
 * Por que hace falta: un destino justo en el borde (y = -250, q1 = 90, ...)
 * es valido, pero el redondeo a micropasos y el HOLD_DITHER (+-1 micropaso
 * en reposo) lo sacan del borde por milesimas. Sin margen, el supervisor lo
 * tomaba como violacion y paraba el robot "sin motivo". 1 micropaso = 0.0225
 * grados y mueve el efector < 0.15 mm; los margenes cubren eso con holgura y
 * siguen siendo pequenos frente a cualquier choque real. */
#define SUPERVISOR_TOL_DEG      0.5f
#define SUPERVISOR_TOL_MM       2.0f

/* Puntos de la trayectoria ARTICULAR de un MOVJ que se revisan antes de
 * arrancarlo. El MOVJ sincronizado avanza en linea recta en (q1, q2), pero en
 * (x, y) traza una curva que, cerca de los bordes, puede bajar de la mesa o
 * salir del anillo aunque los dos extremos sean validos. Mejor rechazarlo de
 * entrada (ERR_TRAYECTORIA) que frenar a media trayectoria. */
#define MOVJ_VALIDATE_SAMPLES   32

/* ===========================================================================
 * 4. LIMITES ARTICULARES        <<< AJUSTAR AL MONTAR EL MECANISMO >>>
 * ===========================================================================
 * Valores conservadores de arranque. Convencion: q1 = 0 con el brazo apuntando
 * horizontalmente hacia +X; q2 = 0 con el antebrazo alineado con el brazo.
 * Angulos positivos = antihorario visto desde el lado del motor.
 * -------------------------------------------------------------------------*/
#define A1_MIN_DEG              (-95.0f)   /* -90 es el brazo colgando, su pose de
                                              reposo: el limite queda un poco mas
                                              alla para que estacionarlo ahi no
                                              dispare un fallo por redondeo */
#define A1_MAX_DEG              ( 90.0f)
#define A2_MIN_DEG              (-135.0f)
#define A2_MAX_DEG              ( 135.0f)

/* ===========================================================================
 * 5. PERFILES DE MOVIMIENTO
 * ===========================================================================
 * Velocidades en micropasos/segundo (Hz de pulso). Referencia:
 *   3000 Hz / 44.44 = 67.5 deg/s de articulacion
 *                   = 0.94 rev/s de articulacion
 *                   = 56 RPM en el eje del motor  (muy holgado para un NEMA17)
 * El limite real no es el motor: es el par disponible contra la gravedad y la
 * inercia del brazo. Los valores de abajo se eligieron en el banco.
 * -------------------------------------------------------------------------*/
#define AXIS_MAX_SPEED_HZ       1600U   /* a SPEED 100 = 36 grados/s. Elegido en
                                           banco el 30 oct: ambos ejes llegaron
                                           a 3200 Hz sin rampa, pero entre 800
                                           y 1600 el movimiento es mas limpio y
                                           sin forzar los motores */
#define AXIS_MIN_SPEED_HZ       50U     /* piso: FastAccelStepper rechaza 0 */
#define AXIS_MAX_ACCEL          4000U   /* micropasos/s^2 (0.4 s hasta v_max).
                                           Suave a proposito: el hombro levanta
                                           el brazo con el motor del codo
                                           incluido y va justo de par */
/* 5 dic: la aceleracion de un MOVJ se escala con su % de velocidad, con este
 * piso. Antes un MOVJ al 30 % arrancaba y frenaba igual de brusco que al 100 %,
 * y esos tirones hacen saltar la banda del codo. Al 100 % no cambia nada. */
#define MOVJ_ACCEL_MIN_PCT      25U
#define JOG_SPEED_HZ            800U    /* JOG siempre lento, es manual      */
#define JOG_ACCEL               4000U

/* MOVL: avance del efector en linea recta */
#define MOVL_MAX_FEED_MMS       50.0f   /* mm/s a SPEED 100 */
#define MOVL_SEGMENT_TICKS_MS   20      /* periodo de actualizacion del target */
#define MOVL_VALIDATE_SAMPLES   40      /* puntos de la recta a validar antes  */
                                        /* de empezar a moverse                */

/* ===========================================================================
 * 6. REFERENCIA (CERO ENSEÑADO)
 * ===========================================================================
 * El brazo no tiene finales de carrera. El cero se ENSEÑA: se lleva el brazo a
 * una pose de referencia conocida (marcas o una escuadra), se energiza y el
 * comando SETZERO le asigna esos angulos.
 *
 * El cero no necesita ser EXACTO, solo REPETIBLE: los puntos enseñados se
 * graban con el mismo desvio y vuelven a caer donde deben. Hay que hacerlo en
 * cada encendido (sin corriente el brazo cae y la posicion se pierde), y los
 * pasos perdidos no se detectan: no hay contra que compararlos.
 * -------------------------------------------------------------------------*/
/* Pose de referencia que asigna SETZERO sin argumentos.
 * Brazo horizontal (q1 = 0) y antebrazo colgando en vertical (q2 = -90):
 *   - se alinea facil: el brazo con un nivel o una escuadra, y el antebrazo
 *     cae solo a la vertical por gravedad
 *   - el efector queda en (L1, -L2) = (192, -190) mm, dentro del espacio y
 *     lejos de los limites articulares
 *   - es la rama de codo ARRIBA (q2 < 0), asi que un MOVL funciona justo
 *     despues del SETZERO, sin MOVJ previo
 * AJUSTAR si la pieza de referencia impresa calza el brazo en otra pose. */
#define ZERO_POSE_Q1_DEG        (0.0f)
#define ZERO_POSE_Q2_DEG        (-90.0f)

/* ===========================================================================
 * 6b. SOSTENIMIENTO CON PULSOS
 * ===========================================================================
 * El TB6600 de este robot baja la corriente a la mitad cuando deja de recibir
 * pulsos. A media corriente el hombro no sostiene el brazo horizontal y lo
 * deja caer despacio, saltando pasos (medido en banco el 30 oct: sube el brazo
 * sin problema, pero ya detenido cae, incluso a 2.0 A; con pulsos periodicos
 * se sostiene).
 *
 * Remedio: cada HOLD_DITHER_MS, a cada eje que NO se este moviendo se le da un
 * micropaso, alternando el sentido (+1, -1, +1...). El driver nunca ve el
 * reposo y mantiene la corriente completa. La desviacion es como mucho de un
 * micropaso: 0.0225 grados, 0.14 mm a 350 mm de alcance. Invisible.
 * -------------------------------------------------------------------------*/
#define HOLD_DITHER_ENABLE      1
/* 6 dic: era 50 ms con los dos ejes a la vez (20 tirones/s por eje: agitaba
 * la pinza). Ahora es el periodo POR EJE y los ejes se turnan (el codo va a
 * la mitad del periodo del hombro): 5 micropasos/s por eje y nunca juntos.
 * Si el brazo empieza a ceder quieto (el driver alcanzo a bajar la
 * corriente), bajar a 100. */
#define HOLD_DITHER_MS          200

/* ===========================================================================
 * 6c. PINZA (U3)          <<< AJUSTAR GRIP_OPEN_DEG Y GRIP_CLOSED_DEG >>>
 * ===========================================================================
 * Servo MG90S (engranes de metal; el SG90 original se quemo el 29 nov por
 * quedarse trabado contra el tope) en PIN_GRIPPER_SERVO, alimentado por el
 * LM2596 a 5.0 V (nunca desde el ESP32). PWM de 50 Hz generado por el periferico LEDC, que es
 * independiente del que usa FastAccelStepper para los pasos.
 *
 * Los angulos de abierto y cerrado se encuentran a mano con la consola:
 * GRIP 90, GRIP 60, GRIP 40... hasta que la ficha quede sujeta sin forzar el
 * servo (si el servo zumbea fuerte con la ficha sujeta, esta cerrando de mas).
 * -------------------------------------------------------------------------*/
#define SERVO_PWM_HZ            50
#define SERVO_PWM_BITS          14      /* 20 ms / 16384 = 1.2 us por cuenta */
#define SERVO_LEDC_CHANNEL      6       /* solo lo usa el core Arduino 2.x    */
#define SERVO_PULSE_MIN_US      500     /* 0 grados                           */
#define SERVO_PULSE_MAX_US      2400    /* 180 grados                         */

#define GRIP_MIN_DEG            0       /* rango que acepta el comando GRIP:  */
#define GRIP_MAX_DEG            180     /* fuera de el -> FUERA_DE_RANGO      */
#define GRIP_OPEN_DEG           90      /* [AJUSTAR] comando OPEN             */
#define GRIP_CLOSED_DEG         90      /* [AJUSTAR] comando CLOSE (90 = sin
                                           calibrar: no se mueve)             */
#define GRIP_SETTLE_MS          300     /* el SG90 gira 60 grados en ~0.1 s:
                                           300 ms bastan para abrir o cerrar */
#define GRIP_MAX_WAIT_MS        3000    /* duracion maxima de un movimiento de
                                           la pinza (rampa) que acepta GRIP   */
#define GRIP_RELEASE_CODE       255     /* GRIP 255 (o GRIP OFF) = SOLTAR: deja
                                           de mandar pulsos y el servo queda
                                           suelto, sin fuerza. Es la forma de
                                           callar un servo trabado que zumba
                                           sin desconectarlo                  */
/* AUTO-SOLTAR (leccion del SG90): si pasan GRIP_AUTO_RELEASE_MS sin una orden
 * nueva de pinza, TaskMotion corta los pulsos y el servo queda suelto. Un
 * servo trabado contra un tope o apretando de mas consume su corriente de
 * bloqueo todo el tiempo y se quema en minutos; asi no puede quedarse asi
 * olvidado. En el juego la pinza solo sujeta la ficha entre TOMAR_FICHA y
 * la columna (unos segundos), y cada rutina vuelve a mandar Abrir/Cerrar.
 * 0 = desactivado. */
#define GRIP_AUTO_RELEASE_MS    45000UL
#define GRIP_OPEN_AT_BOOT       0       /* 1 = al arrancar va a GRIP_OPEN_DEG.
                                           En 0 hasta calibrar la pinza: un
                                           angulo equivocado al encender forzaria
                                           el servo contra el tope mecanico. Sin
                                           senal el SG90 queda suelto, y el
                                           programa de juego la abre al empezar */

/* ===========================================================================
 * 6d. PARO DE EMERGENCIA (U3)
 * ===========================================================================
 * Hongo con enclavamiento, contacto NC entre PIN_ESTOP y GND, con el pull-up
 * INTERNO del ESP32 (no hay resistencia externa).
 *      hongo suelto     -> contacto cerrado -> pin en BAJO -> normal
 *      hongo presionado -> contacto abierto -> pin en ALTO -> PARO
 *      cable roto       -> pin en ALTO      -> PARO (falla del lado seguro)
 *
 * Sin capacitor de filtro, el ruido de los motores puede dar picos cortos en
 * el cable. Por eso un paro se CONFIRMA leyendo el pin varias veces: un pico
 * de microsegundos no dura las ESTOP_CONFIRM_READS lecturas.
 *
 * El paro frena SIN soltar los motores (el brazo es vertical y caeria) y con
 * una rampa mucho mas corta que la de STOP: a 1600 Hz y 32000 pasos/s^2 el
 * frenado dura 50 ms; a velocidad media, 25 ms.
 * -------------------------------------------------------------------------*/
#define ESTOP_ENABLE            1       /* 0 = ignorar el hongo (sin cablear) */
#define ESTOP_ACTIVE_LEVEL      HIGH
#define ESTOP_CONFIRM_READS     5
#define ESTOP_CONFIRM_US        100     /* entre lecturas: 5 x 100 us         */
#define ESTOP_CONFIRM_TICKS     2       /* y en 2 ticks SEGUIDOS de TaskMotion
                                           (5 ms entre uno y otro). Un servo
                                           trabado mete picos de corriente en
                                           la tierra comun que duran mas que
                                           las lecturas de arriba; dos ticks
                                           seguidos ya no. Latencia: +5 ms.   */
#define ESTOP_DECEL_MULTIPLIER  8       /* x AXIS_MAX_ACCEL = 32000 pasos/s^2 */

/* ===========================================================================
 * 7. TAREAS DE FREERTOS
 * ===========================================================================
 * El nucleo 0 aloja el stack de WiFi/BT del ESP32. TODO lo relacionado con
 * movimiento va al nucleo 1 para que una rafaga de red no introduzca jitter
 * en el control.
 * -------------------------------------------------------------------------*/
#define CORE_MOTION             1
#define CORE_COMMS              0

#define TASK_SUPERVISOR_PRIO    6
#define TASK_MOTION_PRIO        5
#define TASK_COMMS_PRIO         2
#define TASK_TELEMETRY_PRIO     1

#define TASK_SUPERVISOR_STACK   3072
#define TASK_MOTION_STACK       4096
#define TASK_COMMS_STACK        8192
#define TASK_TELEMETRY_STACK    4096

#define SUPERVISOR_PERIOD_MS    50
#define TELEMETRY_PERIOD_MS     100
#define MOTION_TICK_MS          5       /* ver comentario en motion.cpp sobre
                                           por que TaskMotion hace polling y no
                                           bloqueo puro en la cola */

#define SETPOINT_QUEUE_LEN      16      /* una subrutina de la U3 (tomar ficha
                                           y colocarla) son unos 11 setpoints:
                                           caben enteros y la PC no tiene que
                                           esperar entre uno y otro */
#define MOTION_EVENT_QUEUE_LEN  16      /* avisos DONE / FAILED de TaskMotion */

/* ===========================================================================
 * 8. COMUNICACION
 * ===========================================================================*/
#define SERIAL_BAUD             115200
#define RX_RING_SIZE            512     /* buffer circular de recepcion.
                                           Sobredimensionado a proposito: en el
                                           Parcial 2 lo reutiliza el parser
                                           binario sin tocar nada mas. */
#define CMD_LINE_MAX            96

/* Eco local de la consola: el firmware devuelve por el serial cada caracter
 * que recibe, para que al teclear a mano se vea lo que se escribe.
 *
 * Sin eco, un terminal serial no muestra nada mientras escribes (a diferencia
 * de una terminal del sistema operativo, que hace el eco ella misma), y no
 * hay forma de distinguir "no llegan mis pulsaciones" de "llegan pero no se
 * ven". Durante la puesta a punto del Parcial 1, donde todos los comandos se
 * escriben a mano, esa diferencia importa.
 *
 * Con el protocolo binario de la U2 el eco NO molesta: solo existe en modo
 * texto. En cuanto llega la primera trama binaria valida se silencia todo el
 * texto, eco incluido (ver report_printf en telemetry.cpp). */
#define CONSOLE_ECHO            1

/* --- Bus ------------------------------------------------------------------
 * 115200 baudios, 8 bits, paridad PAR, 1 bit de paro (8E1). La paridad da una
 * deteccion por hardware de un bit alterado en cada byte, antes incluso del
 * CRC. El monitor de PlatformIO usa monitor_parity = E y el pendant de Python
 * parity='E'. Ver docs/PROTOCOLO_U2.md, seccion 2. */
#define SERIAL_DATA_BITS        8
#define SERIAL_PARITY_EVEN      1       /* 0 = sin paridad, 1 = par */
#define SERIAL_STOP_BITS        1
#define SERIAL_RX_DRIVER_BUF    1024    /* buffer interno del driver del UART,
                                           que llena la interrupcion. El de
                                           fabrica (256 B) se queda corto ante
                                           una rafaga mientras TaskComms duerme */
#define COMMS_TICK_MS           1       /* TaskComms vacia el UART cada 1 ms */

/* --- Trama (docs/PROTOCOLO_U2.md, seccion 3) ------------------------------- */
/* Version del protocolo, viaja en el PONG. 2 (6 dic 2026): el u16 de GRIPPER
 * es la DURACION del movimiento (rampa), no una espera. El pendant avisa si
 * el ESP32 trae una version anterior (firmware sin volver a flashear). */
#define PROTO_VERSION           2
#define FRAME_SOF               0xAA    /* no es ASCII: no se confunde con texto */
#define FRAME_EOF               0x55
#define FRAME_MAX_PAYLOAD       32
#define FRAME_OVERHEAD          9       /* SOF LEN SEQ CMD MOTOR FLAGS CRC CRC EOF */
#define FRAME_MAX_SIZE          (FRAME_OVERHEAD + FRAME_MAX_PAYLOAD)
#define FRAME_INTERBYTE_MS      20      /* a 115200 un byte tarda 95 us: 20 ms
                                           sin bytes a media trama significa
                                           que esa trama ya no va a terminar */

/* --- Errores del enlace ---------------------------------------------------- */
#define LINK_TIMEOUT_MS         1000    /* watchdog: sin trama valida en este
                                           tiempo, con el robot moviendose,
                                           se para. El pendant pide STATUS
                                           5 veces por segundo y eso hace de
                                           latido. */
#define JOG_MAX_STEPS           16000   /* un JOG binario no puede pedir mas de
                                           una vuelta de articulacion */

/* Contar errores de paridad con el callback del UART. Si tu version del core
 * de Arduino-ESP32 no tuviera Serial.onReceiveError(), pon esto a 0: la
 * integridad no cambia (el CRC sigue rechazando el byte), solo se pierde el
 * contador. */
#define PROTO_COUNT_PARITY_ERRORS 1

/* ===========================================================================
 * 9. SEGURIDAD
 * ===========================================================================*/
/* STOP desacelera y MANTIENE PAR DE RETENCION. No libera ENA.
 * Razon: el brazo trabaja en plano vertical; soltar los drivers lo deja caer
 * por gravedad y puede destrozar la pinza, la ficha o el propio mecanismo.
 * Para liberar los motores hay un comando explicito y separado: DISABLE. */
#define ENABLE_ACTIVE_LEVEL     0       /* ENA del TB6600 es activo en bajo */
#define STOP_DECEL_MULTIPLIER   3       /* la desaceleracion del STOP es 3x la
                                           normal: frena rapido pero sin perder
                                           pasos por un corte brusco */
