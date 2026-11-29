#include "motion.h"
#include "config.h"
#include "kinematics.h"
#include "supervisor.h"
#include "homing.h"
#include "persistence.h"
#include "telemetry.h"
#include "gripper.h"
#include <math.h>

/* ===========================================================================
 * GENERACION DE PASOS POR HARDWARE
 * ===========================================================================
 * FastAccelStepper usa los perifericos RMT/MCPWM del ESP32 para generar los
 * pulsos. NO se generan desde una tarea de FreeRTOS, y la razon es concreta:
 * el tick del planificador es de 1 ms, asi que lo mas fino que puede hacer
 * una tarea con vTaskDelay son 1000 pulsos por segundo con un jitter del
 * orden del propio tick. A 2100 pasos/s eso produce movimiento vibrante y,
 * bajo carga, perdida de pasos. El hardware genera los pulsos con precision
 * de nanosegundos e independiente de lo que hagan las tareas.
 * -------------------------------------------------------------------------*/
static FastAccelStepperEngine engine = FastAccelStepperEngine();
static FastAccelStepper *g_a1 = NULL;
static FastAccelStepper *g_a2 = NULL;

QueueHandle_t setpointQueue    = NULL;
QueueHandle_t motionEventQueue = NULL;

static uint16_t      g_speed_pct = 50;
static ElbowConfig_t g_elbow     = ELBOW_UP;

/* --- Maquina de estados de ejecucion ------------------------------------ */
typedef enum {
    EXEC_IDLE = 0,   /* esperando un setpoint                               */
    EXEC_POINT,      /* JOG o MOVJ en curso: solo hay que esperar           */
    EXEC_LINE,       /* MOVL en curso: hay que alimentar el target cada tick*/
    EXEC_GRIP,       /* pinza moviendose: se espera GRIP_SETTLE_MS          */
    EXEC_STOPPING    /* frenando tras un abort                              */
} ExecState_t;

static ExecState_t g_exec = EXEC_IDLE;
static uint32_t    g_grip_until_ms = 0;

/* ---------------------------------------------------------------------------
 * AVISOS DE RESULTADO (U2)
 * ---------------------------------------------------------------------------
 * Para que una subrutina en la PC sepa que el robot "ya solto la ficha",
 * TaskMotion avisa cuando un setpoint termina (DONE, solo si lo pidio con
 * SP_FLAG_NOTIFY) o cuando no pudo ejecutarse (FAILED, SIEMPRE: ningun error
 * es silencioso). Los avisos van a motionEventQueue; TaskComms los recoge y
 * los convierte en tramas. TaskMotion nunca escribe en el puerto.
 *
 * g_cur guarda el setpoint en curso, para saber a que SEQ corresponde el aviso
 * cuando el movimiento termina varios ticks despues de empezar.
 * -------------------------------------------------------------------------*/
static Setpoint_t g_cur;
static bool       g_cur_active = false;

/* ---------------------------------------------------------------------------
 * SOSTENIMIENTO CON PULSOS (ver config.h, seccion 6b)
 * Se aplica POR EJE y no solo con el robot quieto: durante un JOG del codo de
 * varios segundos, el hombro esta parado, el driver le baja la corriente y el
 * brazo se cae. Por eso cualquier eje detenido recibe su micropaso, aunque el
 * otro se este moviendo.
 *
 * Solo en EXEC_IDLE y EXEC_POINT. Nunca en EXEC_LINE, donde el interpolador
 * manda objetivos absolutos cada 20 ms y un movimiento relativo se cruzaria
 * con ellos, ni en EXEC_STOPPING.
 *
 * La posicion la sigue llevando FastAccelStepper, micropaso incluido: el
 * siguiente movimiento absoluto llega exacto a su destino.
 * -------------------------------------------------------------------------*/
static void hold_dither(void)
{
#if HOLD_DITHER_ENABLE
    static uint32_t last_ms = 0;
    static int8_t   sign[2] = { 1, 1 };

    if (!sv_drivers_enabled()) return;
    const uint32_t now = millis();
    if ((uint32_t)(now - last_ms) < HOLD_DITHER_MS) return;
    last_ms = now;

    FastAccelStepper *ax[2] = { g_a1, g_a2 };
    for (int i = 0; i < 2; ++i) {
        if (ax[i]->isRunning()) continue;          /* este eje se esta moviendo */
        ax[i]->setSpeedInHz(JOG_SPEED_HZ);
        ax[i]->setAcceleration(JOG_ACCEL);
        ax[i]->move(sign[i]);
        sign[i] = (int8_t)-sign[i];
    }
#endif
}

static void post_event(uint8_t seq, MotionEventKind_t kind, ErrCode_t code)
{
    if (!motionEventQueue) return;
    MotionEvent_t ev = { seq, (uint8_t)kind, (uint8_t)code };
    /* Sin espera: si la cola estuviera llena se pierde el aviso, pero el
     * estado sigue visible en STATUS. TaskMotion no puede bloquearse aqui. */
    xQueueSend(motionEventQueue, &ev, 0);
}

