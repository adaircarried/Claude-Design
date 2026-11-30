#include "persistence.h"
#include "config.h"
#include <Preferences.h>

static Preferences prefs;
static const char *NS = "arm";

void persist_init(void)
{
    /* false = lectura y escritura. El espacio de nombres "arm" queda
     * reservado; el Parcial 3 puede añadir claves sin migrar nada. */
    prefs.begin(NS, false);
}

void persist_save_config(uint16_t speed_pct, ElbowConfig_t elbow)
{
    prefs.putUShort("speed", speed_pct);
    prefs.putUChar("elbow2", (uint8_t)elbow);
}

void persist_load_config(uint16_t *speed_pct, ElbowConfig_t *elbow)
{
    if (speed_pct) *speed_pct = prefs.getUShort("speed", 50);
    /* Clave "elbow2" y no "elbow": la version anterior tenia las etiquetas
     * del codo invertidas, asi que un valor guardado con ella significaria
     * hoy lo contrario. Cambiar la clave descarta ese valor viejo y se
     * arranca con el valor por defecto correcto. */
    if (elbow)     *elbow     = (ElbowConfig_t)prefs.getUChar("elbow2", (uint8_t)ELBOW_UP);
}
