"""Build an 8 MiB pseudo flash dump from the official V2.1 update file (for OpenGP100 host tests only).
Section 0 (application slot) at 0x080000, section 2 (factory cabinet bank) at 0x680000, the rest erased (0xFF)."""
import struct, sys
src, dst = sys.argv[1], sys.argv[2]
d = open(src, 'rb').read()
body = d[0x30:]
secs = [struct.unpack_from('<II', body, 8 * i) for i in range(4)]
flash = bytearray(b'\xff' * 0x800000)
def put(off, i):
    o, n = secs[i]
    flash[off:off + n] = body[o:o + n]
put(0x080000, 0)
put(0x680000, 2)
open(dst, 'wb').write(flash)
print('sections', [(hex(o), hex(n)) for o, n in secs])
