#include "gripper.h"
#include "config.h"
#include <Arduino.h>

/* ===========================================================================
 * PWM DEL SERVO CON EL PERIFERICO LEDC
 * ===========================================================================
 * Un servo de modelismo lee el ANCHO del pulso, no el ciclo de trabajo:
 * 500 us = 0 grados, 2400 us = 180 grados, repetido cada 20 ms (50 Hz).
 *
 * Con 14 bits a 50 Hz, una cuenta del LEDC dura 20000 / 16384 = 1.22 us, o
 * sea 0.12 grados por cuenta: mucho mas fino que lo que distingue un SG90.
 *
 * LEDC es un periferico distinto del que usa FastAccelStepper (MCPWM/RMT), asi
 * que el servo no le roba canales a los motores.
 *
 * La API del LEDC cambio en el core Arduino 3.x: alli se configura por pin
 * (ledcAttach) en lugar de por canal (ledcSetup + ledcAttachPin).
 * -------------------------------------------------------------------------*/
static uint8_t g_deg = GRIP_OPEN_DEG;
static bool    g_released = true;          /* sin pulsos hasta el primer GRIP */
static uint32_t g_write_ms = 0;            /* millis() de la ultima orden     */

static uint32_t deg_to_duty(uint8_t deg)
{
    const uint32_t us = SERVO_PULSE_MIN_US +
        (uint32_t)(SERVO_PULSE_MAX_US - SERVO_PULSE_MIN_US) * deg / 180U;
    const uint32_t period_us = 1000000UL / SERVO_PWM_HZ;
    return us * ((1UL << SERVO_PWM_BITS) - 1UL) / period_us;
}

void gripper_init(void)
{
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcAttach(PIN_GRIPPER_SERVO, SERVO_PWM_HZ, SERVO_PWM_BITS);
#else
    ledcSetup(SERVO_LEDC_CHANNEL, SERVO_PWM_HZ, SERVO_PWM_BITS);
    ledcAttachPin(PIN_GRIPPER_SERVO, SERVO_LEDC_CHANNEL);
#endif
#if GRIP_OPEN_AT_BOOT
    gripper_write(GRIP_OPEN_DEG);
#endif
}

bool gripper_angle_valid(int32_t deg)
{
    return deg >= GRIP_MIN_DEG && deg <= GRIP_MAX_DEG;
}

void gripper_write(uint8_t deg)
{
    if (deg > 180) deg = 180;
    g_deg = deg;
    g_released = false;
    g_write_ms = millis();
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcWrite(PIN_GRIPPER_SERVO, deg_to_duty(deg));
#else
    ledcWrite(SERVO_LEDC_CHANNEL, deg_to_duty(deg));
#endif
}

uint8_t gripper_get(void) { return g_deg; }
bool    gripper_is_released(void) { return g_released; }
uint32_t gripper_ms_since_write(void) { return millis() - g_write_ms; }

/* Ciclo de trabajo 0 = sin pulsos. Un servo de modelismo sin pulsos deja de
 * corregir su posicion: queda suelto y deja de consumir corriente. Si estaba
 * trabado contra un tope, deja de zumbar y de calentarse. */
void gripper_release(void)
{
    g_released = true;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcWrite(PIN_GRIPPER_SERVO, 0);
#else
    ledcWrite(SERVO_LEDC_CHANNEL, 0);
#endif
}
