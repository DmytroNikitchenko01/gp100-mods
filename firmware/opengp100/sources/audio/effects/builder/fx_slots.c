#include "fx_slots.h"

#include "audio/effects/effect_catalog.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static gp100_fx_slot_reader_t s_reader;
static uint32_t s_generation;
static gp100_fx_slot_info_t s_info[GP100_FX_SLOT_COUNT];
static const gp100_fx_slot_info_t s_empty;

/* One click of each knob, from its range. A switch and a knob that directly drives a list (off/on, a shape) keep whole steps. The app's
 * Editor has the same rule (editor/model.py, knob_step). */
static void knob_steps(const gp100_fxb_recipe_t *recipe, float *step)
{
    for (unsigned k = 0u; k < recipe->control_count; ++k) {
        const gp100_fxb_control_t *control = &recipe->control[k];
        const float span = control->max - control->min;
        const bool whole = floorf(control->min) == control->min && floorf(control->max) == control->max;

        step[k] = control->options != 0u ? 1.0f : span <= 2.0f ? 0.01f : span <= 20.0f && !whole ? 0.1f : 1.0f;
        for (unsigned m = 0u; m < recipe->map_count; ++m) {
            const gp100_fxb_map_t *map = &recipe->map[m];
            if (map->control == k && map->curve == GP100_FXB_DIRECT &&
                (GP100_FXB_BLOCK_INFO[recipe->block[map->block].type].choice_mask >> map->param & 1u) != 0u) {
                step[k] = 1.0f;
            }
        }
    }
}

static void read_slot(unsigned slot, gp100_fx_slot_info_t *info)
{
    /* parse scratch; the main loop is the only caller */
    static gp100_fxb_recipe_t recipe __attribute__((section(".sdram_bss"), aligned(4)));

    size_t size = 0u;
    const uint8_t *flash = s_reader != NULL ? s_reader((uint8_t)slot, &size) : NULL;
    size_t length;
    gp100_fxb_status_t status;

    memset(info, 0, sizeof(*info));
    if (flash == NULL || size < 16u) return;
    if (memcmp(flash, "OGFX", 4u) != 0) return;   /* erased (or foreign) = empty */
    length = (size_t)flash[8] | (size_t)flash[9] << 8 | (size_t)flash[10] << 16 | (size_t)flash[11] << 24;
    if (length < 16u || length > GP100_FXB_MAX_BLOB || length > size) {
        info->state = GP100_FX_SLOT_BAD;
        return;
    }
    info->length = (uint16_t)length;
    status = gp100_fxb_parse(flash, length, &recipe);
    if (status == GP100_FXB_OK) {
        info->state = GP100_FX_SLOT_OK;
        info->cost = (uint8_t)gp100_fxb_recipe_cost(&recipe);
        info->group = recipe.group;
        info->control_count = recipe.control_count;
        info->memory = (uint32_t)gp100_fxb_recipe_memory(&recipe);
        memcpy(info->name, recipe.name, sizeof(info->name));
        memcpy(info->short_name, recipe.short_name, sizeof(info->short_name));
        memcpy(info->control, recipe.control, sizeof(info->control));
        knob_steps(&recipe, info->step);
    } else {
        info->state = status == GP100_FXB_ERR_NEWER || status == GP100_FXB_ERR_FORMAT ? GP100_FX_SLOT_NEEDS_NEWER
                                                                                        : GP100_FX_SLOT_BAD;
        info->cost = 1u;
    }
}

/* The audio interrupt reads s_info while a slot is stored, so only a slot that changed is written, and only when it is read. */
static void refresh(void)
{
    static gp100_fx_slot_info_t fresh __attribute__((section(".sdram_bss"), aligned(4)));

    for (unsigned slot = 0u; slot < GP100_FX_SLOT_COUNT; ++slot) {
        read_slot(slot, &fresh);
        if (memcmp(&s_info[slot], &fresh, sizeof(fresh)) != 0) memcpy(&s_info[slot], &fresh, sizeof(fresh));
    }
}

void gp100_fx_slots_set_reader(gp100_fx_slot_reader_t reader)
{
    s_reader = reader;
    refresh();
    ++s_generation;
}

void gp100_fx_slots_changed(void)
{
    refresh();
    ++s_generation;
}

uint32_t gp100_fx_slots_generation(void)
{
    return s_generation;
}

const gp100_fx_slot_info_t *gp100_fx_slot_info(unsigned slot)
{
    return slot < GP100_FX_SLOT_COUNT ? &s_info[slot] : &s_empty;
}

