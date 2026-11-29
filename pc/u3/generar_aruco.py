"""Genera el marcador ArUco de la pinza (DICT_4X4_50, id 0) para imprimir.

    python generar_aruco.py            -> aruco_id0_30mm.png a 300 ppp
Imprime al 100 % (sin ajustar a página) y verifica con regla que mida 30 mm.
"""
import cv2

LADO_MM, DPI = 30, 300
px = round(LADO_MM / 25.4 * DPI)
m = cv2.aruco.generateImageMarker(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), 0, px)
m = cv2.copyMakeBorder(m, px // 5, px // 5, px // 5, px // 5, cv2.BORDER_CONSTANT, value=255)
cv2.imwrite(f"aruco_id0_{LADO_MM}mm.png", m)
print(f"aruco_id0_{LADO_MM}mm.png generado ({px} px de marcador a {DPI} ppp)")
