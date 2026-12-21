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
"""

OG_COMMANDS = f"""    {MARK}
    if (address == UINT32_C(0x4f470078)) {{
        return done(address, !is_read && gp100_hw_bench_request(raw, raw_length) ? GP100_OG_EDIT_OK
                                                                                   : GP100_OG_EDIT_BAD_REQUEST,
                    response, capacity, length);
    }}
    if (address == UINT32_C(0x4f470079)) {{
        const size_t n = gp100_hw_bench_result(out, sizeof(out));
        return n != 0u && reply(address, out, n, response, capacity, length)
            ? GP100_OG_EDIT_RESPONSE : GP100_OG_EDIT_UNHANDLED;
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
    insert(app, '#include "protocol/midi/sysex/vendor_sysex_live.h"\n', f"{MARK}\nvoid gp100_hw_bench_service(void);\n")
    insert(app, "            GP100_ApplicationServiceCaptureJob();\n", f"            gp100_hw_bench_service(); {MARK}\n")
    app.write_text(app.read_text() + f'\n{MARK}\n#include "app/hw_bench.c"\n')
    insert(og, "#include <string.h>\n", OG_PROTOTYPES)
    insert(og, "    if (is_read) {\n        if (address == GP100_OG_EDIT_HELLO", OG_COMMANDS, after=False)
    print(f"{root}: bench hooks added")


if __name__ == "__main__":
    main()