const uint8_t *gp100_fx_slot_blob(unsigned slot, size_t *length)
{
    size_t size = 0u;
    const uint8_t *flash;

    if (slot >= GP100_FX_SLOT_COUNT || s_reader == NULL || s_info[slot].state == GP100_FX_SLOT_EMPTY) return NULL;
    flash = s_reader((uint8_t)slot, &size);
    if (flash == NULL || s_info[slot].length > size) return NULL;
    if (length != NULL) *length = s_info[slot].length;
    return flash;
}

const char *gp100_fx_slot_display_name(unsigned slot)
{
    const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);

    switch (info->state) {
    case GP100_FX_SLOT_OK: return info->name;
    case GP100_FX_SLOT_NEEDS_NEWER: return "Newer FW";
    case GP100_FX_SLOT_BAD: return "Bad FX";
    default: return "(empty)";
    }
}

size_t gp100_fx_slot_parameter_count(unsigned slot)
{
    const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);
    return info->state == GP100_FX_SLOT_OK && info->control_count > 0u ? info->control_count : 1u;
}

const char *gp100_fx_slot_parameter_name(unsigned slot, size_t index)
{
    const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);

    if (index >= gp100_fx_slot_parameter_count(slot)) return NULL;
    return info->state == GP100_FX_SLOT_OK && info->control_count > 0u ? info->control[index].name : "-";
}

bool gp100_fx_slot_parameter_range(unsigned slot, size_t index, float *minimum, float *maximum, float *def)
{
    const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);

    if (index >= gp100_fx_slot_parameter_count(slot) || minimum == NULL || maximum == NULL || def == NULL) return false;
    if (info->state == GP100_FX_SLOT_OK && info->control_count > 0u) {
        *minimum = info->control[index].min;
        *maximum = info->control[index].max;
        *def = info->control[index].def;
    } else {
        *minimum = 0.0f; *maximum = 99.0f; *def = 0.0f;
    }
    return true;
}

float gp100_fx_slot_parameter_step(unsigned slot, size_t index)
{
    const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);

    return info->state == GP100_FX_SLOT_OK && index < info->control_count ? info->step[index] : 1.0f;
}

int gp100_fx_slot_format_value(unsigned slot, size_t index, float value, char *output, size_t output_size)
{
    static const char *const units[] = {"", "Hz", "ms", "%", "dB", "x"};
    const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);
    char text[24];
    const bool ok = info->state == GP100_FX_SLOT_OK && index < info->control_count;
    const gp100_fxb_control_t *control = ok ? &info->control[index] : NULL;
    const float step = gp100_fx_slot_parameter_step(slot, index);
    const float span = ok ? control->max - control->min : 99.0f;

    if (index >= gp100_fx_slot_parameter_count(slot) || (output == NULL && output_size != 0u)) return -1;
    if (!ok) {
        (void)snprintf(text, sizeof(text), "-");
    } else if (control->options != 0u) {   /* a switch: the option's name, read from the recipe in flash */
        const float at = isfinite(value) ? value : control->def;
        const unsigned option = at <= 0.0f ? 0u : at >= control->max ? control->options - 1u : (unsigned)(at + 0.5f);
        size_t length = 0u;
        const uint8_t *blob = gp100_fx_slot_blob(slot, &length);
        if (!gp100_fxb_option_name(blob, length, (unsigned)index, option, text)) {
            (void)snprintf(text, sizeof(text), "%u", option + 1u);
        }
    } else if (step < 0.05f) {
        (void)snprintf(text, sizeof(text), "%.2f%s", (double)value, units[control->unit]);
    } else if (span <= 20.0f && !(step == 1.0f && span <= 2.0f)) {
        (void)snprintf(text, sizeof(text), "%.1f%s", (double)value, units[control->unit]);
    } else {
        (void)snprintf(text, sizeof(text), "%ld%s", (long)(value < 0.0f ? value - 0.5f : value + 0.5f), units[control->unit]);
    }
    if (output_size != 0u) {
        (void)snprintf(output, output_size, "%s", text);
    }
    return (int)strlen(text);
}

bool gp100_fx_slot_for_algorithm(size_t algorithm_index, unsigned *slot)
{
    if (algorithm_index < GP100_MODULATION_USER_FX || algorithm_index >= GP100_MODULATION_USER_FX + GP100_USER_FX_COUNT) {
        return false;
    }
    if (slot != NULL) *slot = (unsigned)(algorithm_index - GP100_MODULATION_USER_FX);
    return true;
}