static void sp_done(void)
{
    if (g_cur_active && (g_cur.flags & SP_FLAG_NOTIFY))
        post_event(g_cur.seq, MEV_DONE, ERR_NONE);
    g_cur_active = false;
}

static void sp_fail(ErrCode_t code)
{
    if (g_cur_active) post_event(g_cur.seq, MEV_FAILED, code);
    g_cur_active = false;
}

/* Estado del interpolador lineal (MOVL) */
static Point_t  g_line_a, g_line_b;
static float    g_line_len   = 0.0f;   /* mm    */
static float    g_line_s     = 0.0f;   /* 0..1  */
static float    g_line_feed  = 0.0f;   /* mm/s  */
static uint32_t g_line_t_ms  = 0;

/* ------------------------------------------------------------------------ */
FastAccelStepper *motion_stepper(uint8_t axis) { return (axis == 1) ? g_a1 : g_a2; }
uint16_t motion_get_speed_pct(void)            { return g_speed_pct; }
ElbowConfig_t motion_get_elbow(void)           { return g_elbow; }
void motion_set_elbow(ElbowConfig_t e)         { g_elbow = e; }
bool motion_is_busy(void)                      { return g_exec != EXEC_IDLE; }

void motion_set_speed_pct(uint16_t pct)
{
    if (pct < 1)   pct = 1;
    if (pct > 100) pct = 100;
    g_speed_pct = pct;
}

void motion_get_steps(int32_t *s1, int32_t *s2)
{
    if (s1) *s1 = g_a1 ? g_a1->getCurrentPosition() : 0;
    if (s2) *s2 = g_a2 ? g_a2->getCurrentPosition() : 0;
}

void motion_get_joints(float *q1, float *q2)
{
    int32_t a, b;
    motion_get_steps(&a, &b);
    if (q1) *q1 = kin_steps_to_deg(a);
    if (q2) *q2 = kin_steps_to_deg(b);
}

static uint32_t scale_speed(uint32_t base_hz, uint16_t pct)
{
    uint32_t v = (uint32_t)((uint64_t)base_hz * pct / 100U);
    if (v < AXIS_MIN_SPEED_HZ) v = AXIS_MIN_SPEED_HZ;
    return v;
}

/* ===========================================================================
 * MOVJ  -  INTERPOLACION ARTICULAR SINCRONIZADA
 * ===========================================================================
 * Los dos ejes deben ARRANCAR Y TERMINAR AL MISMO TIEMPO. El eje que recorre
 * menos se mueve mas lento.
 *
 * La sincronizacion se consigue escalando velocidad Y aceleracion por el
 * mismo factor k = d_eje / d_mayor. Con eso los tiempos coinciden EXACTAMENTE
 * en los dos regimenes posibles de un perfil trapezoidal:
 *
 *   caso trapezoidal (alcanza v_max):
 *       t = d/v + v/a  ->  (k*d)/(k*v) + (k*v)/(k*a) = d/v + v/a    IGUAL
 *
 *   caso triangular (no alcanza v_max, movimiento corto):
 *       t = 2*sqrt(d/a) -> 2*sqrt(k*d / k*a) = 2*sqrt(d/a)          IGUAL
 *
 * Escalar solo la velocidad (el error tipico) sincroniza el tramo de crucero
 * pero no las rampas, y los ejes llegan desfasados en movimientos cortos.
 *
 * La trayectoria del efector NO es una recta, y eso es correcto: es
 * precisamente lo que distingue MOVJ de MOVL.
 * -------------------------------------------------------------------------*/
static bool start_movj_steps(int32_t t1, int32_t t2, uint16_t pct)
{
    const int32_t c1 = g_a1->getCurrentPosition();
    const int32_t c2 = g_a2->getCurrentPosition();

    const int32_t d1 = labs(t1 - c1);
    const int32_t d2 = labs(t2 - c2);
    const int32_t dm = (d1 > d2) ? d1 : d2;

    if (dm == 0) { g_exec = EXEC_IDLE; return false; }   /* ya estaba ahi */

    const uint32_t vmax = scale_speed(AXIS_MAX_SPEED_HZ, pct);
    const uint32_t amax = AXIS_MAX_ACCEL;

    const float k1 = (float)d1 / (float)dm;
    const float k2 = (float)d2 / (float)dm;

    /* Piso de 1 Hz / 1 paso-s^-2: FastAccelStepper rechaza el valor 0, y un
     * eje con recorrido cero igual necesita parametros validos. */
    g_a1->setSpeedInHz((uint32_t)fmaxf(1.0f, vmax * k1));
    g_a1->setAcceleration((int32_t)fmaxf(1.0f, amax * k1));
    g_a2->setSpeedInHz((uint32_t)fmaxf(1.0f, vmax * k2));
    g_a2->setAcceleration((int32_t)fmaxf(1.0f, amax * k2));

    g_a1->moveTo(t1);
    g_a2->moveTo(t2);

    g_exec = EXEC_POINT;
    sv_set_state(STATE_MOVING);
    return true;
}

