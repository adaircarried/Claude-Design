/* =============================================================================
 *  Tests unitarios de cinematica  -  corren en la PC, SIN ESP32
 * =============================================================================
 *      pio test -e native
 *
 *  Por que esto vale la pena: la cinematica inversa que se prueba aqui es
 *  exactamente la que usara el Parcial 3 para convertir coordenadas de
 *  tablero en angulos. Un error de signo en la seleccion de rama del codo se
 *  manifiesta como "el brazo se voltea solo", y depurar eso con el hardware
 *  montado cuesta horas. Aqui se detecta en un segundo.
 * ---------------------------------------------------------------------------*/

#include <unity.h>
#include <math.h>
#include "kinematics.h"
#include "config.h"

#define TOL 0.01f

void setUp(void) {}
void tearDown(void) {}

/* --- Cinematica directa contra poses calculadas a mano ------------------ */
static void test_fk_brazo_estirado(void)
{
    /* q1=0, q2=0 -> totalmente extendido sobre +X: x = l1+l2 */
    Point_t p = kin_forward(0.0f, 0.0f);
    TEST_ASSERT_FLOAT_WITHIN(TOL, LINK_L1_MM + LINK_L2_MM, p.x);
    TEST_ASSERT_FLOAT_WITHIN(TOL, 0.0f,   p.y);
}

static void test_fk_hombro_vertical(void)
{
    /* q1=90, q2=0 -> recto hacia arriba */
    Point_t p = kin_forward(90.0f, 0.0f);
    TEST_ASSERT_FLOAT_WITHIN(TOL, 0.0f,   p.x);
    TEST_ASSERT_FLOAT_WITHIN(TOL, LINK_L1_MM + LINK_L2_MM, p.y);
}

static void test_fk_codo_plegado(void)
{
    /* q1=0, q2=180 -> el antebrazo vuelve sobre el brazo: x = l1-l2 */
    Point_t p = kin_forward(0.0f, 180.0f);
    TEST_ASSERT_FLOAT_WITHIN(TOL, LINK_L1_MM - LINK_L2_MM, p.x);
    TEST_ASSERT_FLOAT_WITHIN(TOL, 0.0f,  p.y);
}

static void test_fk_codo_90(void)
{
    /* q1=0, q2=90 -> (l1, l2) */
    Point_t p = kin_forward(0.0f, 90.0f);
    TEST_ASSERT_FLOAT_WITHIN(TOL, LINK_L1_MM, p.x);
    TEST_ASSERT_FLOAT_WITHIN(TOL, LINK_L2_MM, p.y);
}

/* Puntos de prueba derivados de la geometria de config.h, para que los tests
 * sigan valiendo si se corrigen L1/L2 al medir el robot. */
static float r_medio(void) { return 0.5f * (kin_effective_r_min() + WS_R_MAX_MM); }

/* El piso (WS_Y_MIN_MM) solo se puede probar si el brazo llega a el: con un
 * L1 corto, el brazo estirado hacia abajo queda por encima del piso. */
static bool piso_alcanzable(float x)
{
    return hypotf(x, WS_Y_MIN_MM - 5.0f) < WS_R_MAX_MM - SUPERVISOR_TOL_MM;
}

/* --- LA PRUEBA QUE MAS IMPORTA: ida y vuelta FK -> IK -> FK -------------
 * Barre el espacio de trabajo util y comprueba que resolver la inversa y
 * volver con la directa devuelve el mismo punto. Cubre a la vez los signos,
 * la seleccion de rama y los casos limite del atan2. */
static void test_ik_roundtrip_codo_abajo(void)
{
    int probados = 0;
    for (float x = -300.0f; x <= 300.0f; x += 20.0f) {
        for (float y = -200.0f; y <= 300.0f; y += 20.0f) {
            Joints_t j;
            if (kin_inverse(x, y, ELBOW_DOWN, &j) != IK_OK) continue;
            Point_t p = kin_forward(j.q1, j.q2);
            TEST_ASSERT_FLOAT_WITHIN(0.1f, x, p.x);
            TEST_ASSERT_FLOAT_WITHIN(0.1f, y, p.y);
            ++probados;
        }
    }
    TEST_ASSERT_GREATER_THAN(50, probados);   /* que realmente haya probado algo */
}

