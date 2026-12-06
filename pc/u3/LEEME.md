# U3: software de la PC (visión, minimax y orquestador)

Arquitectura: **PC (cámara, visión, minimax) → protocolo serial U2 → ESP32 (movimiento y pinza)**.

## Instalación

```
pip install opencv-python numpy pytest
python -m pytest -q tests      # 9 pruebas, sin robot ni cámara
python orquestador.py --sim    # juegas contra el minimax por teclado
```

## Archivos

| Archivo | Qué hace |
|---|---|
| `conecta4.py` | Reglas, detección de victoria, minimax con poda alfa-beta |
| `vision.py` | ArUco, homografía cámara a robot, lectura de las 42 celdas por color HSV |
| `rutinas.py` | **Rutinas enseñadas** (HOME, TOMAR_FICHA, COL1–COL7) y su ejecución |
| `rutinas.json` | Lo que enseñas en el pendant: los pasos de cada rutina, la pinza y el modo sin pinza |
| `orquestador.py` | Programa maestro: máquina de estados del juego; llama a las rutinas |
| `robot_adapter.py` | Puente a `pc/robot.py` (protocolo de la U2) y robot simulado |
| `config.json` | Puerto, cámara, tablero, puntos de calibración (marco de la base) |
| `generar_aruco.py` | Marcador de 30 mm |
| `tests/` | 22 pruebas, sin robot ni cámara: `python -m pytest -q tests` |

## Cómo se programa el robot (como un robot industrial)

Rutinas fijas, cada una con SUS puntos en orden, editadas en el pendant (panel *Rutinas*):

| Rutina | Qué hace |
|---|---|
| `HOME` | Pose de descanso, alta y libre |
| `TOMAR_FICHA` | Por ejemplo: abrir, acercarse, bajar a la ficha, cerrar, subir a un lugar seguro |
| `COL1` … `COL7` | Puntos de paso (opcionales) y, al final, el punto de SOLTAR (ficha 5 mm sobre el embudo) |

En una COL, el robot llega 30 mm arriba del punto de soltar, baja lento, suelta y sube solo.
*Generar COL2 a COL7* calcula los puntos de soltar desde el de COL1 (+28 mm cada una); quedan
"por validar" hasta que los re-grabes. El programa maestro (`orquestador.py`) encadena
`HOME` → `TOMAR_FICHA` → `COLn` → `HOME`. Todo se guarda en `rutinas.json`.

Antes de cada MOVJ la PC revisa su curva: si la ficha o el codo pasarían por el tablero, se
detiene sin mover el robot. Modo *Sin pinza*: el robot hace todo y te pide soltar la ficha.

## Ubicación del tablero

- Su borde del lado de la pared a **140 mm de la cara de la pared** (columna 1 en x = 126 mm,
  columna 7 en x = 294 mm), con un tope fijo para volver a ponerlo igual tras calibrar.
- La **estación de toma ENTRE la pared y el tablero**: centro de la ficha a unos 70 mm de la
  vertical del hombro (x = 70 mm) y a la altura de soltar
  (199 mm sobre la mesa). A la derecha del tablero el brazo tendría que estirarse casi al límite.

## Por qué la homografía es exacta aquí

El tablero está dentro del plano del brazo. Una homografía relaciona dos planos, así que conecta los pixeles con X, Y del robot sin aproximación:

    p_imagen ~ H · p_robot

La calibración mueve la pinza, con el ArUco, a 9 puntos conocidos, y resuelve H con `cv2.findHomography`. Dos condiciones:

- **Se calibra con el tablero retirado**: los puntos caen donde está el tablero, que está en el plano del brazo. Después se regresa a sus topes.
- **El centro del ArUco debe estar en el centro de la ficha sujeta**: pégalo en una tarjeta redonda que la pinza sujete como ficha. Si estuviera en otra parte de la pinza, el desfase giraría con ella de un punto a otro y deformaría la homografía.

## Orden de puesta en marcha

Todo desde `pc/u3`, con el pendant CERRADO (usan el mismo puerto COM). Antes,
en el pendant: ENABLE + SETZERO, y las rutinas grabadas (panel Rutinas).

1. `python orquestador.py --jugar 1` (y 4, 7): ensayo del ciclo TOMAR_FICHA -> COLn -> HOME, sin cámara.
2. `python orquestador.py --camara`: vista en vivo, sin robot ni calibración. Si abre la cámara de la laptop, **N** pasa a la siguiente y **G** guarda la elegida en `config_local.json` (fuera de git). Acomódala: debe ver el tablero completo y la zona de calibración. Con el ArUco en la pinza, debe salir en verde. F guarda una foto en `camara.png`.
3. `python orquestador.py --calibrar`: con el tablero RETIRADO. Muestra la cámara en vivo; ESPACIO empieza. Recorre los 9 `puntos_calibracion` y al final dibuja las celdas sobre la imagen. Un error menor de 3 px está bien. Después regresa el tablero a sus topes. La cámara ya no se mueve.
   **Sin marcador:** `python orquestador.py --calibrar-clic` (sin robot): clic en el centro de 4 huecos de las esquinas (col 1 abajo, col 7 abajo, col 7 arriba, col 1 arriba; col 1 = la más cercana a la pared del robot). Dibuja los 42 huecos para comprobar; ENTER guarda.
4. `python orquestador.py --colores`: los círculos deben caer en las celdas; C imprime el H/S/V de cada celda. Los rangos (`sat_min`, `val_min`, `rojo`, `amarillo`) se ajustan en `config.json` → `colores`, sin tocar `vision.py`.
5. `python orquestador.py`: partida completa.

Con `calibracion.json` hecho, `--camara` también dibuja las celdas: sirve para comprobar antes de cada partida que la cámara no se movió.

## Tablero de dos caras (ventanas de Ø18 en ambas caras)

El profesor juega del lado contrario, así que en una celda vacía la cámara ve lo que hay detrás del tablero. Para que eso no se lea como ficha:
- `leer_jugada` solo evalúa la **celda libre más baja de cada columna**, que es la única donde puede aparecer una ficha nueva.
- **Confirmación de turno** (`"confirmar_turno": true`): el humano tira su ficha y presiona ESPACIO en la ventana `tablero`; solo entonces se lee, y la lectura debe repetirse 8 cuadros seguidos.
- Los rangos HSV se calibran con las fichas reales, estrechos y con saturación alta.
- Antes de la demostración, prueba con una persona detrás del tablero vestida de rojo y luego de amarillo.

## Cámara

- Fíjala de frente al tablero, a unos 40 cm, perpendicular a la cara del tablero.
- **Desactiva el enfoque, la exposición y el balance de blancos automáticos.** Si cambian, cambian los colores.
- Usa luz difusa y constante.