/* ===========================================================================
 * MOVL  -  INTERPOLACION LINEAL EN CARTESIANO
 * ===========================================================================
 * COMO ESTA IMPLEMENTADO Y POR QUE
 * --------------------------------
 * La forma ingenua de hacer MOVL es partir la recta en puntos, resolver la
 * cinematica inversa de cada uno y ejecutar un movimiento completo por punto.
 * El problema es que cada movimiento termina con su propia desaceleracion:
 * el efector SE DETIENE en cada punto intermedio y la recta se recorre a
 * tirones.
 *
 * Aqui se hace distinto. FastAccelStepper permite cambiar el objetivo
 * MIENTRAS el motor se mueve, y recalcula la rampa sin detenerse. Entonces:
 *
 *   cada MOVL_SEGMENT_TICKS_MS (20 ms)
 *      -> se avanza el parametro s sobre la recta segun el avance deseado
 *      -> se resuelve la cinematica inversa de ese punto
 *      -> se llama moveTo() con el nuevo objetivo absoluto
 *
 * El resultado es movimiento continuo. El precio es que la exactitud de la
 * trayectoria depende del periodo de actualizacion: a 80 mm/s y 20 ms, el
 * efector persigue un objetivo que salta 1.6 mm. La desviacion respecto de la
 * recta ideal es menor que eso y esta muy por debajo del backlash del
 * reductor (1.5 mm a alcance maximo), asi que no es el factor limitante.
 *
 * LIMITACION HONESTA: esto es seguimiento de trayectoria, no interpolacion
 * coordinada real con look-ahead como la de un control CNC. Para un pick and
 * place de fichas de Conecta 4 sobra; para cortar un contorno a alta
 * velocidad no.
 * -------------------------------------------------------------------------*/
static void line_set_axis_speed(FastAccelStepper *st, int32_t target, float dt_s)
{
    const int32_t d = labs(target - st->getCurrentPosition());

    /* Velocidad necesaria para cubrir el salto en un tick, con 60 % de margen
     * para que el eje alcance el objetivo antes del siguiente refresco y el
     * movimiento no se quede rezagado. Sin margen, el eje persigue siempre
     * por detras y la trayectoria se recorta en las curvas. */
    uint32_t hz = (uint32_t)((float)d / fmaxf(dt_s, 0.001f) * 1.6f);

    if (hz < AXIS_MIN_SPEED_HZ)  hz = AXIS_MIN_SPEED_HZ;
    if (hz > AXIS_MAX_SPEED_HZ)  hz = AXIS_MAX_SPEED_HZ;

    st->setSpeedInHz(hz);
    st->setAcceleration(AXIS_MAX_ACCEL);
    st->moveTo(target);
}

static void line_tick(void)
{
    const uint32_t now  = millis();
    const float    dt_s = (float)(now - g_line_t_ms) / 1000.0f;
    g_line_t_ms = now;

    if (g_line_s < 1.0f) {
        g_line_s += (g_line_feed * dt_s) / g_line_len;
        if (g_line_s > 1.0f) g_line_s = 1.0f;

        Point_t p;
        p.x = g_line_a.x + (g_line_b.x - g_line_a.x) * g_line_s;
        p.y = g_line_a.y + (g_line_b.y - g_line_a.y) * g_line_s;

        Joints_t j;
        /* Con el margen del supervisor: el punto de partida es la posicion
         * actual, que puede estar un micropaso fuera de un borde. */
        if (kin_inverse_tol(p.x, p.y, g_elbow, SUPERVISOR_TOL_DEG,
                            SUPERVISOR_TOL_MM, &j) != IK_OK) {
            /* No deberia ocurrir: la recta completa se valido antes de
             * arrancar. Si ocurre, se para en vez de seguir a ciegas. */
            sv_request_abort(FAULT_WORKSPACE);
            return;
        }

        line_set_axis_speed(g_a1, kin_deg_to_steps(j.q1), dt_s);
        line_set_axis_speed(g_a2, kin_deg_to_steps(j.q2), dt_s);
    }
    else if (!g_a1->isRunning() && !g_a2->isRunning()) {
        g_exec = EXEC_IDLE;
        sv_set_state(STATE_IDLE);
        sp_done();
    }
}

