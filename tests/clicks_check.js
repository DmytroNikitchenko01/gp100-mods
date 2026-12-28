// The tab player without a browser: the largest step in the sound at a mute, a new volume, a jump and a stop. Prints JSON. Used by test_clicks.py.
'use strict';
const fs = require('fs'), vm = require('vm'), path = require('path');
const dir = path.join(process.argv[2] || path.join(__dirname, '..', 'src', 'gp100mods', 'data', 'alphatab')) + path.sep;
const read = name => fs.readFileSync(dir + name, 'utf8');
const load = code => vm.runInThisContext('(function () { var module, exports, define;' + code + '\n}).call(globalThis)');
load(read('alphaTab.min.js'));
load(read('band.js'));
const at = globalThis.alphaTab, RATE = 44100;
const event = () => { const all = []; return { on: f => { all.push(f); return () => {}; }, off() {}, trigger: x => all.forEach(f => f(x)) }; };
/* an ocarina is almost a sine: it hides nothing */
const SONG = '\\title "x" . \\track "t" \\staff{tabs} \\tuning (E4 B3 G3 D3 A2 E2) \\instrument 79 \\tempo 120 .\n0.6.1 | 0.6.1 | 1.6.1 | 1.6.1 | 0.6.1 | 0.6.1';

function play(act) {
    const settings = new at.Settings(), score = at.importer.ScoreLoader.loadAlphaTex(SONG, settings), blocks = [], none = () => {};
    const output = { sampleRate: RATE, ready: event(), samplesPlayed: event(), sampleRequest: event(), open() { this.ready.trigger(); }, play: none, pause: none,
                     destroy: none, activate: none, resetSamples: none, addSamples: x => blocks.push(new Float32Array(x)) };
    const synth = new at.synth.AlphaSynth(output, 500), midi = new at.midi.MidiFile();
    synth.loadSoundFont(new Uint8Array(fs.readFileSync(dir + 'GeneralUser-GS.sf3')), false);
    new at.midi.MidiFileGenerator(score, settings, new at.midi.AlphaSynthMidiFileHandler(midi)).generate();
    synth.loadMidiFile(midi);
    synth.play();
    for (let i = 0; i < 60; i++) { if (i === 25) act(synth); output.sampleRequest.trigger(); }
    const x = [];
    for (const b of blocks) for (let i = 0; i < b.length; i += 2) x.push(b[i]);
    return x;
}
const step = x => { let most = 0; for (let i = 1; i < x.length; i++) most = Math.max(most, Math.abs(x[i] - x[i - 1])); return most; };
const channels = f => synth => { for (const c of [0, 1]) f(synth, c); };
const steady = play(() => {}), out = { notes: step(steady), mute: step(play(channels((s, c) => s.setChannelMute(c, true)))),
    track: step(play(channels((s, c) => s.setChannelVolume(c, .2)))), volume: step(play(s => { s.masterVolume = .1; })), loud: Math.max(...steady) };

/* the audio worklet: soft.js around a player that reads a queue, as alphaTab's does */
const scope = { registered: null, Float32Array, Math };
if (fs.existsSync(dir + 'soft.js')) {
    vm.createContext(scope);
    vm.runInContext('class AudioWorkletGlobalScope {}; Object.setPrototypeOf(globalThis, AudioWorkletGlobalScope.prototype); globalThis.AudioWorkletGlobalScope = AudioWorkletGlobalScope;' +
                    'globalThis.registerProcessor = (name, c) => { globalThis.registered = c; };' + read('soft.js'), scope);
} else scope.registerProcessor = (name, c) => { scope.registered = c; };
class Queue {
    constructor() { this.port = { heard: [], addEventListener(_, f) { this.heard.push(f); } }; this.queue = []; this.port.addEventListener('', e => {
        if (e.data.cmd.endsWith('addSamples')) this.queue.push(...e.data.samples); else if (e.data.cmd.endsWith('resetSamples')) this.queue = []; }); }
    process(_, [o]) { for (let i = 0; i < o[0].length; i++) for (const s of o) s[i] = this.queue.length ? this.queue.shift() : 0; return true; }
}
scope.registerProcessor('alphatab', Queue);
function worklet(act) {
    const p = new scope.registered(), tell = (cmd, samples) => p.port.heard.forEach(f => f({ data: { cmd: 'alphaSynth.output.' + cmd, samples } })), x = [];
    let place = 137;
    const more = n => { const s = []; for (let i = 0; i < n; i++, place++) { const v = .5 * Math.sin(2 * Math.PI * 82.4 * place / RATE); s.push(v, v); } tell('addSamples', s); };
    more(5000);
    for (let i = 0; i < 80; i++) {
        if (i === 20) act(tell, more, () => { place += 3333; });
        const o = [new Float32Array(128), new Float32Array(128)];
        p.process([], [o]);
        x.push(...o[0]);
    }
    return x;
}
const soft = { start: worklet((_, more) => more(9000)), seek: worklet((tell, more, jump) => { tell('resetSamples'); jump(); more(9000); }),
    late: worklet(() => {}), stop: worklet(tell => { tell('stop'); if (!fs.existsSync(dir + 'soft.js')) tell('resetSamples'); }) };
for (const [k, x] of Object.entries(soft)) out['worklet ' + k] = step(x);
out.untouched = soft.start.slice(600, 9000).every((v, i) => Math.abs(v - .5 * Math.sin(2 * Math.PI * 82.4 * (i + 737) / RATE)) < 1e-6);
out.silent = soft.stop.slice(-1000).every(v => v === 0);
console.log(JSON.stringify(out));
