"""Tests de la cinematica de la PC:  python -m unittest test_cinematica -v"""
import unittest

import cinematica as K


class TestCinematica(unittest.TestCase):

    def test_pose_de_referencia(self):
        # SETZERO: brazo horizontal, antebrazo colgando -> (L1, -L2) mm
        x, y = K.directa(0, -90)
        self.assertAlmostEqual(x, K.L1_MM, places=6)
        self.assertAlmostEqual(y, -K.L2_MM, places=6)
        q1, q2 = K.inversa(K.L1_MM, -K.L2_MM)
        self.assertAlmostEqual(q1, 0, places=6)
        self.assertAlmostEqual(q2, -90, places=6)

    def test_ida_y_vuelta(self):
        for x in range(150, 331, 30):
            for y in range(-200, 201, 40):
                try:
                    q1, q2 = K.inversa(x, y)
                except ValueError:
                    continue
                xx, yy = K.directa(q1, q2)
                self.assertAlmostEqual(xx, x, places=6)
                self.assertAlmostEqual(yy, y, places=6)

    def test_codo_arriba_es_q2_negativo(self):
        # Misma convencion que el firmware (corregida en oct 2026)
        self.assertLess(K.inversa(250, 100, codo_arriba=True)[1], 0)
        self.assertGreater(K.inversa(250, 100, codo_arriba=False)[1], 0)

    def test_marcos_base_y_hombro(self):
        # La columna 1 a la altura de soltar (marco de la base) -> marco del hombro
        x, y = K.base_a_hombro(-14, 199)
        self.assertEqual((x, y), (-14, 199 - K.H_HOMBRO_MM))
        self.assertEqual(K.hombro_a_base(x, y), (-14, 199))

    def test_fuera_de_alcance(self):
        with self.assertRaises(ValueError):
            K.inversa(K.L1_MM + K.L2_MM + 10, 0)
        # Mas cerca que |L1 - L2|: ni con el codo cerrado del todo
        if abs(K.L1_MM - K.L2_MM) > 1:
            with self.assertRaises(ValueError):
                K.inversa(abs(K.L1_MM - K.L2_MM) / 2, 0)


if __name__ == "__main__":
    unittest.main()
