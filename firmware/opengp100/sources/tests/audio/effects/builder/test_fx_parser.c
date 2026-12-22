#include "audio/effects/builder/fx_builder.h"
#include "audio/effects/builder/fx_recipes.h"
#include "storage/preset_record.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;
#define CHECK(condition, ...) do { if (!(condition)) { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); ++failures; } } while (0)

/* The Harm Trem blob exactly as format v1 shipped it (2026-12-20). NEVER regenerate this: every later firmware must still
 * load it and sound the same. */
static const uint8_t FROZEN_V1[] = {
    0x4f, 0x47, 0x46, 0x58, 0x01, 0x00, 0x01, 0x00, 0x04, 0x01, 0x00, 0x00, 0x0c, 0x96, 0x60, 0x45,
    0x01, 0x01, 0x12, 0x00, 0x06, 0x09, 0x48, 0x61, 0x72, 0x6d, 0x20, 0x54, 0x72, 0x65, 0x6d, 0x06,
    0x48, 0x61, 0x72, 0x6d, 0x54, 0x72, 0x02, 0x01, 0x49, 0x00, 0x04, 0x04, 0x52, 0x61, 0x74, 0x65,
    0x01, 0x00, 0x00, 0x00, 0x3f, 0x00, 0x00, 0x40, 0x41, 0x00, 0x00, 0x80, 0x40, 0x05, 0x44, 0x65,
    0x70, 0x74, 0x68, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0x42, 0x00, 0x00, 0x70, 0x42,
    0x04, 0x54, 0x6f, 0x6e, 0x65, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0x42, 0x00, 0x00,
    0x48, 0x42, 0x03, 0x56, 0x4f, 0x4c, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0x42, 0x00,
    0x00, 0x48, 0x42, 0x03, 0x01, 0x4c, 0x00, 0x05, 0x01, 0x01, 0x00, 0xff, 0x01, 0x02, 0x01, 0x00,
    0x00, 0x00, 0x48, 0x44, 0x02, 0x01, 0xff, 0xff, 0x03, 0x04, 0x03, 0x00, 0x00, 0x00, 0x80, 0x40,
    0x01, 0x9a, 0x99, 0x19, 0x3f, 0x02, 0x00, 0x00, 0x00, 0x00, 0x03, 0x01, 0x02, 0x03, 0x02, 0xff,
    0x01, 0x00, 0x00, 0x00, 0x80, 0x3f, 0x03, 0x01, 0x01, 0x04, 0x01, 0xff, 0x01, 0x00, 0x00, 0x00,
    0x80, 0x3f, 0x04, 0x01, 0x01, 0x02, 0x00, 0xff, 0x02, 0x00, 0x00, 0x00, 0x80, 0x3f, 0x01, 0x00,
    0x00, 0x80, 0x3f, 0x04, 0x01, 0x3d, 0x00, 0x05, 0x00, 0x01, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x01, 0x01, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80, 0x3f,
    0x02, 0x00, 0x00, 0x01, 0x00, 0x00, 0x48, 0x43, 0x00, 0x80, 0x3b, 0x45, 0x03, 0x04, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x40, 0x03, 0x04, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x40,
};

typedef struct buf { uint8_t d[GP100_FXB_MAX_BLOB + 64]; size_t n; } buf_t;

static void put(buf_t *b, const void *p, size_t n) { memcpy(b->d + b->n, p, n); b->n += n; }
static void u8(buf_t *b, unsigned v) { b->d[b->n++] = (uint8_t)v; }
static void f32(buf_t *b, float v) { put(b, &v, 4u); }
static void section(buf_t *out, unsigned tag, unsigned flags, const buf_t *payload)
{
    u8(out, tag); u8(out, flags); u8(out, (unsigned)(payload->n & 255u)); u8(out, (unsigned)(payload->n >> 8));
    put(out, payload->d, payload->n);
}
static void text(buf_t *b, const char *s) { u8(b, (unsigned)strlen(s)); put(b, s, strlen(s)); }

/* Seal: header + CRC. */
static void seal(buf_t *b, unsigned format, unsigned min_engine)
{
    buf_t out = {{0}, 0u};
    const uint32_t total = (uint32_t)(16u + b->n);
    uint32_t crc;
    put(&out, "OGFX", 4u); u8(&out, format & 255u); u8(&out, format >> 8); u8(&out, min_engine & 255u); u8(&out, min_engine >> 8);
    put(&out, &total, 4u); put(&out, "\0\0\0\0", 4u); put(&out, b->d, b->n);
    crc = gp100_crc32(out.d, out.n);
    memcpy(out.d + 12, &crc, 4u);
    *b = out;
}

typedef struct opts { int skip_section; int extra_optional; int extra_required; int block_type; int block_version; int param_id; float param_value; int params; int dup_meta; } opts_t;

