#ifndef GP100_CAR_ENGINE_H
#define GP100_CAR_ENGINE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The car of the Test drive screen (EXP Setting): a synthesised 12-cylinder engine.
 * The screen sets the switch and the pedal, the audio callback adds the sound. */
#define GP100_CAR_ENGINE_IDLE_RPM 850.0f
#define GP100_CAR_ENGINE_MAX_RPM 6800.0f

/* The Test Drive screen is open: the guitar fades out, and comes back when it closes. */
void gp100_car_engine_mute_guitar(bool mute);
void gp100_car_engine_switch(bool on);
void gp100_car_engine_set_pedal(float position);    /* 0 = heel, 1 = toe */
float gp100_car_engine_rpm(void);
bool gp100_car_engine_cranking(void);

/* True while gp100_car_engine_add has anything to do: also for the moments the engine runs down and the guitar comes back. */
bool gp100_car_engine_active(void);
/* Fade the guitar in interleaved stereo (+-1) and add the engine. */
void gp100_car_engine_add(float *interleaved, size_t frames);

#endif
