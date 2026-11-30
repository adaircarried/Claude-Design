/* =============================================================================
 * persistence.h  -  Memoria no volatil (NVS via Preferences)
 * =============================================================================
 *
 * Aisla el acceso a NVS en un solo modulo. Solo guarda la configuracion del
 * usuario (velocidad y rama del codo) ante un SAVE explicito. Los puntos
 * enseñados de la U3 viven en la PC (pc/u3/rutinas.json), no aqui.
 *
 * DESGASTE DE FLASH: la NVS del ESP32 aguanta del orden de 10^5 borrados por
 * sector. Por eso solo se escribe con SAVE, nunca en cada movimiento.
 * ---------------------------------------------------------------------------*/

#pragma once
#include <Arduino.h>
#include "types.h"

void persist_init(void);

/* Configuracion del usuario: velocidad y configuracion del codo. */
void persist_save_config(uint16_t speed_pct, ElbowConfig_t elbow);
void persist_load_config(uint16_t *speed_pct, ElbowConfig_t *elbow);
