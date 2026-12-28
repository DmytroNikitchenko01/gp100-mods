#ifndef GP100_EXTRA_RUN_H
#define GP100_EXTRA_RUN_H

#include "audio/effects/effect_processor.h"
#include "audio/effects/extra/extra_effects.h"

/* A block with one of our own effects: gp100_effect_processor_process and _prepare_slot come here with its knobs, stored values as
 * they are. `initialize`: a preset was recalled, start from rest. */
bool gp100_extra_run(gp100_effect_processor_t *processor, gp100_effect_family_t family,
                     const gp100_effect_slot_state_t *slot, const gp100_extra_effect_t *extra, const float *stored,
                     float *interleaved_stereo, size_t frame_count, bool prepare_only, bool initialize);

/* The block starts from rest the next time it runs. */
void gp100_extra_restart(gp100_effect_processor_t *processor, gp100_effect_family_t family);

/* It goes on sounding while switched off: it has a "Trail" switch and that is on. */
bool gp100_extra_trail_on(const gp100_extra_effect_t *extra, const float *stored);

#endif
