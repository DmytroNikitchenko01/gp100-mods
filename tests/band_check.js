// Plays a tab with alphaTab's synthesizer and data/alphatab/band.js, without a browser, and prints what came out. Used by test_studio.py.
'use strict';
const fs = require('fs'), vm = require('vm'), path = require('path');
const dir = path.join(__dirname, '..', 'src', 'gp100mods', 'data', 'alphatab') + path.sep;
const read = name => fs.readFileSync(dir + name, 'utf8');
const load = code => vm.runInThisContext('(function () { var module, exports, define;' + code + '\n}).call(globalThis)');
load(read('alphaTab.min.js'));
const at = globalThis.alphaTab, plain = at.synth.AlphaSynth.prototype.loadMidiFile;
load(read('band.js'));
const withBand = at.synth.AlphaSynth.prototype.loadMidiFile;
const event = () => { const all = []; return { on: f => { all.push(f); return () => {}; }, off() {}, trigger: x => all.forEach(f => f(x)) }; };

function play(volume, band, rate = 48000) {                // 48000: what the app's web engine uses
    at.synth.AlphaSynth.prototype.loadMidiFile = band ? withBand : plain;
    const settings = new at.Settings(), score = at.importer.ScoreLoader.loadAlphaTex(fs.readFileSync(process.argv[2], 'utf8'), settings);
    const blocks = [], none = () => {};
    const output = { sampleRate: rate, ready: event(), samplesPlayed: event(), sampleRequest: event(), open() { this.ready.trigger(); }, play: none, pause: none,
                     destroy: none, activate: none, resetSamples: none, addSamples: x => blocks.push(new Float32Array(x)) };
    const synth = new at.synth.AlphaSynth(output, 500), midi = new at.midi.MidiFile();
    synth.loadSoundFont(new Uint8Array(fs.readFileSync(dir + 'GeneralUser-GS.sf3')), false);
    if (band) synth.loadSoundFont(new Uint8Array(fs.readFileSync(dir + 'band.sf3')), true);
    new at.midi.MidiFileGenerator(score, settings, new at.midi.AlphaSynthMidiFileHandler(midi)).generate();
    synth.loadMidiFile(midi);
    synth.masterVolume = volume;
    synth.play();
    for (let i = 0; i < 80; i++) output.sampleRequest.trigger();
    let sum = 0, n = 0, peak = 0, broken = 0;
    for (const b of blocks) for (const x of b) { if (!Number.isFinite(x)) { broken++; continue; } sum += x * x; n++; peak = Math.max(peak, Math.abs(x)); }
    return { rms: Math.sqrt(sum / n), peak, broken, patched: !!(synth.synthesizer.band && synth.synthesizer.band.patched && !synth.synthesizer.band.broken), parts: synth.synthesizer.band ? synth.synthesizer.band.parts.size : 0, program: score.tracks[0].playbackInfo.program };
}
const full = play(1, true), quarter = play(.25, true), before = play(1, false), other = play(1, true, 44100);
console.log(JSON.stringify({ loud: full.rms, quiet: quarter.rms, plain: before.rms, peak: full.peak, broken: full.broken + quarter.broken + other.broken, other: other.rms,
                             patched: full.patched, parts: full.parts, program: full.program }));