/* One LFO -> VCA recipe. */
static buf_t make(const opts_t *o)
{
    buf_t body = {{0}, 0u}, p;
    p = (buf_t){{0}, 0u}; u8(&p, 6); text(&p, "Test"); text(&p, "Tst");
    if (o->skip_section != 1) section(&body, 1, 1, &p);
    if (o->dup_meta) section(&body, 1, 1, &p);
    p = (buf_t){{0}, 0u}; u8(&p, 1); text(&p, "Rate"); u8(&p, 1); f32(&p, 0.5f); f32(&p, 12.0f); f32(&p, 4.0f);
    if (o->skip_section != 2) section(&body, 2, 1, &p);
    if (o->extra_optional) { buf_t x = {{0}, 0u}; u8(&x, 1); u8(&x, 2); u8(&x, 3); section(&body, 77, 0, &x); }
    if (o->extra_required) { buf_t x = {{0}, 0u}; u8(&x, 1); section(&body, 78, 1, &x); }
    p = (buf_t){{0}, 0u}; u8(&p, 1);
    u8(&p, (unsigned)o->block_type); u8(&p, (unsigned)o->block_version); u8(&p, 255); u8(&p, 255); u8(&p, 1); u8(&p, 255); u8(&p, (unsigned)o->params);
    if (o->params > 0) { u8(&p, (unsigned)o->param_id); f32(&p, o->param_value); }
    if (o->skip_section != 3) section(&body, 3, 1, &p);
    p = (buf_t){{0}, 0u}; u8(&p, 1); u8(&p, 0); u8(&p, 0); u8(&p, 0); u8(&p, 2); f32(&p, 0.0f); f32(&p, 0.0f);   /* control 0 -> block 0 param 0, direct */
    if (o->skip_section != 4) section(&body, 4, 1, &p);
    seal(&body, 1, 1);
    return body;
}

static opts_t defaults(void)
{
    /* a VCA (type 3) cannot sit alone with its input from buffer 255, so use LFO (type 2): out0 = buffer 1... */
    return (opts_t){0, 0, 0, 2, 1, 0, 3.0f, 1, 0};
}

static gp100_fxb_status_t parse(const buf_t *b, gp100_fxb_recipe_t *r) { return gp100_fxb_parse(b->d, b->n, r); }

static void fix_crc(buf_t *b)
{
    uint32_t crc;
    memset(b->d + 12, 0, 4u);
    crc = gp100_crc32(b->d, b->n);
    memcpy(b->d + 12, &crc, 4u);
}

static void test_frozen_v1(void)
{
    gp100_fxb_recipe_t r;
    gp100_fx_builder_t *builder = calloc(1, sizeof(*builder));
    float audio[128 * 2];
    const float controls[4] = {4.0f, 60.0f, 50.0f, 50.0f};

    CHECK(parse(&(buf_t){{0}, 0u}, &r) == GP100_FXB_ERR_MAGIC, "empty");
    CHECK(gp100_fxb_parse(FROZEN_V1, sizeof(FROZEN_V1), &r) == GP100_FXB_OK, "frozen v1 blob refused");
    CHECK(strcmp(r.name, "Harm Trem") == 0 && strcmp(r.short_name, "HarmTr") == 0 && r.group == 6u, "frozen meta");
    CHECK(r.control_count == 4u && strcmp(r.control[0].name, "Rate") == 0 && r.control[0].unit == 1u &&
          r.control[0].min == 0.5f && r.control[0].max == 12.0f && r.control[0].def == 4.0f, "frozen controls");
    CHECK(r.block_count == 5u && r.map_count == 5u && r.block[0].type == GP100_FXB_SPLIT && r.block[0].param[0] == 800.0f, "frozen blocks");
    CHECK(gp100_fxb_recipe_cost(&r) == 6u, "harm trem cost %u", gp100_fxb_recipe_cost(&r));
    CHECK(gp100_fxb_recipe_memory(&r) == 0u, "harm trem memory");
    for (size_t f = 0u; f < 128u; ++f) audio[2u * f] = audio[2u * f + 1u] = 0.3f * sinf(0.1f * (float)f);
    CHECK(gp100_fx_builder_reset_blob(builder, FROZEN_V1, sizeof(FROZEN_V1), controls, NULL, 0u) == GP100_FXB_OK, "frozen reset");
    CHECK(gp100_fx_builder_process(builder, controls, audio, 128u, true), "frozen process");
    /* The firmware's current Harm Trem blob must still parse to the same recipe as the frozen one (the sound is frozen too). */
    {
        gp100_fxb_recipe_t now;
        CHECK(gp100_fxb_parse(GP100_FXB_BLOB_HARM_TREM, GP100_FXB_BLOB_HARM_TREM_SIZE, &now) == GP100_FXB_OK, "current blob");
        CHECK(memcmp(&now, &r, sizeof(r)) == 0, "current Harm Trem differs from frozen v1");
    }
    free(builder);
}