static bool start_movl(float x, float y, uint16_t pct)
{
    float q1, q2;
    motion_get_joints(&q1, &q2);

    /* LA RAMA DEL CODO DE LA POSICION ACTUAL DEBE SER LA CONFIGURADA.
     * El interpolador resuelve cada punto de la recta en la rama de g_elbow.
     * Si el brazo esta ahora mismo en la otra rama, el primer refresco
     * pediria saltar de una a otra de golpe: el codo se voltea a toda
     * velocidad aunque el efector, sobre el papel, siga en la recta. En un
     * brazo vertical eso puede llevar el codo contra la mesa. Se rechaza y
     * se pide un MOVJ previo, que si puede cruzar de rama de forma controlada.
     * (Cerca de q2 = 0 las dos ramas coinciden, pero esa zona es el brazo
     * estirado y ya la excluye WS_R_MAX_MM al validar la recta.) */
    const bool codo_arriba_ahora = (q2 < 0.0f);
    if (codo_arriba_ahora != (g_elbow == ELBOW_UP)) {
        report_printf("ERR MOVL_RAMA el codo esta %s (q2=%.1f) pero ELBOW es %s. "
                      "Haz un MOVJ a una pose con codo %s, o cambia ELBOW\n",
                      codo_arriba_ahora ? "ARRIBA" : "ABAJO", q2,
                      g_elbow == ELBOW_UP ? "UP" : "DOWN",
                      g_elbow == ELBOW_UP ? "arriba (q2<0)" : "abajo (q2>0)");
        sp_fail(ERR_RAMA_CODO);
        return false;
    }

    g_line_a = kin_forward(q1, q2);
    g_line_b.x = x;
    g_line_b.y = y;

    /* VALIDACION DE LA TRAYECTORIA COMPLETA ANTES DE MOVERSE.
     * El espacio de trabajo es un ANILLO, no un disco: una recta entre dos
     * puntos alcanzables puede atravesar el agujero central. Sin esto, el
     * brazo arrancaria y se detendria a media trayectoria. */
    Point_t fail;
    const IkResult_t v = kin_validate_line_tol(g_line_a, g_line_b, g_elbow,
                                               MOVL_VALIDATE_SAMPLES,
                                               SUPERVISOR_TOL_DEG,
                                               SUPERVISOR_TOL_MM, &fail);
    if (v != IK_OK) {
        report_printf("ERR MOVL_PATH codigo=%d punto=(%.1f,%.1f)\n",
                      (int)v, fail.x, fail.y);
        sp_fail(ERR_TRAYECTORIA);
        return false;
    }

    const float dx = g_line_b.x - g_line_a.x;
    const float dy = g_line_b.y - g_line_a.y;
    g_line_len = sqrtf(dx * dx + dy * dy);

    if (g_line_len < 0.5f) {       /* ya estamos ahi */
        report_line("OK MOVL (sin desplazamiento)");
        sp_done();
        return true;
    }

    g_line_feed = MOVL_MAX_FEED_MMS * (float)pct / 100.0f;
    g_line_s    = 0.0f;
    g_line_t_ms = millis();
    g_exec      = EXEC_LINE;
    sv_set_state(STATE_MOVING);
    return true;
}

/* ===========================================================================
 * PARO
 * ===========================================================================*/
void motion_decelerate_stop(void)
{
    /* Se refuerza la desaceleracion (3x) para frenar rapido, pero se sigue
     * usando una RAMPA, no un corte seco: un forceStop() a velocidad alta
     * hace que la inercia del brazo arrastre el rotor y se pierdan pasos,
     * dejando la posicion referenciada invalida. */
    if (g_a1) {
        g_a1->setAcceleration((int32_t)AXIS_MAX_ACCEL * STOP_DECEL_MULTIPLIER);
        g_a1->applySpeedAcceleration();
        g_a1->stopMove();
    }
    if (g_a2) {
        g_a2->setAcceleration((int32_t)AXIS_MAX_ACCEL * STOP_DECEL_MULTIPLIER);
        g_a2->applySpeedAcceleration();
        g_a2->stopMove();
    }
    /* Los drivers SIGUEN ENERGIZADOS: el brazo es vertical y soltarlos lo
     * dejaria caer. Para liberar par hay un comando DISABLE aparte. */
}

/* Paro de EMERGENCIA: igual que el anterior pero con una rampa mucho mas
 * corta (ESTOP_DECEL_MULTIPLIER). Se acepta el riesgo de perder algun paso: lo
 * que importa es que el brazo se detenga ya. Tampoco suelta los motores. */
static void motion_emergency_stop(void)
{
    FastAccelStepper *ax[2] = { g_a1, g_a2 };
    for (int i = 0; i < 2; ++i) {
        if (!ax[i]) continue;
        ax[i]->setAcceleration((int32_t)AXIS_MAX_ACCEL * ESTOP_DECEL_MULTIPLIER);
        ax[i]->applySpeedAcceleration();
        ax[i]->stopMove();
    }
}

