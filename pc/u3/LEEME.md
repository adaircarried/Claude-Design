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
| `programa.py` | **Subrutinas enseñadas**: ejecuta las de `programas.json` con los puntos del pendant |
| `programas.json` | Las subrutinas (INICIO, TOMAR_FICHA, SOLTAR_EN_COLUMNA, JUGADA) y los ángulos de la pinza |
| `orquestador.py` | Programa maestro: máquina de estados del juego; llama a las subrutinas |
| `robot_adapter.py` | Puente a `pc/robot.py` (protocolo de la U2) y robot simulado |
| `config.json` | Puerto, cámara, tablero, puntos de calibración (marco de la base) |
| `generar_aruco.py` | Marcador de 30 mm |
| `tests/` | 15 pruebas, sin robot ni cámara: `python -m pytest -q tests` |

## Cómo se programa el robot (como un robot industrial)

1. **Puntos**: con el pendant, lleva el brazo con jog y pulsa *Guardar pose actual*. Nombres:
   `home`, `aprox_toma`, `toma`, `seguro`, `col1` ... `col7`. Se guardan en `pc/puntos.json` con sus ángulos exactos.
2. **Subrutinas**: en `programas.json`, listas de instrucciones que usan esos puntos:
   `MOVJ`, `MOVL` (con `dy` para pasar 30 mm arriba), `PINZA`, `ESPERA`, `OPERADOR`, `LLAMAR`.
   `col{n}` se vuelve `col4` cuando el programa maestro manda la columna 4.
3. **Probar**: panel *Subrutinas* del pendant, o `python orquestador.py --sub TOMAR_FICHA`,
   `python orquestador.py --jugar 4`.
4. **Programa maestro**: `python orquestador.py`. Cada decisión del minimax llama a
   `TOMAR_FICHA` y luego a `SOLTAR_EN_COLUMNA` con la columna elegida.

Antes de cada MOVJ la PC revisa su curva: si la ficha o el codo pasarían por el tablero, se
detiene sin mover el robot. Por eso el cruce hacia la columna es una recta (MOVL) 30 mm arriba.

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

1. `robot_adapter.py`: conecta `home`, `mover` y `pinza` a tu módulo de la U2. Cada llamada debe esperar el DONE.
2. Enseña con jog y copia en `config.json`: el home, el dispensador (aproximación y toma) y las 7 columnas.
3. Pega el ArUco en la pinza mirando a la cámara y corre `python orquestador.py --calibrar`. Un error menor de 2 px está bien.
4. Ajusta los colores: llama `vision.calibrar_colores(frame, cal, geo)` con fichas puestas y ajusta los rangos de `Colores`.
5. `python orquestador.py`.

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