static void test_good_and_defaults(void)
{
    opts_t o = defaults();
    buf_t b;
    gp100_fxb_recipe_t r;

    b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_OK, "good blob refused");
    CHECK(r.block[0].param[0] == 3.0f && r.block[0].param[1] == 1.0f && r.block[0].param[2] == 0.0f, "params / defaults");
    o.params = 0; b = make(&o);   /* no params at all: everything is the default (rate 1, depth 1, wave 0) */
    CHECK(parse(&b, &r) == GP100_FXB_OK && r.block[0].param[0] == 1.0f && r.block[0].param[1] == 1.0f, "missing params = defaults");
    o = defaults(); o.param_value = 1000.0f; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_OK && r.block[0].param[0] == 20.0f, "out of range clamped: %g", r.block[0].param[0]);
    o.param_value = -5.0f; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_OK && r.block[0].param[0] == 0.05f, "below range clamped: %g", r.block[0].param[0]);
    o = defaults(); o.param_id = 5; b = make(&o);   /* LFO has 3 params: id 5 is from a newer engine, skipped */
    CHECK(parse(&b, &r) == GP100_FXB_OK && r.block[0].param[0] == 1.0f, "unknown param id skipped");
    o = defaults(); o.param_value = NAN; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_INVALID && r.block_count == 0u, "NaN accepted");
    o.param_value = INFINITY; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_INVALID, "Inf accepted");
}

static void test_refusals(void)
{
    opts_t o = defaults();
    buf_t b;
    gp100_fxb_recipe_t r;

    o.extra_optional = 1; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_OK, "unknown optional section refused");
    o = defaults(); o.extra_required = 1; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_NEWER && r.block_count == 0u, "unknown required section accepted");
    o = defaults(); o.block_type = 40; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_NEWER, "unknown block type accepted");
    o = defaults(); o.block_version = 2; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_NEWER, "newer block version accepted");
    for (int s = 1; s <= 4; ++s) { o = defaults(); o.skip_section = s; b = make(&o); CHECK(parse(&b, &r) == GP100_FXB_ERR_SECTION, "missing section %d accepted", s); }
    o = defaults(); o.dup_meta = 1; b = make(&o);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_SECTION, "duplicate section accepted");
    o = defaults(); b = make(&o);
    b.d[0] = 'X'; fix_crc(&b);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_MAGIC, "bad magic");
    b = make(&o); b.d[4] = 2; fix_crc(&b);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_FORMAT, "format 2");
    b = make(&o); b.d[6] = 2; fix_crc(&b);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_NEWER, "min engine 2");
    b = make(&o); b.d[b.n - 1] ^= 1u;
    CHECK(parse(&b, &r) == GP100_FXB_ERR_CRC, "bad crc");
    b = make(&o); b.d[8] += 1u; fix_crc(&b);
    CHECK(parse(&b, &r) == GP100_FXB_ERR_LENGTH, "length field wrong");
    b = make(&o); b.n -= 1u;
    CHECK(parse(&b, &r) == GP100_FXB_ERR_LENGTH, "truncated blob");
    b = make(&o);
    CHECK(gp100_fxb_parse(b.d, b.n + 1u, &r) == GP100_FXB_ERR_LENGTH, "length argument too long");
    CHECK(gp100_fxb_parse(NULL, 0u, &r) == GP100_FXB_ERR_MAGIC, "NULL blob");
    CHECK(gp100_fxb_parse(b.d, b.n, NULL) == GP100_FXB_ERR_INVALID, "NULL recipe");
    {   /* section whose payload is cut short inside (length field covers it, content is not enough) */
        buf_t body = {{0}, 0u}, p = {{0}, 0u};
        u8(&p, 6); u8(&p, 9);   /* name length 9 but nothing follows */
        section(&body, 1, 1, &p);
        seal(&body, 1, 1);
        CHECK(parse(&body, &r) == GP100_FXB_ERR_SECTION, "short meta payload accepted");
    }
    {   /* every prefix of the frozen blob is refused (never crashes) */
        for (size_t n = 0u; n < sizeof(FROZEN_V1); ++n) CHECK(gp100_fxb_parse(FROZEN_V1, n, &r) != GP100_FXB_OK, "prefix %zu accepted", n);
    }
    {   /* flip every byte of the frozen blob with a valid CRC: must not crash, never accept something unsafe */
        uint8_t copy[sizeof(FROZEN_V1)];
        for (size_t i = 16u; i < sizeof(FROZEN_V1); ++i) {
            uint32_t crc;
            memcpy(copy, FROZEN_V1, sizeof(copy));
            copy[i] ^= 0xa5u;
            memset(copy + 12, 0, 4u);
            crc = gp100_crc32(copy, sizeof(copy));
            memcpy(copy + 12, &crc, 4u);
            if (gp100_fxb_parse(copy, sizeof(copy), &r) == GP100_FXB_OK) CHECK(gp100_fxb_recipe_valid(&r), "byte %zu: accepted but invalid", i);
        }
    }
}

int main(void)
{
    test_frozen_v1();
    test_good_and_defaults();
    test_refusals();
    if (failures != 0) { fprintf(stderr, "%d failure(s)\n", failures); return 1; }
    puts("fx_parser: ok");
    return 0;
}
