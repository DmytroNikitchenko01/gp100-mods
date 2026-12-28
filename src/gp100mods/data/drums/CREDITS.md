# Credits for the drum kit

The **Drum kit** choice installs the files in this folder: `kit/` is CrocellKit, `kits/` holds the others (at the end). CrocellKit is licensed
**Creative Commons Attribution 4.0 International (CC BY 4.0)**, <https://creativecommons.org/licenses/by/4.0/>.
If you share firmware or an app that contains them, keep this credit with it.

## Drum sounds: CrocellKit

* **CrocellKit** for DrumGizmo, version 1.1 (July 2018), as distributed by the DrumGizmo project: <https://drumgizmo.org>
  (kit page: <https://drumgizmo.org/wiki/doku.php?id=kits:crocellkit>).
* Sampled and edited by **Lars Muldjord**; kit set up by Andreas, drummer of Crocell (<https://crocell.dk>); microphones set up by
  **Jacob Olsen** of JBOSound (<https://jbosound.com>). The kit was recorded while the band Crocell was making their 2018 album "Relics".
* License: CC BY 4.0.
* **Changes made here:** from every instrument only the loudest sample layer is used; the two ambience channels are mixed to mono,
  resampled from 48 kHz to 44.1 kHz, trimmed to the hit, shortened with a smooth fade-out, normalized and saved as 16-bit WAV
  (to fit the pedal's 604 KB drum memory), then arranged into the slot order of Valeton's rhythm patterns (some sounds are used in two slots) and lowered in level to match Valeton's original samples. Instruments used: KDrumL, Snare, SnareRim, HihatClosed, HihatOpen, HihatPedal, Tom1, Tom2,
  FTom1, CrashL, RideR, RideRBell, SnareRimShot. Scripts: `tools/drumkit/make_samples.py`, `tools/drumkit/make_kit.py`.

The rhythm patterns are Valeton's own and are not part of this credit.

## The other kits (`kits/`)

| folder | kit | by | licence |
| --- | --- | --- | --- |
| `drs` | [DRSKit](https://github.com/sfzinstruments/DrumGizmo.DRSKit) | the DrumGizmo project | CC BY 4.0 |
| `muldjord` | [MuldjordKit](https://github.com/sfzinstruments/DrumGizmo.MuldjordKit) | Lars Muldjord, DrumGizmo | CC BY 4.0 |
| `virtuosity` | [Virtuosity Drums](https://github.com/sfzinstruments/virtuosity_drums) | Versilian Studios and Karoryfer Samples | CC0 |
| `rusty` | [Big Rusty Drums](https://github.com/sfzinstruments/karoryfer.big-rusty-drums) | Karoryfer Samples | CC0 |
| `swirly` | [Swirly Drums](https://github.com/sfzinstruments/karoryfer.swirly-drums) | Karoryfer Samples | CC0 |
| `unruly` | [Unruly Drums](https://github.com/sfzinstruments/karoryfer.unruly-drums) | Karoryfer Samples | CC0 |
| `gmrock` | [GMRockKit](https://github.com/hydrogen-music/hydrogen/tree/main/data/drumkits/GMRockKit) | Glen MacArthur, Sebastian Moors (2024), Hydrogen | GPL 3.0 or later |
| `tr808` | [TR808EmulationKit](https://github.com/hydrogen-music/hydrogen/tree/main/data/drumkits/TR808EmulationKit) | ArtemioLabs (2024), Hydrogen | GPL 3.0 or later |
| `synth` | made by `tools/drumkit/open_kits/build.py` | this project | MIT |

**Changes made here (December 2026):** the hardest hit of each sound, its microphones mixed to mono, 44.1 kHz, 16-bit, cut with a fade-out, and
matched in level to CrocellKit with sharp peaks rounded off. The scripts are in `tools/drumkit/open_kits/`.

The changed GPL sounds stay under the GPL, not this project's MIT licence: text in `kits/GPL-3.0.txt`, originals at the links above.
A firmware file with one of these kits contains its sounds; pass on this credit (and for a GPL kit its licence) with it.