/* ===========================================================================
 * TEST  -  MEDICION REAL DE PERDIDA DE PASOS
 * ===========================================================================
 * Un contador interno comparado consigo mismo siempre da exacto, aunque el
 * motor haya perdido 400 pasos: el firmware no tiene forma de enterarse. Sin
 * encoder, la UNICA referencia absoluta disponible es el final de carrera.
 *
 * Por eso TEST hace esto:
 *      1. parte de una posicion referenciada
 *      2. ejecuta N ciclos de ida y vuelta de la amplitud pedida
 *      3. vuelve a buscar el final de carrera EN MODO MEDICION, sin corregir
 *      4. reporta la diferencia entre lo que el contador cree y donde el
 *         switch dice que esta realmente
 *
 * Esa diferencia es perdida de pasos + repetibilidad del switch + backlash.
 * Para separarlas: corre el test primero a aceleracion baja (la lectura de
 * ahi es tu piso de ruido, tipicamente unos pocos pasos) y repitelo subiendo
 * AXIS_MAX_ACCEL hasta que la cifra se dispare. Ese es tu limite real.
 * -------------------------------------------------------------------------*/
static bool wait_motion_done(uint32_t timeout_ms)
{
    const uint32_t t0 = millis();
    while (g_a1->isRunning() || g_a2->isRunning()) {
        if (sv_abort_requested())            return false;
        if (millis() - t0 > timeout_ms)      return false;
        vTaskDelay(pdMS_TO_TICKS(MOTION_TICK_MS));
    }
    return true;
}

static void run_test(int32_t amplitude_steps, int32_t cycles)
{
    if (HOMING_MODE != HOMING_SWITCHES) {
        /* La medicion se hace re-referenciando contra el final de carrera:
         * sin switches no hay referencia absoluta con que comparar. */
        report_line("ERR TEST necesita finales de carrera (HOMING_MODE = HOMING_SWITCHES)");
        return;
    }
    if (!sv_is_homed()) { report_line("ERR NOT_HOMED (TEST requiere HOME previo)"); return; }
    if (amplitude_steps <= 0) amplitude_steps = (int32_t)(10.0f * STEPS_PER_DEG);
    if (cycles <= 0) cycles = 10;

    /* Cada eje se aleja de su propio final de carrera, nunca hacia el. */
    const int32_t dir1 = -A1_HOMING_DIR;
    const int32_t dir2 = -A2_HOMING_DIR;

    const int32_t base1 = g_a1->getCurrentPosition();
    const int32_t base2 = g_a2->getCurrentPosition();

    report_printf("OK TEST amplitud=%ld pasos (%.2f deg) ciclos=%ld\n",
                  (long)amplitude_steps, amplitude_steps * DEG_PER_STEP, (long)cycles);

    sv_set_state(STATE_MOVING);
    for (int32_t c = 0; c < cycles; ++c) {
        start_movj_steps(base1 + dir1 * amplitude_steps,
                         base2 + dir2 * amplitude_steps, 100);
        if (!wait_motion_done(30000)) { report_line("ERR TEST_ABORTED"); return; }

        start_movj_steps(base1, base2, 100);
        if (!wait_motion_done(30000)) { report_line("ERR TEST_ABORTED"); return; }
    }

    /* Re-referenciado EN MODO MEDICION: no corrige nada, solo mide. */
    int32_t m1 = 0, m2 = 0;
    const HomingResult_t r1 = homing_axis(1, false, &m1);
    const HomingResult_t r2 = homing_axis(2, false, &m2);

    if (r1 != HOMING_OK || r2 != HOMING_OK) {
        report_printf("ERR TEST_REHOME a1=%s a2=%s\n",
                      homing_result_name(r1), homing_result_name(r2));
        g_exec = EXEC_IDLE;
        return;
    }

    const int32_t exp1 = kin_deg_to_steps(A1_HOME_DEG);
    const int32_t exp2 = kin_deg_to_steps(A2_HOME_DEG);
    const int32_t d1 = m1 - exp1;
    const int32_t d2 = m2 - exp2;

    report_printf("TEST A1 esperado=%ld medido=%ld deriva=%+ld pasos (%+.3f deg)\n",
                  (long)exp1, (long)m1, (long)d1, d1 * DEG_PER_STEP);
    report_printf("TEST A2 esperado=%ld medido=%ld deriva=%+ld pasos (%+.3f deg)\n",
                  (long)exp2, (long)m2, (long)d2, d2 * DEG_PER_STEP);
    report_line("TEST FIN (deriva incluye perdida de pasos + repetibilidad del switch + backlash)");

    g_exec = EXEC_IDLE;
    sv_set_state(STATE_IDLE);
}

/* ===========================================================================
 * DESPACHO DE SETPOINTS
 * ===========================================================================*/