static void test_ik_roundtrip_codo_arriba(void)
{
    int probados = 0;
    for (float x = -300.0f; x <= 300.0f; x += 25.0f) {
        for (float y = -200.0f; y <= 300.0f; y += 25.0f) {
            Joints_t j;
            if (kin_inverse(x, y, ELBOW_UP, &j) != IK_OK) continue;
            Point_t p = kin_forward(j.q1, j.q2);
            TEST_ASSERT_FLOAT_WITHIN(0.1f, x, p.x);
            TEST_ASSERT_FLOAT_WITHIN(0.1f, y, p.y);
            ++probados;
        }
    }
    TEST_ASSERT_GREATER_THAN(20, probados);
}

/* --- Las dos ramas dan el mismo punto pero angulos distintos ------------ */
static void test_ik_dos_ramas_mismo_punto(void)
{
    Joints_t up, down;
    TEST_ASSERT_EQUAL(IK_OK, kin_inverse(r_medio(), 0.0f, ELBOW_UP,   &up));
    TEST_ASSERT_EQUAL(IK_OK, kin_inverse(r_medio(), 0.0f, ELBOW_DOWN, &down));

    Point_t pu = kin_forward(up.q1,   up.q2);
    Point_t pd = kin_forward(down.q1, down.q2);
    TEST_ASSERT_FLOAT_WITHIN(0.1f, pu.x, pd.x);
    TEST_ASSERT_FLOAT_WITHIN(0.1f, pu.y, pd.y);

    TEST_ASSERT_TRUE(up.q2 < 0.0f);     /* codo arriba = rama negativa */
    TEST_ASSERT_TRUE(down.q2 > 0.0f);   /* codo abajo  = rama positiva */
}

/* --- EL CODO "ARRIBA" TIENE QUE QUEDAR FISICAMENTE ARRIBA ----------------
 * Este test existe porque una version anterior tenia las etiquetas
 * invertidas y ninguno de los tests lo detecto: la ida y vuelta FK -> IK -> FK
 * sale perfecta con cualquier etiqueta, porque solo comprueba que la
 * matematica es coherente consigo misma, no que el nombre corresponda a la
 * realidad.
 *
 * Aqui se calcula donde queda el codo, (l1*cos q1, l1*sin q1), y se compara
 * con la altura de la recta hombro-efector en esa misma X. En un brazo que
 * trabaja en plano vertical sobre una mesa, confundir las dos ramas puede
 * llevar el codo contra la mesa. */
static float altura_codo_sobre_recta(float x, float y, ElbowConfig_t e)
{
    Joints_t j;
    TEST_ASSERT_EQUAL(IK_OK, kin_inverse(x, y, e, &j));
    const float q1 = j.q1 * 3.14159265f / 180.0f;
    const float ex = LINK_L1_MM * cosf(q1);
    const float ey = LINK_L1_MM * sinf(q1);
    return ey - (y / x) * ex;          /* > 0: codo por encima de la recta */
}

static void test_codo_arriba_queda_fisicamente_arriba(void)
{
    /* Radio y direccion (grados desde +X) de cada objetivo */
    const float objetivos[][2] = { {r_medio(), 15.0f}, {r_medio(), -15.0f},
                                   {0.9f * WS_R_MAX_MM, 0.0f},
                                   {0.9f * WS_R_MAX_MM, -30.0f} };
    for (unsigned i = 0; i < sizeof(objetivos) / sizeof(objetivos[0]); ++i) {
        const float a = objetivos[i][1] * 3.14159265f / 180.0f;
        const float x = objetivos[i][0] * cosf(a), y = objetivos[i][0] * sinf(a);
        TEST_ASSERT_TRUE(altura_codo_sobre_recta(x, y, ELBOW_UP)   > 1.0f);
        TEST_ASSERT_TRUE(altura_codo_sobre_recta(x, y, ELBOW_DOWN) < -1.0f);
    }
}

/* --- Validacion del espacio de trabajo ---------------------------------- */
static void test_fuera_de_alcance(void)
{
    Joints_t j;
    TEST_ASSERT_EQUAL(IK_OUT_OF_REACH, kin_inverse(WS_R_MAX_MM + 5.0f, 0.0f, ELBOW_DOWN, &j));
}

