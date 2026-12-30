#include "vendor_sysex_og_edit.h"

#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/cab/cabinet.h"
#include "audio/effects/dynamics/output_limiter.h"
#include "audio/effects/effect_catalog.h"
#include "audio/effects/nam/nam.h"
#include "storage/capture_store.h"
#include "storage/fx_slot_store.h"
#include "storage/patch_chain.h"
#include "storage/preset_normalize.h"
#include "gp100_version.h"

#include <math.h>
#include <string.h>

#define RAW_MAX (3u + GP100_OG_EDIT_CAPTURE_PIECE)
#define REPLY_MAX (2u * (GP100_OG_EDIT_FXSLOT_USAGE_MAX + 2u))   /* the longest: a full FXSLOT_USAGE */

/* The address travels as four raw SysEx bytes, so none of them may be 0x80 or more: the USB MIDI stack would take it for a status byte and cut
 * the message (found on a real pedal: 0x4f470080 got no reply, the sim does not go through that stack). */
#define OG_ADDRESS_IS_7BIT(a) ((((a) >> 24) & 0x80u) == 0u && (((a) >> 16) & 0x80u) == 0u && (((a) >> 8) & 0x80u) == 0u && ((a) & 0x80u) == 0u)
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_HELLO), "HELLO: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_LIST), "FXSLOT_LIST: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_READ), "FXSLOT_READ: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_BEGIN), "FXSLOT_BEGIN: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_DATA), "FXSLOT_DATA: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_COMMIT), "FXSLOT_COMMIT: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_DELETE), "FXSLOT_DELETE: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_FXSLOT_USAGE), "FXSLOT_USAGE: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_CAPTURE_LIST), "CAPTURE_LIST: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_READ_PEDAL), "READ_PEDAL: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_SET_CALIBRATION), "SET_CALIBRATION: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_READ_LOOPER), "READ_LOOPER: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_LOOPER_BUTTON), "LOOPER_BUTTON: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_MOVE_PRESET), "MOVE_PRESET: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_CABINET_DELETE), "CABINET_DELETE: an address byte must be below 0x80");
_Static_assert(OG_ADDRESS_IS_7BIT(GP100_OG_EDIT_CAPTURE_DELETE), "CAPTURE_DELETE: an address byte must be below 0x80");

bool gp100_og_edit_is_address(uint32_t address)
{
    return (address & UINT32_C(0xffff0000)) == GP100_OG_EDIT_BASE;
}

static bool reply(uint32_t address, const uint8_t *raw, size_t raw_length,
                  uint8_t *response, size_t capacity, size_t *length)
{
    uint8_t encoded[REPLY_MAX];
    size_t encoded_length;

    return gp100_sysex_nibble_encode(raw, raw_length, encoded, sizeof(encoded),
                                     &encoded_length) &&
           gp100_sysex_build_response(address, encoded, encoded_length,
                                      response, capacity, length);
}

bool gp100_og_edit_build_status(uint32_t address, gp100_og_edit_status_t status,
                                uint8_t *response, size_t capacity, size_t *length)
{
    const uint8_t raw[1] = {(uint8_t)status};
    return reply(address, raw, 1u, response, capacity, length);
}

static gp100_og_edit_result_t done(uint32_t address, gp100_og_edit_status_t status,
                                   uint8_t *response, size_t capacity, size_t *length)
{
    return gp100_og_edit_build_status(address, status, response, capacity, length)
        ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
}

static gp100_og_edit_diagnostics_reader_t s_diagnostics_reader;
static gp100_og_edit_usb_audio_handler_t s_usb_audio_handler;
static gp100_og_edit_usb_audio_handler_t s_input_handler;
static gp100_og_edit_capture_reader_t s_capture_reader;

void gp100_og_edit_set_capture_reader(gp100_og_edit_capture_reader_t reader)
{
    s_capture_reader = reader;
}

/* Transfers take their time anyway: these buffers are in SDRAM and leave the DTCM to what every audio block reads. */
#define TRANSFER_MEMORY __attribute__((section(".sdram_bss"), aligned(4)))

/* The capture being sent. s_stage_slot 0xff = no transfer; s_job_pending: a store/erase waits for the main loop. */
static uint8_t s_stage[GP100_CAPTURE_SLOT_BYTES] TRANSFER_MEMORY;
static uint8_t s_stage_slot = 0xffu;
static size_t s_stage_length;
static size_t s_stage_received;
static bool s_job_pending;
static bool s_job_erase;
static uint8_t s_job_slot;

bool gp100_og_edit_take_capture_job(gp100_og_edit_capture_job_t *job)
{
    if (!s_job_pending) {
        return false;
    }
    job->slot = s_job_slot;
    job->erase = s_job_erase;
    job->data = s_stage;
    job->size = sizeof(s_stage);   /* always the whole slot: the unused part is 0xff */
    s_job_pending = false;
    return true;
}

static uint8_t s_cabinet_delete_slot;
static bool s_cabinet_delete_pending;

bool gp100_og_edit_take_cabinet_delete(uint8_t *slot)
{
    if (!s_cabinet_delete_pending) {
        return false;
    }
    *slot = s_cabinet_delete_slot;
    s_cabinet_delete_pending = false;
    return true;
}

/* What SET_CALIBRATION and MOVE_PRESET left for the main loop. */
static gp100_expression_calibration_values_t s_calibration;
static bool s_calibration_pending;
static uint8_t s_move[2];
static bool s_move_pending;
static gp100_og_edit_pedal_reader_t s_pedal_reader;

bool gp100_og_edit_take_calibration(gp100_expression_calibration_values_t *values)
{
    if (!s_calibration_pending) {
        return false;
    }
    *values = s_calibration;
    s_calibration_pending = false;
    return true;
}

bool gp100_og_edit_take_preset_move(uint8_t *from, uint8_t *to)
{
    if (!s_move_pending) {
        return false;
    }
    *from = s_move[0];
    *to = s_move[1];
    s_move_pending = false;
    return true;
}

void gp100_og_edit_set_pedal_reader(gp100_og_edit_pedal_reader_t reader)
{
    s_pedal_reader = reader;
}