static void dispatch(const Setpoint_t *sp)
{
    /* CON UN FALLO PENDIENTE solo se aceptan JOG y SETZERO.
     * Es la practica de los robots industriales: tras salirse de un limite se
     * puede mover el eje a mano para regresar (JOG ya rechaza un destino
     * fuera de rango), o rehacer el cero si el fallo vino de un cero mal
     * hecho. Cualquier otro movimiento espera a un CLEAR explicito. */
    g_cur        = *sp;
    g_cur_active = true;

    /* SOLTAR la pinza quita fuerza: se permite siempre, incluso en paro. */
    if (sp->type == MOTION_GRIPPER && sp->aux == GRIP_RELEASE_CODE) {
        gripper_release();
        report_line("OK GRIP OFF: servo suelto, sin fuerza");
        sp_done();
        return;
    }

    /* Con el paro de emergencia activo no se ejecuta NADA, ni JOG ni pinza. */
    if (sv_get_fault() == FAULT_EMERGENCY) {
        report_line("ERR PARO_EMERGENCIA: libera el hongo y manda CLEAR");
        sp_fail(ERR_PARO_EMERGENCIA);
        return;
    }

    if (sv_get_fault() != FAULT_NONE &&
        sp->type != MOTION_JOG && sp->type != MOTION_SETZERO && sp->type != MOTION_STOP) {
        report_printf("ERR FALLO_ACTIVO %s: solo JOG o SETZERO hasta que escribas CLEAR\n",
                      sv_fault_name(sv_get_fault()));
        sp_fail(ERR_FALLO_ACTIVO);
        return;
    }

    switch (sp->type) {

    case MOTION_SETZERO:
        /* Llega por la cola, asi que TaskMotion esta en EXEC_IDLE: ningun eje
         * se esta moviendo mientras se redefine su posicion. */
        g_a1->setCurrentPosition(kin_deg_to_steps(sp->target_a));
        g_a2->setCurrentPosition(kin_deg_to_steps(sp->target_b));
        sv_set_homed(true);
        if (sv_get_fault() == FAULT_NONE) sv_set_state(STATE_IDLE);
        report_printf("OK SETZERO q1=%.2f q2=%.2f\n", sp->target_a, sp->target_b);
        sp_done();
        break;

    case MOTION_HOME: {
        if (HOMING_MODE != HOMING_SWITCHES) {
            report_line("ERR HOME no disponible sin finales de carrera: usa SETZERO");
            sp_fail(ERR_NO_IMPLEMENTADO);
            break;
        }
        const HomingResult_t r = homing_all();
        if (r == HOMING_OK) {
            sv_set_homed(true);
            sv_set_state(STATE_IDLE);
            int32_t s1, s2; motion_get_steps(&s1, &s2);
            persist_save_home(s1, s2);
            report_printf("OK HOME q1=%.2f q2=%.2f\n",
                          kin_steps_to_deg(s1), kin_steps_to_deg(s2));
            sp_done();
        } else {
            sv_set_homed(false);
            sv_set_fault(FAULT_HOMING_TIMEOUT);
            report_printf("ERR HOME %s\n", homing_result_name(r));
            sp_fail(ERR_ABORTADO);
        }
        g_exec = EXEC_IDLE;
        break;
    }

    case MOTION_JOG: {
        /* JOG es relativo y siempre lento: es el modo de enseñar posiciones
         * a mano, donde importa el control fino, no la velocidad. */
        FastAccelStepper *st = motion_stepper(sp->axis_id);
        if (!st) { report_line("ERR AXIS"); sp_fail(ERR_MOTOR_INVALIDO); break; }

        const float cur    = kin_steps_to_deg(st->getCurrentPosition());
        const float target = cur + sp->target_a;
        const float lo = (sp->axis_id == 1) ? A1_MIN_DEG : A2_MIN_DEG;
        const float hi = (sp->axis_id == 1) ? A1_MAX_DEG : A2_MAX_DEG;

        if (sv_is_homed() && (target < lo || target > hi)) {
            report_printf("ERR JOG_LIMIT destino=%.2f rango=[%.1f,%.1f]\n", target, lo, hi);
            sp_fail(ERR_FUERA_DE_RANGO);
            break;
        }
        st->setSpeedInHz(JOG_SPEED_HZ);
        st->setAcceleration(JOG_ACCEL);
        st->moveTo(kin_deg_to_steps(target));
        g_exec = EXEC_POINT;
        sv_set_state(STATE_MOVING);
        break;
    }

    case MOTION_MOVJ: {
        if (!sv_is_homed()) { report_line("ERR NOT_HOMED"); sp_fail(ERR_SIN_CERO); break; }
        if (!kin_joints_in_limits(sp->target_a, sp->target_b)) {
            report_printf("ERR JOINT_LIMIT q1=%.2f q2=%.2f\n", sp->target_a, sp->target_b);
            sp_fail(ERR_FUERA_DE_RANGO);
            break;
        }
        const Point_t p = kin_forward(sp->target_a, sp->target_b);
        if (kin_point_in_workspace(p.x, p.y) != IK_OK) {
            report_printf("ERR WORKSPACE destino=(%.1f,%.1f)\n", p.x, p.y);
            sp_fail(ERR_FUERA_DE_RANGO);
            break;
        }
        {
            /* Los extremos son validos; falta el camino. Ver
             * MOVJ_VALIDATE_SAMPLES en config.h. */
            float q1, q2;
            motion_get_joints(&q1, &q2);
            Point_t fail;
            if (kin_validate_joint_path(q1, q2, sp->target_a, sp->target_b,
                                        MOVJ_VALIDATE_SAMPLES, SUPERVISOR_TOL_DEG,
                                        SUPERVISOR_TOL_MM, &fail) != IK_OK) {
                report_printf("ERR MOVJ_TRAYECTORIA sale en (%.1f,%.1f): "
                              "usa un punto intermedio o MOVL\n", fail.x, fail.y);
                sp_fail(ERR_TRAYECTORIA);
                break;
            }
        }
        if (!start_movj_steps(kin_deg_to_steps(sp->target_a),
                              kin_deg_to_steps(sp->target_b), sp->speed_pct))
            sp_done();                       /* ya estaba en el destino */
        break;
    }

    case MOTION_MOVL:
        if (!sv_is_homed()) { report_line("ERR NOT_HOMED"); sp_fail(ERR_SIN_CERO); break; }
        start_movl(sp->target_a, sp->target_b, sp->speed_pct);
        break;

    case MOTION_TEST:
        run_test((int32_t)sp->target_a, sp->aux);
        g_cur_active = false;                /* TEST es solo de la consola */
        break;

    case MOTION_STOP:
        /* Ruta secundaria: lo normal es que un STOP llegue por
         * sv_request_abort() y no por la cola (ver types.h). Se atiende aqui
         * tambien por si algun productor futuro lo encola. */
        sv_request_abort(FAULT_NONE);
        g_cur_active = false;
        break;

    case MOTION_GRIPPER: {
        /* aux = angulo; target_a = espera en ms (0 = GRIP_SETTLE_MS). El
         * brazo no se mueve mientras tanto: los dos ejes siguen sostenidos. */
        if (!gripper_angle_valid(sp->aux)) {
            report_printf("ERR GRIP_RANGO %ld fuera de [%d, %d]\n",
                          (long)sp->aux, GRIP_MIN_DEG, GRIP_MAX_DEG);
            sp_fail(ERR_FUERA_DE_RANGO);
            break;
        }
        const uint32_t wait = (sp->target_a > 0.5f) ? (uint32_t)sp->target_a : GRIP_SETTLE_MS;
        gripper_write((uint8_t)sp->aux);
        g_grip_until_ms = millis() + wait;
        g_exec = EXEC_GRIP;
        report_printf("OK GRIP %ld grados, espera %lu ms\n", (long)sp->aux, (unsigned long)wait);
        break;
    }

    default:
        report_line("ERR UNKNOWN_MOTION_TYPE");
        sp_fail(ERR_CMD_DESCONOCIDO);
        break;
    }
}