static void test_demasiado_cerca(void)
{
    Joints_t j;
    /* r = 10 mm, muy dentro del agujero central del anillo */
    TEST_ASSERT_EQUAL(IK_TOO_CLOSE, kin_inverse(10.0f, 0.0f, ELBOW_DOWN, &j));
}

static void test_por_debajo_de_la_mesa(void)
{
    Joints_t j;
    if (!piso_alcanzable(50.0f)) {                 /* el brazo no llega al piso */
        TEST_ASSERT_TRUE(kin_inverse(50.0f, WS_Y_MIN_MM - 5.0f, ELBOW_DOWN, &j) != IK_OK);
        return;
    }
    TEST_ASSERT_EQUAL(IK_BELOW_TABLE, kin_inverse(50.0f, WS_Y_MIN_MM - 5.0f, ELBOW_DOWN, &j));
}

/* U3: el brazo esta montado en una pared en X = -35 mm. Ni la punta ni el
 * codo pueden pasar de WS_X_MIN_MM. */
static void test_pared(void)
{
    Joints_t j;
    TEST_ASSERT_TRUE(WS_X_MIN_MM > WALL_X_MM);                  /* hay holgura */
    TEST_ASSERT_EQUAL(IK_WALL, kin_inverse(WS_X_MIN_MM - 5.0f, -200.0f, ELBOW_UP, &j));
    TEST_ASSERT_EQUAL(IK_OK,   kin_inverse(WS_X_MIN_MM + 5.0f, -200.0f, ELBOW_UP, &j));
    /* y los limites articulares de config.h nunca lo dejan llegar a la pared */
    TEST_ASSERT_TRUE(kin_joints_in_limits(A1_MIN_DEG, 0.0f));
}

/* U3: las columnas del tablero estan DEBAJO del hombro. Para cualquier punto
 * por debajo del hombro, ELBOW_UP (q2 < 0) es la solucion que deja el codo
 * mas LEJOS de la pared: cos(phi + a) > cos(phi - a) cuando sin(phi) < 0.
 * La columna 1 (x = -14 mm, a la altura de soltar) es el caso critico. */
static void test_codo_lejos_de_la_pared(void)
{
    const float y_soltar = 199.0f - SHOULDER_HEIGHT_MM;      /* marco del hombro */
    for (int k = 0; k < 7; ++k) {
        const float x = -14.0f + 28.0f * k;
        Joints_t up, down;
        TEST_ASSERT_EQUAL(IK_OK, kin_inverse(x, y_soltar, ELBOW_UP, &up));
        const IkResult_t rd = kin_inverse(x, y_soltar, ELBOW_DOWN, &down);
        const float codo_up = LINK_L1_MM * cosf(up.q1 * (float)M_PI / 180.0f);
        TEST_ASSERT_TRUE(codo_up > 0.0f);
        if (rd == IK_OK) {
            const float codo_down = LINK_L1_MM * cosf(down.q1 * (float)M_PI / 180.0f);
            TEST_ASSERT_TRUE(codo_up > codo_down);
        }
    }
}

/* --- EL CASO QUE JUSTIFICA VALIDAR LA RECTA COMPLETA --------------------
 * Los dos extremos son individualmente alcanzables, pero la recta que los une
 * se mete hacia el interior del anillo y a mitad de camino deja de serlo. Sin
 * esta validacion previa, MOVL arrancaria y el brazo se quedaria tirado a
 * media trayectoria en una pose arbitraria.
 *
 * (Este es el motivo por el que la recta bulge HACIA DENTRO: la cuerda entre
 * dos puntos de una corona circular siempre se acerca mas al centro que sus
 * extremos. La violacion por exceso de alcance no puede darse a mitad de
 * camino, solo en los extremos.) */
