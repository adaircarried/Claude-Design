"""Prueba con imágenes sintéticas: se genera una vista en perspectiva conocida,
se calibra con el ArUco de la pinza y se lee el tablero."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import cv2, numpy as np
import vision as vi

# Homografía "real" (desconocida para el algoritmo): mm del robot -> px
def H_real():
    src = np.float32([[-60, 0], [260, 0], [260, 260], [-60, 260]])
    dst = np.float32([[230, 650], [1080, 620], [1010, 80], [290, 110]])  # cámara algo ladeada
    return cv2.getPerspectiveTransform(src, dst)

H = H_real()
def r2i(pts):
    return cv2.perspectiveTransform(np.float64(pts).reshape(-1, 1, 2), H).reshape(-1, 2)

def fondo():
    img = np.full((720, 1280, 3), 235, np.uint8)
    return img

def pegar_marcador(img, centro_mm, lado_mm=20):
    m = cv2.aruco.generateImageMarker(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), 0, 200)
    m = cv2.copyMakeBorder(m, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    x, y = centro_mm; h = lado_mm * 280 / 200 / 2
    esq_mm = [[x - h, y + h], [x + h, y + h], [x + h, y - h], [x - h, y - h]]   # arriba-izq primero (Y hacia arriba)
    dst = np.float32(r2i(esq_mm))
    src = np.float32([[0, 0], [279, 0], [279, 279], [0, 279]])
    W = cv2.getPerspectiveTransform(src, dst)
    warp = cv2.warpPerspective(cv2.cvtColor(m, cv2.COLOR_GRAY2BGR), W, (1280, 720), borderValue=(0, 0, 0))
    mask = cv2.warpPerspective(np.full((280, 280), 255, np.uint8), W, (1280, 720))
    img[mask > 0] = warp[mask > 0]
    return img

def test_calibracion_con_marcador():
    puntos = [(x, y) for x in (-20, 80, 180) for y in (60, 140, 220)]
    pares_r, pares_i = [], []
    for p in puntos:
        uv = vi.detectar_marcador(pegar_marcador(fondo(), p))
        assert uv is not None, f"no se detectó en {p}"
        pares_r.append(p); pares_i.append(uv)
    cal = vi.Calibracion.desde_pares(pares_r, pares_i)
    err_mm = np.abs(cal.imagen_a_robot(r2i([[50, 100]])) - [[50, 100]]).max()
    print(f"error de reproyección {cal.error_px:.2f} px, error en robot {err_mm:.2f} mm")
    assert cal.error_px < 2 and err_mm < 1.5

def test_lectura_tablero():
    geo = vi.GeometriaTablero(x_col1=-17, y_fila1=40)
    estado = [[0]*7 for _ in range(6)]
    estado[0][3], estado[0][2], estado[1][3], estado[0][6] = 1, 2, 2, 1
    img = fondo()
    # cuerpo del tablero azul y celdas
    marco = [[-17-16, 40-14], [-17+6*28+16, 40-14], [-17+6*28+16, 40+5*24+14], [-17-16, 40+5*24+14]]
    cv2.fillPoly(img, [np.int32(r2i(marco))], (160, 70, 20))
    col = {1: (20, 210, 240), 2: (30, 30, 220)}
    c = geo.centros()
    ang = np.linspace(0, 2*np.pi, 40)
    circ = lambda f, k, r: np.int32(r2i(np.stack([c[f, k, 0] + r*np.cos(ang), c[f, k, 1] + r*np.sin(ang)], 1)))
    for f in range(6):
        for k in range(7):
            if estado[f][k]:
                cv2.fillPoly(img, [circ(f, k, 9)], col[estado[f][k]])
            else:
                cv2.fillPoly(img, [circ(f, k, 9)], (235, 235, 235))             # fondo neutro detrás (pared o cartulina)
    img = cv2.add(img, np.random.default_rng(0).integers(0, 18, img.shape, dtype=np.uint8))
    cal = vi.Calibracion(H)
    leido = vi.leer_tablero(img, cal, geo, vi.Colores())
    assert leido == estado
    # con reglas del juego: el humano acaba de jugar la columna 7
    previo = [fila[:] for fila in estado]; previo[0][6] = 0
    assert vi.leer_jugada(img, previo, cal, geo, vi.Colores()) == estado


def test_cada_cuadro_se_lee_de_su_propia_imagen():
    """Regresión: el caché de HSV usaba id(frame); Python reutiliza la
    dirección de un cuadro liberado y se leía la imagen anterior."""
    cal = vi.Calibracion(np.eye(3))
    geo = vi.GeometriaTablero(x_col1=50, y_fila1=50, paso_col=40, paso_fila=40)
    col = vi.Colores()
    for i in range(100):
        rojo = i % 2 == 1
        f = np.full((300, 300, 3), (0, 0, 220) if rojo else (40, 200, 240), np.uint8)
        assert vi.leer_celda(f, cal, geo, col, 0, 0) == (vi.ROBOT if rojo else vi.HUMANO), i
        del f


def test_rangos_de_color_desde_config():
    """Los rangos HSV se ajustan en config.json sin tocar vision.py."""
    import orquestador as oq
    cfg = {"colores": {"_nota": "x", "humano": "amarillo", "robot": "rojo",
                       "sat_min": 50, "amarillo": [[25, 40]]}}
    col = oq.colores_de(cfg)
    assert col.sat_min == 50 and col.amarillo == ((25, 40),)
    assert col.clasificar((30, 60, 200)) == vi.HUMANO      # S 60 >= 50: ya no es vacía
    assert col.clasificar((20, 200, 200)) == vi.VACIO      # 20 quedó fuera del amarillo
    assert col.clasificar((5, 200, 200)) == vi.ROBOT       # rojo, rango por defecto


def test_votacion_no_se_deslava_con_el_borde():
    """7 dic: amarillas que no se detectaban. Si el círculo de muestreo toca el
    borde gris, el PROMEDIO baja la saturación y la celda sale vacía; la
    votación cuenta los píxeles amarillos y la ficha sí se ve."""
    import numpy as np
    col = vi.Colores()
    amarillo_palido = np.tile([28.0, 140.0, 200.0], (55, 1))
    borde_gris = np.tile([0.0, 10.0, 180.0], (45, 1))
    px = np.vstack([amarillo_palido, borde_gris])
    s_media = px[:, 1].mean()
    assert s_media < col.sat_min                       # el promedio la daría por vacía
    assert col.clasificar_pixeles(px) == vi.HUMANO     # la votación la ve amarilla
    # pocas manchas sueltas no cuentan como ficha
    assert col.clasificar_pixeles(np.vstack([amarillo_palido[:10], np.tile(borde_gris[0], (90, 1))])) == vi.VACIO