/* ===========================================================================
 * TaskMotion  -  nucleo 1, prioridad 5
 * ===========================================================================
 * POR QUE HACE POLLING CADA 5 ms Y NO SE BLOQUEA EN LA COLA
 * --------------------------------------------------------
 * Un xQueueReceive con espera infinita seria mas elegante, pero la tarea
 * tiene tres trabajos ademas de recibir ordenes:
 *      - refrescar el objetivo del interpolador lineal (MOVL)
 *      - detectar que un movimiento termino
 *      - atender el paro fuera de banda en milisegundos
 * Ninguno de los tres genera un evento de cola. El tick de 5 ms cubre los
 * tres con un coste de CPU despreciable.
 *
 * El vTaskDelay del final NO ES OPCIONAL. Esta tarea tiene prioridad 5 en el
 * nucleo 1, por encima de la tarea interna de FastAccelStepper. Si no cediera
 * CPU, ahogaria al generador de rampas y la tarea idle del nucleo 1 nunca
 * correria: el watchdog reiniciaria el ESP32 a los pocos segundos.
 * -------------------------------------------------------------------------*/
void TaskMotion(void *pv)
{
    (void)pv;
    Setpoint_t sp;

    for (;;) {
        sv_estop_poll();                 /* hongo de paro: ver supervisor.cpp */

        if (sv_abort_requested()) {
            if (sv_get_fault() == FAULT_EMERGENCY) motion_emergency_stop();
            else                                   motion_decelerate_stop();
            sv_clear_abort();
            g_exec = EXEC_STOPPING;
        }

        switch (g_exec) {

        case EXEC_IDLE:
            /* Solo se toma una orden con los dos ejes detenidos: si quedara un
             * micropaso de sostenimiento en vuelo, SETZERO redefiniria la
             * posicion con el motor moviendose. Un micropaso tarda ~1 ms y el
             * tick es de 5 ms, asi que en la practica no retrasa nada. */
            if (!g_a1->isRunning() && !g_a2->isRunning() &&
                xQueueReceive(setpointQueue, &sp, 0) == pdTRUE) {
                dispatch(&sp);
            }
            if (g_exec == EXEC_IDLE) hold_dither();
            break;

        case EXEC_POINT:
            if (!g_a1->isRunning() && !g_a2->isRunning()) {
                g_exec = EXEC_IDLE;
                if (sv_get_state() == STATE_MOVING) sv_set_state(STATE_IDLE);
                sp_done();
            } else {
                hold_dither();          /* sostiene el eje que no participa */
            }
            break;

        case EXEC_LINE:
            line_tick();
            break;

        case EXEC_GRIP:
            if ((int32_t)(millis() - g_grip_until_ms) >= 0) {
                g_exec = EXEC_IDLE;
                sp_done();
            }
            hold_dither();              /* el brazo sigue quieto y sostenido */
            break;

        case EXEC_STOPPING:
            if (!g_a1->isRunning() && !g_a2->isRunning()) {
                g_exec = EXEC_IDLE;
                /* Si habia un setpoint en curso, se le avisa a la PC que no
                 * llego a su destino: una subrutina que esperaba su DONE no
                 * se queda colgada para siempre. */
                sp_fail(ERR_ABORTADO);
                /* Distinguir una parada normal de una por fallo importa: la
                 * primera deja el robot listo para seguir, la segunda exige
                 * un CLEAR explicito del usuario. Antes ambas reportaban
                 * "EVT STOPPED" y no habia forma de saber cual fue. */
                const FaultCode_t f = sv_get_fault();
                if (f == FAULT_NONE) {
                    sv_set_state(STATE_STOPPED);
                    report_line("EVT STOPPED");
                } else if (f == FAULT_EMERGENCY) {
                    sv_set_state(STATE_FAULT);
                    /* Tiempo desde que se presiono el hongo hasta brazo quieto:
                     * es la cifra que pide la prueba de aceptacion (< 50 ms). */
                    report_printf("EVT PARO_EMERGENCIA detenido en %lu ms. "
                                  "Libera el hongo y manda CLEAR\n",
                                  (unsigned long)sv_estop_elapsed_ms());
                } else {
                    sv_set_state(STATE_FAULT);
                    report_printf("EVT FAULT %s (escribe CLEAR para continuar)\n",
                                  sv_fault_name(f));
                }
            }
            break;
        }

        vTaskDelay(pdMS_TO_TICKS(MOTION_TICK_MS));
    }
}

