"""Turn an OpenGP100 sources tree into a bench build: adds app/hw_bench.c and three small hooks.

usage: python patch_tree.py SOURCES_DIR
Each hook is anchored on a line that exists in OpenGP100 0.5.x; the script stops with a clear message if an anchor is
gone, and does nothing to a tree it has already patched.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARK = "/* hw-bench */"

OG_PROTOTYPES = f"""{MARK}
bool gp100_hw_bench_request(const uint8_t *raw, size_t length);
size_t gp100_hw_bench_result(uint8_t *out, size_t capacity);
extern volatile uint8_t gp100_hw_bench_loopback;
extern volatile uint8_t gp100_hw_bench_press;
void gp100_hw_bench_usb(uint32_t values[8]);
void gp100_hw_bench_tuner(uint32_t values[8]);
void gp100_hw_bench_pins(uint32_t values[8]);
size_t gp100_hw_bench_pads(uint8_t page, uint8_t out[64]);
void gp100_hw_bench_pull_up(bool on);
void gp100_hw_bench_fill_select(uint8_t page, uint8_t target);
void gp100_hw_bench_fill_page(uint32_t values[8]);
void gp100_hw_bench_panel_start(uint8_t mode);
void gp100_hw_bench_panel_result(uint32_t values[8]);
"""

OG_COMMANDS = f"""    {MARK}
    if (address == UINT32_C(0x4f470038)) {{
        return done(address, !is_read && gp100_hw_bench_request(raw, raw_length) ? GP100_OG_EDIT_OK
                                                                                   : GP100_OG_EDIT_BAD_REQUEST,
                    response, capacity, length);
    }}
    if (address == UINT32_C(0x4f470039)) {{
        const size_t n = gp100_hw_bench_result(out, sizeof(out));
        return n != 0u && reply(address, out, n, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }}
    if (address == UINT32_C(0x4f47003f)) {{
        /* pins.py. read [0]: the two ADC values; read [1..4]: how 32 pads are set; write [1] / [0]: pull-ups on unused pads. */
        if (!is_read) {{
            gp100_hw_bench_pull_up(raw_length != 0u && raw[0] == 1u);
            return done(address, GP100_OG_EDIT_OK, response, capacity, length);
        }}
        out[0] = GP100_OG_EDIT_OK;
        return reply(address, out, 1u + gp100_hw_bench_pads(raw_length != 0u ? raw[0] : 0u, out + 1), response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }}
    if (address == UINT32_C(0x4f47003a) || address == UINT32_C(0x4f47003b) || address == UINT32_C(0x4f47003c) ||
        address == UINT32_C(0x4f47003d) || address == UINT32_C(0x4f47003e)) {{
        /* 3a: write 0/1/2 = USB loopback (2: as dry guitar), 3 = the computer plays into the tuner; read: the USB rings and
         * counters. 3b: read what the tuner shows. 3c: read the pins. 3d: the fill of the USB playback buffer
         * at every block (usbfill.py): write [page, start reserve], page 255 starts a new trace.
         * 3e: transfers to the panel that failed (panelstress.py). */
        uint32_t values[8];
        if (!is_read && address == UINT32_C(0x4f47003d)) {{
            gp100_hw_bench_fill_select(raw_length != 0u ? raw[0] : 0u, raw_length > 1u ? raw[1] : 0u);
            return done(address, GP100_OG_EDIT_OK, response, capacity, length);
        }}
        if (!is_read && address == UINT32_C(0x4f47003e)) {{
            gp100_hw_bench_panel_start(raw_length != 0u ? raw[0] : 0u);
            return done(address, GP100_OG_EDIT_OK, response, capacity, length);
        }}
        if (!is_read && raw_length != 0u && (raw[0] & 0xf0u) == 0x10u) {{
            gp100_hw_bench_press = raw[0];         /* 3a: 0x10 + a button: pressed and let go (footpress.py) */
            return done(address, GP100_OG_EDIT_OK, response, capacity, length);
        }}
        if (!is_read) {{
            gp100_hw_bench_loopback = raw_length != 0u ? raw[0] : 0u;
            return done(address, GP100_OG_EDIT_OK, response, capacity, length);
        }}
        if (address == UINT32_C(0x4f47003b)) {{
            gp100_hw_bench_tuner(values);
        }} else if (address == UINT32_C(0x4f47003c)) {{
            gp100_hw_bench_pins(values);
        }} else if (address == UINT32_C(0x4f47003d)) {{
            gp100_hw_bench_fill_page(values);
        }} else if (address == UINT32_C(0x4f47003e)) {{
            gp100_hw_bench_panel_result(values);
        }} else {{
            gp100_hw_bench_usb(values);
        }}
        out[0] = GP100_OG_EDIT_OK;
        for (size_t i = 0u; i < 32u; ++i) {{
            out[1u + i] = (uint8_t)(values[i / 4u] >> (8u * (i % 4u)));
        }}
        return reply(address, out, 33u, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
    }}
"""

# What the computer plays goes back to it, instead of the guitar: tools/hwbench/usbloop.c times the way round. 1: as a
# recording with effects (written when the block is done), 2: as the dry guitar on both sides (written at its start).
LOOPBACK = f"""    {MARK}
    if (gp100_hw_bench_loopback == 1u || gp100_hw_bench_loopback == 2u) {{
        return GP100_USB_CaptureWrite(s_usbPlaybackPcm, GP100_AUDIO_BLOCK_FRAMES);
    }}
"""

DRY_ANCHOR = "    const bool captureDryOnly = "
DRY_CHOICE = "gp100_hw_bench_loopback != 0u ? gp100_hw_bench_loopback == 2u : "
DRY_WRITE = "    captureWritten = captureStreaming && captureDryOnly && usbDryReady &&\n"
DRY_LOOPBACK = f"""    {MARK}
    if (gp100_hw_bench_loopback != 0u) {{
        memcpy(s_usbDryPcm, s_usbPlaybackPcm, sizeof(s_usbDryPcm));
    }}
"""

# The tuner listens to the computer instead of the guitar: tools/hwbench/tunertest.py.
TUNER_FEED = "    if (s_tunerPitch != NULL)\n"
TUNER_CHOICE = "    if (s_tunerPitch != NULL && gp100_hw_bench_loopback != 3u)\n"
TUNER_FROM_USB = f"""    {MARK}
    if (s_tunerPitch != NULL && gp100_hw_bench_loopback == 3u)
    {{
        float mono[GP100_AUDIO_BLOCK_FRAMES];
        for (frame = 0u; frame < GP100_AUDIO_BLOCK_FRAMES; ++frame)
        {{
            mono[frame] = (float)s_usbPlaybackPcm[2u * frame] / GP100_PCM24_SCALE;
        }}
        gp100_tuner_pitch_feed(s_tunerPitch, mono, GP100_AUDIO_BLOCK_FRAMES, 1u);
    }}
"""
TUNER_READ = "    result = gp100_tuner_pitch_read(&s_tunerPitch, &hz, &attack);\n"
TUNER_TIMED = f"""    {MARK}
    const uint32_t lookStart = DWT->CYCCNT;
{TUNER_READ}    gp100_hw_bench_tuner_look(result, DWT->CYCCNT - lookStart, attack);
"""
TUNER_STRUM = "        if (gp100_strum_step(&s_strumPitch, strings, count, &strum))\n"
TUNER_STRUM_TIMED = f"""        {MARK}
        const uint32_t strumStart = DWT->CYCCNT;
        const bool strumDone = gp100_strum_step(&s_strumPitch, strings, count, &strum);
        gp100_hw_bench_tuner_strum(DWT->CYCCNT - strumStart, s_strumPitch.step);
        if (strumDone)
"""
TUNER_DRAW = "        s_tunerRenderMs = now;\n        (void)GP100_ApplicationRender();\n"
TUNER_DRAW_TIMED = f"""        s_tunerRenderMs = now;
        {MARK}
        const uint32_t drawStart = DWT->CYCCNT;
        (void)GP100_ApplicationRender();
        gp100_hw_bench_tuner_draw(DWT->CYCCNT - drawStart);
"""

# A press as the input queue brings it: tools/hwbench/footpress.py.
PRESS_ANCHOR = "\n    while (GP100_ControlInputPop(&event))\n"
PRESS = f"""
    {MARK}
    {{
        extern volatile uint8_t gp100_hw_bench_press;
        if (gp100_hw_bench_press != 0u)
        {{
            const uint32_t button = UINT32_C(0x30000000) | (uint32_t)(gp100_hw_bench_press & 7u) << 24;
            gp100_hw_bench_press = 0u;
            event = (gp100_event_t){{.code = button | (uint32_t)GP100_BUTTON_PRESS << 16, .value = g_gp100_board_state.milliseconds}};
            (void)GP100_ApplicationHandleEvent(&event);
            event = (gp100_event_t){{.code = button | (uint32_t)GP100_BUTTON_RELEASE << 16, .value = g_gp100_board_state.milliseconds}};
            (void)GP100_ApplicationHandleEvent(&event);
            sawEvent = true;
        }}
    }}"""

USB_STATUS = f"""
{MARK}
void gp100_hw_bench_usb(uint32_t values[8]);
void gp100_hw_bench_usb(uint32_t values[8])
{{
    const uint32_t mask = DisableGlobalIRQ();
    values[0] = (uint32_t)gp100_usb_capture_available(&s_captureRing);
    values[1] = (uint32_t)gp100_usb_playback_available(&s_playbackRing);
    values[2] = s_status.audio_in_packets;
    values[3] = s_status.audio_out_packets;
    values[4] = s_status.transfer_errors;
    values[5] = HW_BENCH_CAPTURE_SHORT;     /* short packets, target << 24 */
#ifdef GP100_USB_RATE_NOMINAL_Q16
    values[6] = s_captureRing.restarts;
    values[7] = s_playbackRing.restarts;
#else
    values[6] = values[7] = 0u;
#endif
    EnableGlobalIRQ(mask);
}}
"""


def insert(path: Path, anchor: str, text: str, after: bool = True):
    src = path.read_text()
    if src.count(anchor) != 1:
        sys.exit(f"{path}: anchor not found exactly once: {anchor!r}")
    i = src.index(anchor) + (len(anchor) if after else 0)
    path.write_text(src[:i] + text + src[i:])


def main():
    root = Path(sys.argv[1])
    app = root / "app" / "application.c"
    og = root / "protocol" / "midi" / "sysex" / "vendor_sysex_og_edit.c"
    shutil.copyfile(HERE / "firmware" / "hw_bench.c", root / "app" / "hw_bench.c")
    if MARK in app.read_text():
        print(f"{root}: already patched (hw_bench.c refreshed)")
        return
    insert(app, '#include "protocol/midi/sysex/vendor_sysex_live.h"\n', f"{MARK}\nvoid gp100_hw_bench_service(void);\n"
           "static void gp100_hw_bench_tuner_look(int result, uint32_t cycles, bool attack);\n"
           "static void gp100_hw_bench_tuner_draw(uint32_t cycles);\n"
           "void gp100_hw_bench_tuner_strum(uint32_t cycles, uint32_t step);\n")
    insert(app, "            GP100_ApplicationServiceCaptureJob();\n", f"            gp100_hw_bench_service(); {MARK}\n")
    # Since the first cabinet of a chain lives in DTCM the bench measures it there (and in SDRAM on request).
    binding = root / "audio" / "engine" / "audio_binding.c"
    fast = "static gp100_cabinet_t s_firstCabinet"
    define = ""
    if fast in binding.read_text():
        binding.write_text(binding.read_text().replace(fast, f"{MARK} extern gp100_cabinet_t s_firstCabinet;\n{fast[7:]}"))
        define = "#define HW_BENCH_FAST_CABINET 1\n"
        extras = "static gp100_cabinet_extras_t s_firstCabinetExtras"
        if extras in binding.read_text():
            binding.write_text(binding.read_text().replace(extras, f"{MARK} extern gp100_cabinet_extras_t s_firstCabinetExtras;\n{extras[7:]}"))
            define += "#define HW_BENCH_CABINET_EXTRAS 1\n"
    app.write_text(app.read_text() + f'\n{MARK}\n{define}#include "app/hw_bench.c"\n')
    insert(app, PRESS_ANCHOR, PRESS, after=False)
    insert(binding, "static bool GP100_AudioBindingWriteUsbCapture(", f"{MARK} volatile uint8_t gp100_hw_bench_loopback, gp100_hw_bench_press;\n",
           after=False)
    insert(binding, "        return GP100_USB_CaptureIdle(GP100_AUDIO_BLOCK_FRAMES);\n    }\n", LOOPBACK)
    if DRY_ANCHOR in binding.read_text():       # 0.8.0 and later: the dry guitar is written at the start of the block
        insert(binding, DRY_ANCHOR, DRY_CHOICE)
        insert(binding, DRY_WRITE, DRY_LOOPBACK, after=False)
    if TUNER_FEED in binding.read_text():       # 0.8.0 and later: the tuner listens to the audio
        binding.write_text(binding.read_text().replace(TUNER_FEED, TUNER_CHOICE))
        insert(binding, "    if (preLooper)\n    {\n        looperWetReady", TUNER_FROM_USB, after=False)
        source = app.read_text()
        if source.count(TUNER_READ) != 1 or source.count(TUNER_DRAW) != 1:
            sys.exit(f"{app}: the tuner's read is not where it was")
        app.write_text(source.replace(TUNER_STRUM, TUNER_STRUM_TIMED).replace(TUNER_READ, TUNER_TIMED).replace(TUNER_DRAW, TUNER_DRAW_TIMED).replace("\n#include \"app/hw_bench.c\"\n",
                                                                       "\n#define HW_BENCH_TUNER 1\n#include \"app/hw_bench.c\"\n"))
    playback = root / "protocol" / "usb" / "usb_audio_playback.c"
    if "playback->target = GP100_USB_PLAYBACK_TARGET_FRAMES;" in playback.read_text():      # 0.7.0 and later
        playback.write_text(playback.read_text().replace("playback->target = GP100_USB_PLAYBACK_TARGET_FRAMES;",
            "playback->target = gp100_hw_bench_target != 0u ? gp100_hw_bench_target : GP100_USB_PLAYBACK_TARGET_FRAMES;"))
        insert(playback, "#include <string.h>\n", f"{MARK}\nextern volatile uint8_t gp100_hw_bench_target;\nvoid gp100_hw_bench_fill(size_t available);\n")
        insert(playback, "    available = gp100_usb_playback_available(playback);\n", f"    gp100_hw_bench_fill(available); {MARK}\n")
    # Every transfer to the panel reports how it ended (panelstress.py).
    panel = root / "display" / "gp100_display.c"
    insert(panel, "static void GP100_DisplayDelayMs(", f"{MARK}\nstatus_t gp100_hw_bench_panel(status_t status, bool pixels);\n", after=False)
    source = panel.read_text()
    waits = "    if (status == kStatus_Success && !GP100_DisplayWaitIdle())\n    {\n        status = kStatus_LPSPI_Timeout;\n    }\n    return status;\n"
    old = "    return LPSPI_MasterTransferBlocking(LPSPI1, &transfer);\n"              # up to 0.7.0
    if source.count(waits) + source.count(old) != 1:
        sys.exit(f"{panel}: the transfer is not where it was")
    source = source.replace(waits, waits.replace("return status", "return gp100_hw_bench_panel(status, false)"))
    panel.write_text(source.replace(old, "    return gp100_hw_bench_panel(LPSPI_MasterTransferBlocking(LPSPI1, &transfer), false);\n"))
    transport = root / "display" / "display_transport.c"
    insert(transport, "static volatile bool s_initialized;\n", f"{MARK}\nstatus_t gp100_hw_bench_panel(status_t status, bool pixels);\n", after=False)
    source = transport.read_text()
    for end in ("        return kStatus_LPSPI_Timeout;\n", "    return s_transferError ? kStatus_LPSPI_Error : kStatus_Success;\n"):
        if source.count(end) != 1:
            sys.exit(f"{transport}: anchor not found exactly once: {end!r}")
        what = end.strip()[len("return "):-1]
        source = source.replace(end, end.replace(what, f"gp100_hw_bench_panel({what}, true)"))
    transport.write_text(source)
    adapter = root / "protocol" / "usb" / "usb_device_adapter.c"
    follows = "short_packets" in (root / "protocol" / "usb" / "usb_audio_capture.h").read_text()       # after 0.13.0
    short = "(s_captureRing.short_packets & 0xffffffu) | ((uint32_t)s_captureRing.target << 24)" if follows else "0u"
    adapter.write_text(adapter.read_text() + f"\n#define HW_BENCH_CAPTURE_SHORT ({short})" + USB_STATUS)
    insert(og, "#include <string.h>\n", OG_PROTOTYPES)
    insert(og, "    if (is_read) {\n        if (address == GP100_OG_EDIT_HELLO", OG_COMMANDS, after=False)
    print(f"{root}: bench hooks added")


if __name__ == "__main__":
    main()