static void test_recta_valida_en_extremos_falla_en_medio(void)
{
    /* Dos puntos a 5 mm por fuera del radio minimo, a -20 y -70 grados (hacia
     * el tablero). La mitad de la cuerda queda a r0 * cos(25) < r_min. */
    const float r0 = kin_effective_r_min() + 5.0f;
    const float d2r = 3.14159265f / 180.0f;
    Point_t a = { r0 * cosf(-20.0f * d2r), r0 * sinf(-20.0f * d2r) };
    Point_t b = { r0 * cosf(-70.0f * d2r), r0 * sinf(-70.0f * d2r) };

    /* Los dos extremos, por separado, son perfectamente alcanzables */
    TEST_ASSERT_EQUAL(IK_OK, kin_inverse(a.x, a.y, ELBOW_UP, NULL));
    TEST_ASSERT_EQUAL(IK_OK, kin_inverse(b.x, b.y, ELBOW_UP, NULL));

    /* ...y sin embargo la recta entre ellos no lo es */
    Point_t fallo;
    IkResult_t r = kin_validate_line(a, b, ELBOW_UP, 40, &fallo);
    TEST_ASSERT_TRUE(r != IK_OK);

    /* el punto que falla esta por dentro del alcance efectivo */
    TEST_ASSERT_TRUE(hypotf(fallo.x, fallo.y) < kin_effective_r_min() + 1.0f);
}

/* --- El alcance efectivo lo impone el limite del codo, no la geometria ---
 * Con q2 acotado a +/-135 grados el codo no se cierra del todo, asi que el
 * radio minimo real (141.7 mm) es muy superior al geometrico (50 mm). Si este
 * test empieza a fallar es porque cambiaste A2_MIN_DEG/A2_MAX_DEG, y entonces
 * hay que revisar tambien WS_R_MIN_MM. */
static void test_alcance_efectivo(void)
{
    const float rmin = kin_effective_r_min();
    const float rmax = kin_effective_r_max();

    /* Ley de cosenos con q2 en su limite: 159.3 mm con L1 220, L2 190 */
    const float c = cosf(A2_MAX_DEG * 3.14159265f / 180.0f);
    const float esperado = sqrtf(LINK_L1_MM * LINK_L1_MM + LINK_L2_MM * LINK_L2_MM
                                 + 2.0f * LINK_L1_MM * LINK_L2_MM * c);
    TEST_ASSERT_FLOAT_WITHIN(0.5f, esperado, rmin);
    TEST_ASSERT_TRUE(rmin > fabsf(LINK_L1_MM - LINK_L2_MM));
    TEST_ASSERT_TRUE(rmax <= LINK_L1_MM + LINK_L2_MM);
    TEST_ASSERT_TRUE(rmax > rmin);

    /* Un punto entre el radio geometrico y el efectivo NO debe aceptarse */
    Joints_t j;
    TEST_ASSERT_TRUE(kin_inverse(rmin - 10.0f, 0.0f, ELBOW_DOWN, &j) != IK_OK);
}

static void test_recta_valida(void)
{
    Point_t a = { 150.0f, 100.0f };
    Point_t b = { 250.0f, 100.0f };
    TEST_ASSERT_EQUAL(IK_OK, kin_validate_line(a, b, ELBOW_DOWN, 40, NULL));
}

/* --- Conversion grados <-> micropasos ----------------------------------- */
static void test_conversion_pasos(void)
{
    /* Una vuelta completa de articulacion = 16000 micropasos */
    TEST_ASSERT_EQUAL_INT32(16000, kin_deg_to_steps(360.0f));
    TEST_ASSERT_EQUAL_INT32(4000,  kin_deg_to_steps(90.0f));
    TEST_ASSERT_EQUAL_INT32(-4000, kin_deg_to_steps(-90.0f));

    /* 1 grado = 44.444 micropasos -> redondea a 44, no a 45.
     * Y el redondeo debe ser SIMETRICO: un cast a int truncaria hacia cero y
     * sesgaria sistematicamente los movimientos negativos medio paso. */
    TEST_ASSERT_EQUAL_INT32( 44, kin_deg_to_steps( 1.0f));
    TEST_ASSERT_EQUAL_INT32(-44, kin_deg_to_steps(-1.0f));
    for (float d = 0.5f; d < 120.0f; d += 7.3f)
        TEST_ASSERT_EQUAL_INT32(-kin_deg_to_steps(d), kin_deg_to_steps(-d));

    TEST_ASSERT_FLOAT_WITHIN(0.001f, 90.0f, kin_steps_to_deg(4000));
}

