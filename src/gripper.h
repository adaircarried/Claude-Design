/* =============================================================================
 * gripper.h  -  Servo de la pinza (U3)
 * =============================================================================
 *
 * Solo genera el PWM del servo. NO decide cuando moverlo: eso llega por la
 * cola de setpoints (MOTION_GRIPPER) y lo ejecuta TaskMotion, igual que
 * cualquier movimiento (regla 1 del proyecto). Asi una subrutina
 * "baja - cierra - sube" se ejecuta en orden aunque la PC la mande de golpe.
 *
 * El servo NO avisa cuando llega: es lazo abierto. Por eso TaskMotion espera
 * un tiempo fijo (GRIP_SETTLE_MS) antes de dar el DONE.
 * ---------------------------------------------------------------------------*/
#pragma once
#include <stdint.h>

void    gripper_init(void);
bool    gripper_angle_valid(int32_t deg);   /* dentro de GRIP_MIN/MAX_DEG */
void    gripper_write(uint8_t deg);         /* sin validar: valida antes   */
uint8_t gripper_get(void);                  /* ultimo angulo mandado       */
void    gripper_release(void);              /* sin pulsos: servo suelto    */
bool    gripper_is_released(void);
uint32_t gripper_ms_since_write(void);      /* desde el ultimo gripper_write */
