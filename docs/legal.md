# Legal / redistribution

**Valeton data is not shipped.** Everything in a generated file that is Valeton's comes from the user's own official V2.1 file
(SHA-256 verified, re-checked on every build):

| Part | Size |
| --- | --- |
| header, section 1, section 2 (cabinet bank), section 3 (factory data) | ~0.7 MB |
| drum samples inside section 0 (an exact copy of Valeton's block) | 604 KB |
| drum pattern table inside section 0 (Valeton's, plus 251 bytes of OpenGP100's) | 17 KB |

Valeton's drum sounds are only in the file if you choose the **Valeton** drum kit, or use some of its sounds in your own kit.
The drum rhythms are always Valeton's.

The bundled firmware (committed to this repository) stores the last two blank; `update_file.compose` restores them and refuses unless
the result matches a hard-coded hash. Valeton's bootloader and updater are never shipped.

**OpenGP100** is the work of Aleksey Khristolyubov (Reddit: Natural-Mechanic7484) (thank you), included in `firmware/opengp100/sources/` with his written permission
(see `firmware/opengp100/UPSTREAM.md`; his cabinet/drum WAVs and pattern table are left out). The app's Update pedal page runs his
USB updater (`sources/tools/`), which the packaged app includes.

**Committed:** the current compiled OpenGP100 build, `src/gp100mods/data/firmware/*.sec0` (only one version is kept), so the
app works out of the box. Its two Valeton regions are blank; `tests/test_committed_bundle.py` fails if they are not.

**Drum kits (committed, `src/gp100mods/data/drums/`):** shortened and converted sounds from free drum kits, plus one kit of our own.
Who made each kit, its licence and what was changed: [`CREDITS.md`](../src/gp100mods/data/drums/CREDITS.md).

* **CC BY 4.0:** CrocellKit (the default), DRSKit, MuldjordKit. Keep the credit when you share them.
* **CC0:** Virtuosity Drums, Big Rusty Drums, Swirly Drums, Unruly Drums. No conditions.
* **GPL 3.0 or later:** GMRockKit, TR-808. These sounds stay under the GPL, not this project's MIT licence.
* **MIT, like this project:** Synth kit.

This also applies to a firmware file you share: it contains the sounds of the kit you chose.

**Names of devices:** effects are named after the amps, pedals and cabinets they are modelled on, so that players can find the sound,
and the strobe view of the tuner after Peterson's strobe tuners.
These names are trademarks of their owners, who have nothing to do with this project and did not approve it. What an effect is modelled on
comes from Valeton's manuals ([effect names](effect-names.md)).

**Cabinets (committed, `src/gp100mods/data/cabs/`):** 13 impulse responses computed by `.agent-kit/tools/cabmodel/cabmodel.py` from the frequency
responses the makers of the speakers publish. No recording is in them. The names say what each is modelled on, and which speaker stands in for one without a curve is in
`data/cabs/LICENSE.txt`.

**Font (committed, `src/gp100mods/data/fonts/`):** Inter by The Inter Project Authors, SIL Open Font License 1.1, unmodified.
Anyone distributing the app must keep `data/fonts/LICENSE.txt` with it.

**NAM block (committed):** the network code is tone3000/embedded (MIT, TONE3000); the capture converter in the app is adapted from
the tools of OpenGP5/NAM-Loader (MIT). Names, links and
licence texts are in `firmware/opengp100/sources/audio/effects/nam/NOTICE-NAM.md`, and a copy ships with the app
(`src/gp100mods/data/NOTICE-NAM.md`). Anyone distributing the firmware or the app must keep it.

**Tab player (committed, `src/gp100mods/data/alphatab/`):** alphaTab 1.9.0 (MPL-2.0, Daniel Kuschny and contributors; source:
https://github.com/CoderLine/alphaTab), the music font Bravura (SIL Open Font License 1.1, Steinberg), both unmodified, and the sound font
GeneralUser GS 2.0.3 by S. Christian Collins (free to use and change in software; packed smaller by `tools/soundfont_sf3.py`).
`band.sf3` (made by `tools/band_font.py`): guitars and bass by Karoryfer Lecolds (Black And Green Guitars, Black And Blue Basses; CC0), drums from the
MuldjordKit by Lars Muldjord (CC BY 4.0), mixed and shortened here. The cabinet in `band.js` is an impulse response by Darwin's Cat (CC BY 4.0). Anyone distributing the app must keep the `LICENSE-*.txt` files with them. `index.html`, `page.css` and `page.js` are ours.