/* --- Limites articulares ------------------------------------------------ */
static void test_limites_articulares(void)
{
    TEST_ASSERT_TRUE (kin_joints_in_limits(0.0f, 0.0f));
    TEST_ASSERT_TRUE (kin_joints_in_limits(A1_MIN_DEG, A2_MAX_DEG));
    TEST_ASSERT_FALSE(kin_joints_in_limits(A1_MIN_DEG - 1.0f, 0.0f));
    TEST_ASSERT_FALSE(kin_joints_in_limits(0.0f, A2_MAX_DEG + 1.0f));
}

/* --- La pose de referencia del cero enseñado debe ser usable ------------
 * SETZERO sin argumentos asigna ZERO_POSE_*. Si esa pose cayera fuera de los
 * limites o del espacio de trabajo, el supervisor dispararia un fallo en
 * cuanto se ejecutara. Y debe estar en la rama de codo arriba, que es la
 * configuracion por defecto, para que un MOVL funcione justo despues. */
static void test_pose_de_referencia_es_valida(void)
{
    TEST_ASSERT_TRUE(kin_joints_in_limits(ZERO_POSE_Q1_DEG, ZERO_POSE_Q2_DEG));
    const Point_t p = kin_forward(ZERO_POSE_Q1_DEG, ZERO_POSE_Q2_DEG);
    TEST_ASSERT_EQUAL(IK_OK, kin_point_in_workspace(p.x, p.y));
    TEST_ASSERT_TRUE(ZERO_POSE_Q2_DEG < 0.0f);           /* codo arriba */

    /* Y la inversa del punto devuelve la misma pose en esa rama */
    Joints_t j;
    TEST_ASSERT_EQUAL(IK_OK, kin_inverse(p.x, p.y, ELBOW_UP, &j));
    TEST_ASSERT_FLOAT_WITHIN(0.05f, ZERO_POSE_Q1_DEG, j.q1);
    TEST_ASSERT_FLOAT_WITHIN(0.05f, ZERO_POSE_Q2_DEG, j.q2);
}

/* Los paros "sin motivo" del 31 oct: un destino justo en un borde es valido,
 * pero el redondeo a micropasos y el HOLD_DITHER lo sacan del borde por un
 * micropaso. El supervisor debe tolerarlo; un exceso de verdad, no. */
static void test_supervisor_tolera_un_micropaso_en_el_borde(void)
{
    const float micropaso = 1.0f / STEPS_PER_DEG;

    /* Limite articular: un micropaso de mas */
    TEST_ASSERT_FALSE(kin_joints_in_limits(A1_MAX_DEG + micropaso, -90.0f));
    TEST_ASSERT_TRUE(kin_joints_in_limits_tol(A1_MAX_DEG + micropaso, -90.0f,
                                              SUPERVISOR_TOL_DEG));
    /* ... pero un grado de mas sigue siendo un fallo */
    TEST_ASSERT_FALSE(kin_joints_in_limits_tol(A1_MAX_DEG + 1.0f, -90.0f,
                                               SUPERVISOR_TOL_DEG));

    /* Espacio de trabajo: una decima de mm bajo la mesa */
    if (piso_alcanzable(50.0f)) {
    TEST_ASSERT_EQUAL(IK_BELOW_TABLE, kin_point_in_workspace(50.0f, WS_Y_MIN_MM - 0.1f));
    TEST_ASSERT_EQUAL(IK_OK, kin_point_in_workspace_tol(50.0f, WS_Y_MIN_MM - 0.1f,
                                                        SUPERVISOR_TOL_MM));
    TEST_ASSERT_EQUAL(IK_BELOW_TABLE, kin_point_in_workspace_tol(50.0f, WS_Y_MIN_MM - 5.0f,
                                                                 SUPERVISOR_TOL_MM));
    }
    /* Y el margen no lleva a la singularidad del brazo estirado */
    TEST_ASSERT_TRUE(WS_R_MAX_MM + SUPERVISOR_TOL_MM < LINK_L1_MM + LINK_L2_MM);
    TEST_ASSERT_TRUE(WS_R_MIN_MM - SUPERVISOR_TOL_MM > fabsf(LINK_L1_MM - LINK_L2_MM));
}

/* Un MOVL que arranca desde un punto un micropaso bajo la mesa (donde quedo
 * el brazo tras ir a y = WS_Y_MIN) y corre sobre el borde es valido. */