/* ===========================================================================
 * INICIALIZACION
 * ===========================================================================*/
void motion_init(void)
{
    /* engine.init(1) ancla la tarea interna de FastAccelStepper al nucleo 1,
     * junto con el resto del movimiento. Si se dejara en el nucleo 0, el
     * stack de WiFi (que vive ahi) introduciria jitter en el refresco de las
     * rampas. Requiere FastAccelStepper >= 0.30. */
    engine.init(CORE_MOTION);

    g_a1 = engine.stepperConnectToPin(PIN_A1_PUL);
    g_a2 = engine.stepperConnectToPin(PIN_A2_PUL);

    if (!g_a1 || !g_a2) {
        /* Ocurre si los pines no admiten salida o si se superaron los
         * canales RMT disponibles. Es un fallo fatal de configuracion. */
        report_line("ERR FATAL: no se pudo conectar los steppers");
        return;
    }

    /* dir_change_delay_us: el TB6600 exige ~5 us de establecimiento de DIR
     * antes del flanco de PUL. Sin este retardo, el primer paso tras un
     * cambio de sentido se ejecuta en la direccion anterior: el error clasico
     * de "pierde un paso cada vez que invierte". */
    g_a1->setDirectionPin(PIN_A1_DIR, A1_DIR_HIGH_COUNTS_UP, DIR_CHANGE_DELAY_US);
    g_a2->setDirectionPin(PIN_A2_DIR, A2_DIR_HIGH_COUNTS_UP, DIR_CHANGE_DELAY_US);

    /* ENA NO se registra en FastAccelStepper a proposito.
     * La libreria ofrece setAutoEnable(), que libera los drivers cuando el
     * eje lleva un rato quieto. En un brazo horizontal es una funcion util
     * que ahorra calor; en ESTE brazo, que trabaja en plano vertical, soltar
     * los drivers significa que el brazo SE CAE. El pin se controla a mano
     * desde supervisor.cpp y solo el comando DISABLE lo libera. */

    g_a1->setSpeedInHz(JOG_SPEED_HZ);
    g_a1->setAcceleration(JOG_ACCEL);
    g_a2->setSpeedInHz(JOG_SPEED_HZ);
    g_a2->setAcceleration(JOG_ACCEL);

    g_a1->setCurrentPosition(0);
    g_a2->setCurrentPosition(0);
}