gp100_og_edit_result_t gp100_og_edit_read_looper(
    const gp100_sysex_view_t *request, const gp100_looper_engine_t *looper, bool available, bool drums_play,
    uint8_t *response, size_t capacity, size_t *length)
{
    uint8_t out[17];
    const size_t samples = looper->position == GP100_LOOPER_POST_EFFECTS ? 2u : 1u;   /* of a frame: stereo or mono */
    const uint32_t frames[3] = {
        (uint32_t)(looper->recorded_samples / samples),
        (uint32_t)(looper->playback_position / samples),
        (uint32_t)(looper->storage_capacity_samples / samples),
    };

    if (request->payload_length != 0u) {
        return done(request->address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
    }
    out[0] = GP100_OG_EDIT_OK;
    out[1] = (uint8_t)looper->state;
    out[2] = (uint8_t)((looper->count_in_wait ? 1u : 0u) | (drums_play ? 2u : 0u) | (gp100_looper_can_undo(looper) ? 4u : 0u) |
                       (looper->undo_done != looper->undo_requested ? 8u : 0u) | (available ? 0u : 16u));
    out[3] = looper->count_in_beat;
    out[4] = looper->count_in_beats;
    memcpy(out + 5, frames, sizeof(frames));
    return reply(request->address, out, sizeof(out), response, capacity, length)
        ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
}

static gp100_og_edit_result_t handle_capture(
    uint32_t address, bool is_read, const uint8_t *raw, size_t raw_length,
    uint8_t *response, size_t capacity, size_t *length)
{
    uint8_t out[40];

    if (is_read) {
        if (address != GP100_OG_EDIT_CAPTURE_LIST || raw_length != 1u ||
            raw[0] >= GP100_CAPTURE_SLOT_COUNT) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        size_t size = 0u;
        const uint8_t *file = s_capture_reader != NULL ? s_capture_reader(raw[0], &size) : NULL;
        memset(out, 0, sizeof(out));
        out[0] = GP100_OG_EDIT_OK;
        out[1] = raw[0];
        if (file != NULL && size >= 68u && gp100_nam_capture_crc_field(file) != 0u) {
            uint32_t file_length;
            uint32_t crc;
            memcpy(&file_length, file + 4, 4);
            memcpy(&crc, file + 8, 4);
            out[2] = 1u;
            out[3] = (uint8_t)file_length;
            out[4] = (uint8_t)(file_length >> 8);
            for (size_t i = 0u; i < 4u; ++i) out[5u + i] = (uint8_t)(crc >> (8u * i));
            memcpy(&out[9], file + 44, 24);
        }
        return reply(address, out, 33u, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (address == GP100_OG_EDIT_CAPTURE_BEGIN) {
        const size_t file_length = raw_length == 3u ? (size_t)raw[1] | (size_t)raw[2] << 8 : 0u;
        if (raw_length != 3u || raw[0] >= GP100_CAPTURE_SLOT_COUNT || file_length < 68u ||
            file_length > GP100_CAPTURE_SLOT_BYTES) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (s_job_pending) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        s_stage_slot = raw[0];
        s_stage_length = file_length;
        s_stage_received = 0u;
        memset(s_stage, 0xff, sizeof(s_stage));
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_CAPTURE_DATA) {
        const size_t offset = raw_length >= 3u ? (size_t)raw[0] | (size_t)raw[1] << 8 : 0u;
        const size_t n = raw_length >= 3u ? raw_length - 2u : 0u;
        if (s_stage_slot == 0xffu || raw_length < 3u || offset > s_stage_received ||
            offset + n > s_stage_length) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        memcpy(&s_stage[offset], &raw[2], n);
        if (offset + n > s_stage_received) {
            s_stage_received = offset + n;
        }
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_CAPTURE_COMMIT) {
        if (raw_length != 1u || raw[0] >= GP100_CAPTURE_SLOT_COUNT || raw[0] != s_stage_slot ||
            s_stage_received != s_stage_length) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (s_job_pending) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        uint32_t declared;
        memcpy(&declared, s_stage + 4, 4);
        if (declared != s_stage_length ||
            !gp100_nam_capture_valid(s_stage, s_stage_length)) {
            return done(address, GP100_OG_EDIT_BAD_PARAMETER, response, capacity, length);
        }
        s_job_slot = raw[0];
        s_job_erase = false;
        s_job_pending = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_CAPTURE_DELETE) {
        if (raw_length != 1u || raw[0] >= GP100_CAPTURE_SLOT_COUNT) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (s_job_pending) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        s_job_slot = raw[0];
        s_job_erase = true;
        s_stage_slot = 0xffu;
        memset(s_stage, 0xff, sizeof(s_stage));
        s_job_pending = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    return GP100_OG_EDIT_UNHANDLED;
}

void gp100_og_edit_set_input_handler(gp100_og_edit_usb_audio_handler_t handler)
{
    s_input_handler = handler;
}

/* User effect slots: the same staging as the captures, with its own buffer. */
static uint8_t s_fx_stage[GP100_FX_SLOT_BYTES] TRANSFER_MEMORY;
static uint8_t s_fx_stage_slot = 0xffu;
static size_t s_fx_stage_length;
static size_t s_fx_stage_received;
static bool s_fx_job_pending;
static uint8_t s_fx_job_slot;
static gp100_og_edit_fx_usage_reader_t s_fx_usage_reader;

void gp100_og_edit_set_fx_usage_reader(gp100_og_edit_fx_usage_reader_t reader)
{
    s_fx_usage_reader = reader;
}

bool gp100_og_edit_take_fx_slot_job(gp100_og_edit_capture_job_t *job)
{
    if (!s_fx_job_pending) {
        return false;
    }
    job->slot = s_fx_job_slot;
    job->erase = false;
    job->data = s_fx_stage;
    job->size = sizeof(s_fx_stage);
    s_fx_job_pending = false;
    return true;
}

static gp100_og_edit_result_t handle_fx_slot(
    uint32_t address, bool is_read, const uint8_t *raw, size_t raw_length,
    uint8_t *response, size_t capacity, size_t *length)
{
    uint8_t out[16u + GP100_OG_EDIT_FXSLOT_PIECE];

    if (is_read && address == GP100_OG_EDIT_FXSLOT_USAGE) {
        uint16_t positions[GP100_OG_EDIT_FXSLOT_USAGE_MAX];
        uint8_t list[2u + GP100_OG_EDIT_FXSLOT_USAGE_MAX];
        if (raw_length != 1u || raw[0] >= GP100_FX_SLOT_COUNT || s_fx_usage_reader == NULL) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        size_t count = s_fx_usage_reader(raw[0], positions, GP100_OG_EDIT_FXSLOT_USAGE_MAX);
        if (count > GP100_OG_EDIT_FXSLOT_USAGE_MAX) count = GP100_OG_EDIT_FXSLOT_USAGE_MAX;
        list[0] = GP100_OG_EDIT_OK;
        list[1] = (uint8_t)count;
        for (size_t i = 0u; i < count; ++i) list[2u + i] = (uint8_t)positions[i];   /* below 198: a byte holds it */
        return reply(address, list, 2u + count, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (is_read) {
        const bool list = address == GP100_OG_EDIT_FXSLOT_LIST;
        if ((!list && address != GP100_OG_EDIT_FXSLOT_READ) || raw_length != (list ? 1u : 3u) ||
            raw[0] >= GP100_FX_SLOT_COUNT) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        const gp100_fx_slot_info_t *info = gp100_fx_slot_info(raw[0]);
        size_t used = 6u;
        memset(out, 0, sizeof(out));
        out[0] = GP100_OG_EDIT_OK;
        out[1] = raw[0];
        out[2] = info->state;
        out[3] = (uint8_t)info->length;
        out[4] = (uint8_t)(info->length >> 8);
        out[5] = info->cost;
        if (list) {
            out[6] = info->control_count;
            memcpy(&out[7], info->name, GP100_FXB_NAME_MAX + 1u);
            out[7u + GP100_FXB_NAME_MAX + 1u] = (uint8_t)GP100_FXB_ENGINE_VERSION;
            used = 8u + GP100_FXB_NAME_MAX + 1u;
        } else {
            size_t blob_length = 0u;
            const uint8_t *blob = gp100_fx_slot_blob(raw[0], &blob_length);
            const size_t offset = (size_t)raw[1] | (size_t)raw[2] << 8;
            if (blob != NULL && offset < blob_length) {
                size_t n = blob_length - offset;
                if (n > GP100_OG_EDIT_FXSLOT_PIECE) n = GP100_OG_EDIT_FXSLOT_PIECE;
                memcpy(&out[6], blob + offset, n);
                used += n;
            }
        }
        return reply(address, out, used, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (address == GP100_OG_EDIT_FXSLOT_BEGIN) {
        const size_t blob_length = raw_length == 3u ? (size_t)raw[1] | (size_t)raw[2] << 8 : 0u;
        if (raw_length != 3u || raw[0] >= GP100_FX_SLOT_COUNT || blob_length < 16u || blob_length > GP100_FXB_MAX_BLOB) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (s_fx_job_pending) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        s_fx_stage_slot = raw[0];
        s_fx_stage_length = blob_length;
        s_fx_stage_received = 0u;
        memset(s_fx_stage, 0xff, sizeof(s_fx_stage));
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_FXSLOT_DATA) {
        const size_t offset = raw_length >= 3u ? (size_t)raw[0] | (size_t)raw[1] << 8 : 0u;
        const size_t n = raw_length >= 3u ? raw_length - 2u : 0u;
        if (s_fx_stage_slot == 0xffu || raw_length < 3u || offset > s_fx_stage_received ||
            offset + n > s_fx_stage_length) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        memcpy(&s_fx_stage[offset], &raw[2], n);
        if (offset + n > s_fx_stage_received) {
            s_fx_stage_received = offset + n;
        }
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_FXSLOT_COMMIT) {
        gp100_fxb_recipe_t *recipe;
        if (raw_length != 1u || raw[0] >= GP100_FX_SLOT_COUNT || raw[0] != s_fx_stage_slot ||
            s_fx_stage_received != s_fx_stage_length) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (s_fx_job_pending) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        {
            static gp100_fxb_recipe_t scratch TRANSFER_MEMORY;
            recipe = &scratch;
        }
        if (gp100_fxb_parse(s_fx_stage, s_fx_stage_length, recipe) != GP100_FXB_OK) {
            return done(address, GP100_OG_EDIT_BAD_PARAMETER, response, capacity, length);
        }
        s_fx_job_slot = raw[0];
        s_fx_job_pending = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_FXSLOT_DELETE) {
        if (raw_length != 1u || raw[0] >= GP100_FX_SLOT_COUNT) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (s_fx_job_pending) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        s_fx_job_slot = raw[0];
        s_fx_stage_slot = 0xffu;
        memset(s_fx_stage, 0xff, sizeof(s_fx_stage));
        s_fx_job_pending = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    return GP100_OG_EDIT_UNHANDLED;
}

void gp100_og_edit_set_usb_audio_handler(gp100_og_edit_usb_audio_handler_t handler)
{
    s_usb_audio_handler = handler;
}

void gp100_og_edit_set_diagnostics_reader(gp100_og_edit_diagnostics_reader_t reader)
{
    s_diagnostics_reader = reader;
}

static bool find_block(const gp100_preset_record_t *preset, uint8_t id,
                       gp100_patch_block_t *block)
{
    for (size_t i = 0u; i < gp100_patch_count(preset); ++i) {
        if (gp100_patch_block_at(preset, i, block) && block->id == id) {
            return true;
        }
    }
    return false;
}

static gp100_og_edit_status_t from_patch_result(gp100_patch_result_t result)
{
    switch (result) {
    case GP100_PATCH_OK: return GP100_OG_EDIT_OK;
    case GP100_PATCH_FULL: return GP100_OG_EDIT_FULL;
    case GP100_PATCH_CPU_LIMIT: return GP100_OG_EDIT_CPU_LIMIT;
    case GP100_PATCH_MEMORY_LIMIT: return GP100_OG_EDIT_MEMORY_LIMIT;
    default: return GP100_OG_EDIT_REJECTED;
    }
}

static gp100_og_edit_status_t set_parameter(
    gp100_preset_record_t *preset, const uint8_t *raw, float *applied)
{
    gp100_patch_block_t block;
    gp100_parameter_rule_t rule;
    uint32_t bits = (uint32_t)raw[2] | (uint32_t)raw[3] << 8 |
                    (uint32_t)raw[4] << 16 | (uint32_t)raw[5] << 24;
    uint16_t changed;
    float value;

    memcpy(&value, &bits, sizeof(value));
    if (!find_block(preset, raw[0], &block) ||
        block.algorithm == GP100_PATCH_UNKNOWN_ALGORITHM) {
        return GP100_OG_EDIT_BAD_BLOCK;
    }
    if (!isfinite(value) ||
        !gp100_effect_parameter_rule(block.family, block.algorithm, raw[1],
                                     block.parameters, &rule)) {
        return GP100_OG_EDIT_BAD_PARAMETER;
    }
    if (value < rule.minimum) value = rule.minimum;
    if (value > rule.maximum) value = rule.maximum;
    if (!gp100_effect_apply_parameter_change(
            block.family, block.algorithm, raw[1], value, block.parameters,
            &changed)) {
        return GP100_OG_EDIT_REJECTED;
    }
    const gp100_patch_result_t result = gp100_patch_turn(preset, &block);
    if (result != GP100_PATCH_OK) {
        return from_patch_result(result);
    }
    *applied = value;
    return GP100_OG_EDIT_OK;
}

/* The bytes of an address go over MIDI as they are: every one below 0x80. */
_Static_assert(((GP100_OG_EDIT_READ_TUNER | GP100_OG_EDIT_SET_TUNER | GP100_OG_EDIT_READ_TUNING) & UINT32_C(0x80808080)) == 0u,
               "A SysEx data byte has 7 bits");

gp100_og_edit_result_t gp100_og_edit_read_tuner(
    const gp100_sysex_view_t *request,
    const gp100_tuner_model_t *tuner,
    bool open,
    uint8_t *response,
    size_t capacity,
    size_t *length)
{
    const uint32_t address = request->address;
    uint8_t raw[1];
    uint8_t out[38];
    size_t raw_length = 0u;

    if (request->payload_length > 2u * sizeof(raw) ||
        !gp100_sysex_nibble_decode(request->payload, request->payload_length, raw, sizeof(raw), &raw_length)) {
        return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
    }
    memset(out, 0, sizeof(out));
    out[0] = GP100_OG_EDIT_OK;
    if (address == GP100_OG_EDIT_READ_TUNING) {
        const gp100_tuner_tuning_t *tuning = raw_length == 1u ? gp100_tuner_tuning(raw[0]) : NULL;
        if (tuning == NULL) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        out[1] = raw[0];
        out[2] = GP100_TUNER_TUNING_COUNT;
        out[3] = tuning->string_count;
        memcpy(out + 4, tuning->notes, GP100_TUNER_MAX_STRINGS);
        strncpy((char *)out + 11, tuning->name, 11u);
        return reply(address, out, 23u, response, capacity, length) ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (raw_length != 0u && raw[0] != 1u && raw[0] != 2u) {
        return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
    }
    out[1] = open ? 1u : 0u;
    out[2] = open && tuner->reading.valid ? 1u : 0u;
    out[3] = tuner->reading.stable_note_index;
    out[4] = tuner->reading.target_note_index;
    out[5] = tuner->reading.target_string;
    out[6] = tuner->string_manual ? tuner->manual_string : GP100_OG_EDIT_TUNER_NEAREST;
    out[7] = tuner->tuning;
    out[8] = (uint8_t)tuner->output_mode;
    out[9] = tuner->tuned_mask;
    out[10] = (uint8_t)(tuner->reference_hz & 0xffu);
    out[11] = (uint8_t)(tuner->reference_hz >> 8);
    memcpy(out + 12, &tuner->reading.cents, 4u);
    memcpy(out + 16, &tuner->reading.target_cents, 4u);
    out[20] = tuner->capo;
    out[21] = tuner->view;
    if (open && gp100_tuner_wants_strum(tuner) && tuner->strum_shown) {
        out[22] = tuner->strum.string_count;
        out[23] = tuner->strum.sounding;
        for (uint8_t string = 0u; string < tuner->strum.string_count && string < GP100_STRUM_STRINGS; ++string) {
            const int16_t tenths = (int16_t)(tuner->strum.cents[string] * 10.0f);
            memcpy(out + 24u + 2u * string, &tenths, 2u);
        }
    }
    return reply(address, out, raw_length == 0u ? 20u : raw[0] == 1u ? 22u : sizeof(out), response, capacity, length) ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
}

bool gp100_og_edit_decode_tuner(const gp100_sysex_view_t *request, gp100_og_edit_tuner_value_t *what, uint16_t *value)
{
    uint8_t raw[3];
    size_t raw_length = 0u;

    if (request->payload_length != 2u * sizeof(raw) ||
        !gp100_sysex_nibble_decode(request->payload, request->payload_length, raw, sizeof(raw), &raw_length) ||
        raw_length != sizeof(raw) || raw[0] > GP100_OG_EDIT_TUNER_OWN_STRINGS) {
        return false;
    }
    *what = (gp100_og_edit_tuner_value_t)raw[0];
    *value = (uint16_t)(raw[1] | ((uint16_t)raw[2] << 8));
    return true;
}

/* The ranges are those of the Global menu (ui/screens/global_screen.c). */
static const struct {
    uint8_t field;
    int16_t minimum;
    int16_t maximum;
} s_settings[GP100_OG_EDIT_SETTING_COUNT] = {
    [GP100_OG_EDIT_SETTING_USB_RECORD_LEFT] = {GP100_SETTINGS_USB_RECORD_SOURCE_LEFT, 0, 1},
    [GP100_OG_EDIT_SETTING_USB_RECORD_RIGHT] = {GP100_SETTINGS_USB_RECORD_SOURCE_RIGHT, 0, 1},
    [GP100_OG_EDIT_SETTING_USB_RECORD_LEVEL] = {GP100_SETTINGS_USB_RECORD_LEVEL_DB, -20, 20},
    [GP100_OG_EDIT_SETTING_USB_MONITOR_LEVEL] = {GP100_SETTINGS_USB_MONITOR_LEVEL_DB, -20, 6},
    [GP100_OG_EDIT_SETTING_INPUT_LEVEL] = {GP100_SETTINGS_INPUT_LEVEL_DB, -20, 20},
    [GP100_OG_EDIT_SETTING_FOOTSWITCH_MODE] = {GP100_SETTINGS_FOOTSWITCH_MODE, 0, 2},
    [GP100_OG_EDIT_SETTING_TAP_PRE] = {GP100_SETTINGS_TAP_SYNC_PRE, 0, 1},
    [GP100_OG_EDIT_SETTING_TAP_MODULATION] = {GP100_SETTINGS_TAP_SYNC_MODULATION, 0, 1},
    [GP100_OG_EDIT_SETTING_TAP_DELAY] = {GP100_SETTINGS_TAP_SYNC_DELAY, 0, 1},
    [GP100_OG_EDIT_SETTING_TEMPO_SOURCE] = {GP100_SETTINGS_TEMPO_SOURCE, 0, 1},
    [GP100_OG_EDIT_SETTING_GLOBAL_BPM] = {GP100_SETTINGS_GLOBAL_BPM, 40, 250},
    [GP100_OG_EDIT_SETTING_LIMITER] = {GP100_SETTINGS_LIMITER_ENABLED, 0, 1},
    [GP100_OG_EDIT_SETTING_LIMITER_THRESHOLD] = {GP100_SETTINGS_LIMITER_THRESHOLD_DB,
        GP100_LIMITER_MIN_THRESHOLD_DB, GP100_LIMITER_MAX_THRESHOLD_DB},
    [GP100_OG_EDIT_SETTING_LIMITER_CEILING] = {GP100_SETTINGS_LIMITER_CEILING_DB,
        GP100_LIMITER_MIN_CEILING_DB, GP100_LIMITER_MAX_CEILING_DB},
    [GP100_OG_EDIT_SETTING_LIMITER_RELEASE] = {GP100_SETTINGS_LIMITER_RELEASE_DB_PER_SEC,
        GP100_LIMITER_MIN_RELEASE_DB_PER_SEC, GP100_LIMITER_MAX_RELEASE_DB_PER_SEC},
    [GP100_OG_EDIT_SETTING_QUICK_REMOVE] = {GP100_SETTINGS_QUICK_REMOVE, 0, 1},
    [GP100_OG_EDIT_SETTING_NO_UNSAVED_WARNING] = {GP100_SETTINGS_UNSAVED_WARNING_OFF, 0, 1},
    [GP100_OG_EDIT_SETTING_COUNT_IN] = {GP100_SETTINGS_DRUM_COUNT_IN, 0, 1},
    [GP100_OG_EDIT_SETTING_AFTER_REC] = {GP100_SETTINGS_LOOPER_DUB_AFTER_REC, 0, 1},
    [GP100_OG_EDIT_SETTING_LOOP_SYNC] = {GP100_SETTINGS_LOOPER_SYNC, 0, 3},
    [GP100_OG_EDIT_SETTING_CLICK_FIRST] = {GP100_SETTINGS_CLICK_FIRST, 1, GP100_SETTINGS_CLICK_SOUNDS},
    [GP100_OG_EDIT_SETTING_CLICK_OTHER] = {GP100_SETTINGS_CLICK_OTHER, 1, GP100_SETTINGS_CLICK_SOUNDS},
    [GP100_OG_EDIT_SETTING_CLICK_VOLUME] = {GP100_SETTINGS_CLICK_VOLUME, GP100_SETTINGS_CLICK_VOLUME_MIN,
        GP100_SETTINGS_CLICK_VOLUME_MAX},
    [GP100_OG_EDIT_SETTING_LOOPER_RECORD_LEVEL] = {GP100_SETTINGS_LOOP_RECORD_VOLUME, 0, 99},
    [GP100_OG_EDIT_SETTING_LOOPER_PLAY_LEVEL] = {GP100_SETTINGS_LOOP_PLAYBACK_VOLUME, 0, 99},
    [GP100_OG_EDIT_SETTING_LOOPER_POSITION] = {GP100_SETTINGS_LOOPER_POSITION, 0, 1},
    [GP100_OG_EDIT_SETTING_LOOPER_DRUMS_OUT] = {GP100_SETTINGS_LOOPER_DRUMS_OUT, 0, 1},
    [GP100_OG_EDIT_SETTING_LOOPER_DRUM_BAR] = {GP100_SETTINGS_LOOPER_DRUM_BAR, 0, 2},
    [GP100_OG_EDIT_SETTING_DRUM_FROM_PRESET] = {GP100_SETTINGS_DRUM_BPM_FROM_PATCH, 0, 1},
};

gp100_og_edit_result_t gp100_og_edit_handle(
    const gp100_sysex_view_t *request,
    gp100_preset_record_t *preset,
    const gp100_settings_record_t *settings,
    uint16_t current_position,
    bool preset_modified,
    gp100_og_edit_effect_t *effect,
    uint8_t *response,
    size_t capacity,
    size_t *length)
{
    uint8_t raw[RAW_MAX];
    uint8_t out[GP100_OG_EDIT_CHUNK_BYTES + 4u];
    size_t raw_length = 0u;
    const uint32_t address = request->address;
    const bool is_read = request->message_class == GP100_SYSEX_REQUEST_CLASS;
    const bool native = gp100_patch_is_native(preset);

    memset(effect, 0, sizeof(*effect));
    if (request->payload_length > 2u * RAW_MAX ||
        !gp100_sysex_nibble_decode(request->payload, request->payload_length,
                                   raw, sizeof(raw), &raw_length)) {
        return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_CABINET_DELETE && !is_read) {
        const bool good = raw_length == 1u && raw[0] < GP100_CABINET_USER_COUNT;
        if (good) {
            s_cabinet_delete_slot = raw[0];
            s_cabinet_delete_pending = true;
        }
        return done(address, good ? GP100_OG_EDIT_OK : GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
    }
    if (address >= GP100_OG_EDIT_CAPTURE_LIST && address <= GP100_OG_EDIT_CAPTURE_DELETE) {
        return handle_capture(address, is_read, raw, raw_length, response, capacity, length);
    }
    if (address >= GP100_OG_EDIT_FXSLOT_LIST && address <= GP100_OG_EDIT_FXSLOT_USAGE) {
        return handle_fx_slot(address, is_read, raw, raw_length, response, capacity, length);
    }
    if (is_read) {
        if (address == GP100_OG_EDIT_HELLO && raw_length == 0u) {
            out[0] = GP100_OG_EDIT_OK;
            out[1] = GP100_OG_EDIT_PROTOCOL_VERSION;
            out[2] = GP100_PATCH_MAX_BLOCKS;
            out[3] = GP100_OG_EDIT_CHUNK_BYTES;
            out[4] = GP100_OG_EDIT_CHUNK_COUNT;
            out[5] = (uint8_t)(GP100_PRESET_RECORD_SIZE & 0xffu);
            out[6] = (uint8_t)(GP100_PRESET_RECORD_SIZE >> 8);
            const uint8_t *limits = &settings->bytes[GP100_SETTINGS_DSP_OFFSET];
            memset(out + 7, 0, GP100_SETTINGS_DSP_BYTES);
            if (gp100_patch_limits_valid(limits)) {
                memcpy(out + 7, limits, GP100_SETTINGS_DSP_BYTES);
            }
            out[7u + GP100_SETTINGS_DSP_BYTES] = gp100_effect_names_classic() ? 1u : 0u;   /* the app shows the same names */
            /* From protocol 15: the version of the firmware, e.g. "0.6.0", up to the end of the answer. */
            memcpy(&out[8u + GP100_SETTINGS_DSP_BYTES], GP100_FIRMWARE_VERSION, sizeof(GP100_FIRMWARE_VERSION) - 1u);
            return reply(address, out, 8u + GP100_SETTINGS_DSP_BYTES + sizeof(GP100_FIRMWARE_VERSION) - 1u, response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_STATUS && raw_length == 0u) {
            out[0] = GP100_OG_EDIT_OK;
            out[1] = (uint8_t)(current_position & 0xffu);
            out[2] = (uint8_t)(current_position >> 8);
            out[3] = preset_modified ? 1u : 0u;
            out[4] = native ? (uint8_t)gp100_patch_count(preset) : 0xffu;
            out[5] = gp100_settings_phones_active(settings) ? 1u : 0u;
            return reply(address, out, 6u, response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_READ_OUTPUT) {
            float values[GP100_SETTINGS_OUTPUT_VALUES];
            if (raw_length > 1u || (raw_length == 1u && raw[0] > 1u)) {
                return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
            }
            out[0] = GP100_OG_EDIT_OK;
            out[1] = gp100_settings_phones_active(settings) ? 1u : 0u;
            out[2] = gp100_settings_has_two_outputs(settings) ? 1u : 0u;
            out[3] = raw_length == 1u ? raw[0] : out[1];
            gp100_settings_get_output_values(settings, out[3] == 1u, values);
            _Static_assert(4u + sizeof(values) <= sizeof(out), "One output set fits a reply");
            memcpy(out + 4, values, sizeof(values));
            return reply(address, out, 4u + sizeof(values), response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_READ_SETTINGS && raw_length == 0u) {
            _Static_assert(2u + 2u * GP100_OG_EDIT_SETTING_COUNT <= sizeof(out), "The settings fit a reply");
            out[0] = GP100_OG_EDIT_OK;
            out[1] = GP100_OG_EDIT_SETTING_COUNT;
            for (size_t i = 0u; i < GP100_OG_EDIT_SETTING_COUNT; ++i) {
                int16_t value = 0;
                (void)gp100_settings_get_i16(settings, (gp100_settings_field_t)s_settings[i].field, &value);
                memcpy(out + 2u + 2u * i, &value, sizeof(value));
            }
            return reply(address, out, 2u + 2u * GP100_OG_EDIT_SETTING_COUNT, response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_READ_EFFECTS && raw_length == 0u) {
            _Static_assert(2u + 8u * GP100_EFFECT_FAMILY_COUNT <= sizeof(out), "The effects fit a reply");
            out[0] = GP100_OG_EDIT_OK;
            out[1] = GP100_EFFECT_FAMILY_COUNT;
            for (size_t family = 0u; family < GP100_EFFECT_FAMILY_COUNT; ++family) {
                uint64_t present = 0u;
                for (size_t index = 0u; index < gp100_effect_algorithm_count((gp100_effect_family_t)family); ++index) {
                    if (gp100_effect_available((gp100_effect_family_t)family, index)) {
                        present |= UINT64_C(1) << index;
                    }
                }
                memcpy(out + 2u + 8u * family, &present, sizeof(present));
            }
            return reply(address, out, 2u + 8u * GP100_EFFECT_FAMILY_COUNT, response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_READ_PEDAL) {
            uint16_t values[5];
            if (s_pedal_reader == NULL || raw_length != 0u) {
                return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
            }
            s_pedal_reader(values);
            out[0] = GP100_OG_EDIT_OK;
            memcpy(out + 1, values, sizeof(values));
            return reply(address, out, 1u + sizeof(values), response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_DIAGNOSTICS) {
            if (s_diagnostics_reader == NULL || raw_length > 1u || (raw_length == 1u && raw[0] > 1u)) {
                return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
            }
            out[0] = GP100_OG_EDIT_OK;
            const size_t n = s_diagnostics_reader(&out[1], sizeof(out) - 1u, raw_length == 1u && raw[0] == 1u);
            return reply(address, out, 1u + (n < sizeof(out) - 1u ? n : sizeof(out) - 1u), response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        if (address == GP100_OG_EDIT_READ_PATCH) {
            if (raw_length != 1u || raw[0] >= GP100_OG_EDIT_CHUNK_COUNT) {
                return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
            }
            const size_t offset = (size_t)raw[0] * GP100_OG_EDIT_CHUNK_BYTES;
            size_t n = GP100_PRESET_RECORD_SIZE - offset;
            if (n > GP100_OG_EDIT_CHUNK_BYTES) n = GP100_OG_EDIT_CHUNK_BYTES;
            out[0] = GP100_OG_EDIT_OK;
            out[1] = raw[0];
            memcpy(&out[2], &preset->bytes[offset], n);
            return reply(address, out, 2u + n, response, capacity, length)
                ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
        }
        return GP100_OG_EDIT_UNHANDLED;
    }

    if (address == GP100_OG_EDIT_RECALL) {
        if (raw_length != 1u || raw[0] >= GP100_USER_PRESETS) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        effect->recall_requested = true;
        effect->recall_position = raw[0];
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_CALIBRATION) {
        gp100_expression_calibration_values_t values;
        if (raw_length != 6u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        values.heel = (uint16_t)(raw[0] | (uint16_t)raw[1] << 8);
        values.toe = (uint16_t)(raw[2] | (uint16_t)raw[3] << 8);
        values.trigger = (uint16_t)(raw[4] | (uint16_t)raw[5] << 8);
        if (!gp100_expression_calibration_values_are_usable(&values)) {
            return done(address, GP100_OG_EDIT_BAD_PARAMETER, response, capacity, length);
        }
        s_calibration = values;
        s_calibration_pending = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_MOVE_PRESET) {
        if (raw_length != 2u || raw[0] >= GP100_USER_PRESETS || raw[1] >= GP100_USER_PRESETS || s_move_pending) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        s_move[0] = raw[0];
        s_move[1] = raw[1];
        s_move_pending = raw[0] != raw[1];
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_USB_AUDIO) {
        if (raw_length != 1u || raw[0] > 1u || s_usb_audio_handler == NULL) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        s_usb_audio_handler(raw[0] == 1u);
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_INPUT) {
        if (raw_length != 1u || raw[0] > 1u || s_input_handler == NULL) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        s_input_handler(raw[0] == 1u);
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_DSP_LIMIT) {
        if (raw_length == GP100_SETTINGS_DSP_BYTES) {
            if (!gp100_patch_limits_valid(raw)) {
                return done(address, GP100_OG_EDIT_BAD_PARAMETER, response, capacity, length);
            }
            memcpy(effect->saved_limits, raw, GP100_SETTINGS_DSP_BYTES);
            return done(address, GP100_OG_EDIT_OK, response, capacity, length);
        }
        if (raw_length != 2u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        return done(address, gp100_patch_set_budgets(raw[0], raw[1]) ? GP100_OG_EDIT_OK : GP100_OG_EDIT_BAD_PARAMETER,
                    response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_SETTING) {
        int16_t value;
        if (raw_length != 3u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (raw[0] >= GP100_OG_EDIT_SETTING_COUNT) {
            return done(address, GP100_OG_EDIT_BAD_PARAMETER, response, capacity, length);
        }
        memcpy(&value, raw + 1, sizeof(value));
        if (value < s_settings[raw[0]].minimum) value = s_settings[raw[0]].minimum;
        if (value > s_settings[raw[0]].maximum) value = s_settings[raw[0]].maximum;
        effect->settings = *settings;
        if (!gp100_settings_set_i16(&effect->settings, (gp100_settings_field_t)s_settings[raw[0]].field, value)) {
            return done(address, GP100_OG_EDIT_REJECTED, response, capacity, length);
        }
        gp100_settings_update_crc(&effect->settings);
        effect->outputs_changed = !gp100_settings_equal(&effect->settings, settings);
        out[0] = GP100_OG_EDIT_OK;
        memcpy(out + 1, &value, sizeof(value));
        return reply(address, out, 3u, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (address == GP100_OG_EDIT_SELECT_OUTPUT) {
        if (raw_length != 1u || raw[0] > 1u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        if (gp100_settings_phones_active(settings) != (raw[0] == 1u)) {
            effect->settings = *settings;
            gp100_settings_switch_output(&effect->settings);
            effect->outputs_changed = true;
        }
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_OUTPUT) {
        float value;
        if (raw_length != 6u || raw[0] > 1u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        memcpy(&value, raw + 2, sizeof(value));
        effect->settings = *settings;
        if (!gp100_settings_set_output_value(&effect->settings, raw[0] == 1u, raw[1], &value)) {
            return done(address, GP100_OG_EDIT_BAD_PARAMETER, response, capacity, length);
        }
        effect->outputs_changed = !gp100_settings_equal(&effect->settings, settings);
        out[0] = GP100_OG_EDIT_OK;
        memcpy(out + 1, &value, sizeof(value));
        return reply(address, out, 5u, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (address == GP100_OG_EDIT_NEW_PATCH) {
        if (raw_length != 0u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        gp100_patch_init(preset);
        effect->preset_changed = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (!native) {
        return done(address, GP100_OG_EDIT_NOT_NATIVE, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SAVE) {
        if (raw_length != 0u) {
            return done(address, GP100_OG_EDIT_BAD_REQUEST, response, capacity, length);
        }
        effect->save_requested = true;
        return done(address, GP100_OG_EDIT_OK, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SAVE_AS) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 1u + GP100_PRESET_NAME_SIZE && raw[0] < GP100_USER_PRESETS &&
            raw[0] != current_position && raw[GP100_PRESET_NAME_SIZE] == 0u && raw[1] != 0u) {
            bool text_ok = true;
            bool ended = false;
            for (size_t i = 0u; i < GP100_PRESET_NAME_SIZE; ++i) {
                const uint8_t c = raw[1u + i];
                if (c == 0u) ended = true;
                else if (ended || c < 0x20u || c > 0x7eu) text_ok = false;
                effect->save_as_name[i] = (char)c;
            }
            effect->save_as_name[GP100_PRESET_NAME_SIZE] = '\0';
            if (text_ok) {
                effect->save_as_requested = true;
                effect->save_as_position = raw[0];
                status = GP100_OG_EDIT_OK;
            }
        }
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_PARAM) {
        float applied = 0.0f;
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 6u) {
            status = set_parameter(preset, raw, &applied);
        }
        if (status != GP100_OG_EDIT_OK) {
            return done(address, status, response, capacity, length);
        }
        uint32_t bits;
        memcpy(&bits, &applied, sizeof(bits));
        out[0] = GP100_OG_EDIT_OK;
        for (size_t i = 0u; i < 4u; ++i) out[1u + i] = (uint8_t)(bits >> (8u * i));
        effect->preset_changed = true;
        return reply(address, out, 5u, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }
    if (address == GP100_OG_EDIT_SET_ENABLED) {
        gp100_patch_block_t block;
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 2u && raw[1] <= 1u) {
            if (!find_block(preset, raw[0], &block)) {
                status = GP100_OG_EDIT_BAD_BLOCK;
            } else {
                block.enabled = raw[1] != 0u;
                status = gp100_patch_update(preset, &block)
                    ? GP100_OG_EDIT_OK : GP100_OG_EDIT_REJECTED;
            }
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_FOOTSWITCH) {
        gp100_patch_block_t block;
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 2u && raw[1] <= GP100_PATCH_FOOTSWITCH_EXP) {
            if (!find_block(preset, raw[0], &block)) {
                status = GP100_OG_EDIT_BAD_BLOCK;
            } else {
                block.footswitches = raw[1];
                /* refused: the toe switch for a block the expression pedal is not linked to */
                status = gp100_patch_update(preset, &block)
                    ? GP100_OG_EDIT_OK : GP100_OG_EDIT_BAD_PARAMETER;
            }
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_MIDI_SWITCH) {
        gp100_patch_block_t block;
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 2u && raw[1] <= GP100_PATCH_MIDI_SWITCHES) {
            status = !find_block(preset, raw[0], &block) ? GP100_OG_EDIT_BAD_BLOCK
                : gp100_patch_set_midi_switch(preset, raw[0], raw[1]) ? GP100_OG_EDIT_OK : GP100_OG_EDIT_REJECTED;
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_REPLACE_BLOCK) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 4u && raw[1] < GP100_EFFECT_FAMILY_COUNT) {
            status = from_patch_result(gp100_patch_replace(
                preset, raw[0], (gp100_effect_family_t)raw[1],
                (size_t)raw[2] | (size_t)raw[3] << 8));
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_INSERT_BLOCK) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 4u && raw[1] < GP100_EFFECT_FAMILY_COUNT &&
            raw[0] <= gp100_patch_count(preset)) {
            status = from_patch_result(gp100_patch_insert(
                preset, raw[0], (gp100_effect_family_t)raw[1],
                (size_t)raw[2] | (size_t)raw[3] << 8));
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_REMOVE_BLOCK) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 1u) {
            status = gp100_patch_remove(preset, raw[0])
                ? GP100_OG_EDIT_OK : GP100_OG_EDIT_BAD_BLOCK;
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_MOVE_BLOCK) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 2u) {
            status = gp100_patch_move(preset, raw[0], raw[1])
                ? GP100_OG_EDIT_OK : GP100_OG_EDIT_BAD_BLOCK;
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_FIELDS) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == GP100_PRESET_NAME_SIZE + 4u) {
            char name[GP100_PRESET_NAME_SIZE + 1u];
            const uint16_t level = (uint16_t)(raw[GP100_PRESET_NAME_SIZE] |
                                              raw[GP100_PRESET_NAME_SIZE + 1u] << 8);
            const uint16_t tempo = (uint16_t)(raw[GP100_PRESET_NAME_SIZE + 2u] |
                                              raw[GP100_PRESET_NAME_SIZE + 3u] << 8);
            bool text_ok = raw[GP100_PRESET_NAME_SIZE - 1u] == 0u;   /* at most 11 characters */
            bool ended = false;
            for (size_t i = 0u; i < GP100_PRESET_NAME_SIZE; ++i) {
                if (raw[i] == 0u) ended = true;
                else if (ended || raw[i] < 0x20u || raw[i] > 0x7eu) text_ok = false;
                name[i] = (char)raw[i];
            }
            name[GP100_PRESET_NAME_SIZE] = '\0';
            if (!text_ok) {
                status = GP100_OG_EDIT_BAD_REQUEST;
            } else if (level > 100u || tempo < 40u || tempo > 250u) {
                status = GP100_OG_EDIT_BAD_PARAMETER;
            } else {
                (void)gp100_preset_set_name(preset, name);
                (void)gp100_preset_set_level(preset, level);
                (void)gp100_preset_set_tempo_bpm(preset, tempo);
                gp100_preset_update_crc(preset);
                status = GP100_OG_EDIT_OK;
            }
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_PEDAL_VOLUME) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 8u) {
            float ends[2];
            for (size_t i = 0u; i < 2u; ++i) {
                const uint8_t *at = &raw[4u * i];
                const uint32_t bits = (uint32_t)at[0] | (uint32_t)at[1] << 8 |
                                      (uint32_t)at[2] << 16 | (uint32_t)at[3] << 24;
                memcpy(&ends[i], &bits, sizeof(bits));
            }
            status = GP100_OG_EDIT_BAD_PARAMETER;
            if (ends[0] >= 0.0f && ends[0] <= 99.0f && ends[1] >= 0.0f && ends[1] <= 99.0f &&       /* false for NaN too */
                gp100_preset_set_control_range(preset, GP100_CONTROL_RANGE_VOLUME, ends[0], ends[1])) {
                gp100_preset_update_crc(preset);
                status = GP100_OG_EDIT_OK;
            }
        }
        effect->preset_changed = effect->pedal_volume_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    if (address == GP100_OG_EDIT_SET_EXPRESSION) {
        gp100_og_edit_status_t status = GP100_OG_EDIT_BAD_REQUEST;
        if (raw_length == 1u && raw[0] == 0xffu) {
            status = gp100_patch_expression_set(preset, NULL)
                ? GP100_OG_EDIT_OK : GP100_OG_EDIT_REJECTED;
        } else if (raw_length == 2u && raw[0] == 0xffu && raw[1] < GP100_PATCH_EXPRESSION_LINKS) {
            status = gp100_patch_expression_set_at(preset, raw[1], NULL)
                ? GP100_OG_EDIT_OK : GP100_OG_EDIT_REJECTED;
        } else if (raw_length == 10u || (raw_length == 11u && raw[10] < GP100_PATCH_EXPRESSION_LINKS)) {
            gp100_patch_expression_t link = {.block_id = raw[0], .parameter = raw[1]};
            gp100_patch_block_t block;
            gp100_parameter_rule_t rule;
            uint32_t h = (uint32_t)raw[2] | (uint32_t)raw[3] << 8 |
                         (uint32_t)raw[4] << 16 | (uint32_t)raw[5] << 24;
            uint32_t t = (uint32_t)raw[6] | (uint32_t)raw[7] << 8 |
                         (uint32_t)raw[8] << 16 | (uint32_t)raw[9] << 24;
            memcpy(&link.heel, &h, sizeof(h));
            memcpy(&link.toe, &t, sizeof(t));
            if (!find_block(preset, raw[0], &block)) {
                status = GP100_OG_EDIT_BAD_BLOCK;
            } else if (!isfinite(link.heel) || !isfinite(link.toe) ||
                       !gp100_effect_parameter_rule(block.family, block.algorithm,
                                                    raw[1], block.parameters, &rule)) {
                status = GP100_OG_EDIT_BAD_PARAMETER;
            } else {
                if (link.heel < rule.minimum) link.heel = rule.minimum;
                if (link.heel > rule.maximum) link.heel = rule.maximum;
                if (link.toe < rule.minimum) link.toe = rule.minimum;
                if (link.toe > rule.maximum) link.toe = rule.maximum;
                status = gp100_patch_expression_set_at(preset, raw_length == 11u ? raw[10] : 0u, &link)
                    ? GP100_OG_EDIT_OK : GP100_OG_EDIT_REJECTED;
            }
        }
        effect->preset_changed = status == GP100_OG_EDIT_OK;
        return done(address, status, response, capacity, length);
    }
    return GP100_OG_EDIT_UNHANDLED;
}

bool gp100_og_edit_build_names(
    uint32_t address, uint8_t start, uint8_t count,
    const char names[][GP100_OG_EDIT_NAME_BYTES],
    uint8_t *response, size_t capacity, size_t *length)
{
    uint8_t raw[3u + GP100_OG_EDIT_NAMES_MAX * GP100_OG_EDIT_NAME_BYTES];

    if (count > GP100_OG_EDIT_NAMES_MAX) {
        return false;
    }
    raw[0] = GP100_OG_EDIT_OK;
    raw[1] = start;
    raw[2] = count;
    for (size_t i = 0u; i < count; ++i) {
        memcpy(&raw[3u + i * GP100_OG_EDIT_NAME_BYTES], names[i],
               GP100_OG_EDIT_NAME_BYTES);
    }
    return reply(address, raw, 3u + (size_t)count * GP100_OG_EDIT_NAME_BYTES,
                 response, capacity, length);
}