static void test_movl_desde_un_borde_redondeado(void)
{
    if (!piso_alcanzable(80.0f)) return;     /* con este L1 no hay ese borde */
    const Point_t a = {  40.0f, WS_Y_MIN_MM - 0.05f };
    const Point_t b = {  80.0f, WS_Y_MIN_MM };
    TEST_ASSERT_TRUE(kin_validate_line(a, b, ELBOW_UP, 40, NULL) != IK_OK);
    TEST_ASSERT_EQUAL(IK_OK, kin_validate_line_tol(a, b, ELBOW_UP, 40,
                                                   SUPERVISOR_TOL_DEG,
                                                   SUPERVISOR_TOL_MM, NULL));
}

/* Un MOVJ entre dos poses validas puede pasar fuera del espacio en medio:
 * de (-95,+40) a (-60,-50) el codo cruza por q2 = 0 con el brazo apuntando
 * hacia abajo y estirado, a y = -408, bajo la mesa. Debe rechazarse ANTES de
 * arrancar, no frenarse a medio camino. */
static void test_movj_que_baja_de_la_mesa_en_medio(void)
{
    TEST_ASSERT_TRUE(kin_joints_in_limits(-95.0f, 40.0f));
    TEST_ASSERT_TRUE(kin_joints_in_limits(-60.0f, -50.0f));
    const Point_t pa = kin_forward(-95.0f, 40.0f);
    const Point_t pb = kin_forward(-60.0f, -50.0f);
    TEST_ASSERT_EQUAL(IK_OK, kin_point_in_workspace(pa.x, pa.y));
    TEST_ASSERT_EQUAL(IK_OK, kin_point_in_workspace(pb.x, pb.y));

    Point_t fallo;
    const IkResult_t r = kin_validate_joint_path(-95.0f, 40.0f, -60.0f, -50.0f,
                                                 MOVJ_VALIDATE_SAMPLES,
                                                 SUPERVISOR_TOL_DEG,
                                                 SUPERVISOR_TOL_MM, &fallo);
    TEST_ASSERT_TRUE(r != IK_OK);
    TEST_ASSERT_TRUE(fallo.y < WS_Y_MIN_MM || sqrtf(fallo.x * fallo.x + fallo.y * fallo.y) > WS_R_MAX_MM);
}

/* Y un MOVJ normal (de la pose de referencia a un punto de juego) pasa. */
static void test_movj_normal_es_valido(void)
{
    TEST_ASSERT_EQUAL(IK_OK, kin_validate_joint_path(ZERO_POSE_Q1_DEG, ZERO_POSE_Q2_DEG,
                                                     60.0f, -60.0f,
                                                     MOVJ_VALIDATE_SAMPLES,
                                                     SUPERVISOR_TOL_DEG,
                                                     SUPERVISOR_TOL_MM, NULL));
}

int main(int, char **)
{
    UNITY_BEGIN();
    RUN_TEST(test_fk_brazo_estirado);
    RUN_TEST(test_fk_hombro_vertical);
    RUN_TEST(test_fk_codo_plegado);
    RUN_TEST(test_fk_codo_90);
    RUN_TEST(test_ik_roundtrip_codo_abajo);
    RUN_TEST(test_ik_roundtrip_codo_arriba);
    RUN_TEST(test_ik_dos_ramas_mismo_punto);
    RUN_TEST(test_codo_arriba_queda_fisicamente_arriba);
    RUN_TEST(test_fuera_de_alcance);
    RUN_TEST(test_demasiado_cerca);
    RUN_TEST(test_por_debajo_de_la_mesa);
    RUN_TEST(test_pared);
    RUN_TEST(test_codo_lejos_de_la_pared);
    RUN_TEST(test_recta_valida_en_extremos_falla_en_medio);
    RUN_TEST(test_alcance_efectivo);
    RUN_TEST(test_recta_valida);
    RUN_TEST(test_conversion_pasos);
    RUN_TEST(test_limites_articulares);
    RUN_TEST(test_pose_de_referencia_es_valida);
    RUN_TEST(test_supervisor_tolera_un_micropaso_en_el_borde);
    RUN_TEST(test_movl_desde_un_borde_redondeado);
    RUN_TEST(test_movj_que_baja_de_la_mesa_en_medio);
    RUN_TEST(test_movj_normal_es_valido);
    return UNITY_END();
}
