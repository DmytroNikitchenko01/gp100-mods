/* The tab player's page. It draws and plays; what to play and what the player did is decided in Python (app/tabs_page.py).
   Python calls the functions of `tab`; the page tells what happens through bridge.event(kind, json). */
'use strict';
let bridge = null, api = null, track = 0, targets = {}, marks = [], section = null, wanted = null, resting = 0;
const tell = (kind, data) => bridge.event(kind, JSON.stringify(data === undefined ? null : data));

/* The output is open only while a tab plays: for the pedal an open one is USB audio even if it is silent, and it switches effects off for it. */
const output = {
    get context() { return api.player && api.player.output && api.player.output.context; },
    wake() { clearTimeout(resting); const c = output.context; if (c && c.state === 'suspended') c.resume(); },
    rest() {
        clearTimeout(resting);
        resting = setTimeout(() => {
            const c = output.context;
            if (!c || api.playerState === 1) return;
            c.onstatechange = () => { if (c.state === 'running' && api.playerState !== 1) output.rest(); };      // alphaTab opens it at a click, too
            if (c.state === 'running') c.suspend();
        }, 500);
    },
};

const tab = {
    start(colors, font64, band64) {
        api = new alphaTab.AlphaTabApi(document.getElementById('tab'), {
            core: { fontDirectory: null, smuflFontSources: { woff2: 'Bravura.woff2' }, includeNoteBounds: true, useWorkers: false },
            display: { layoutMode: alphaTab.LayoutMode.Page, staveProfile: alphaTab.StaveProfile.ScoreTab, scale: .95, resources: tab.resources(colors) },
            player: { playerMode: alphaTab.PlayerMode.EnabledSynthesizer, scrollElement: '#scroll', scrollOffsetY: -30, enableUserInteraction: true },
        });
        tab.css(colors);
        api.error.on(e => tell('error', String(e && e.message || e)));
        api.scoreLoaded.on(score => { track = 0; tab.voices(score); tell('loaded', tab.about(score)); });
        api.soundFontLoaded.on(() => { output.rest(); tell('sound', null); });
        api.playerReady.on(() => { output.rest(); tell('ready', { bars: api.tickCache ? api.tickCache.masterBars.length : 0 }); });
        api.playerStateChanged.on(e => {
            if (e.state === 1) output.wake(); else output.rest();
            tell('state', { playing: e.state === 1, stopped: !!e.stopped });
        });
        api.playerFinished.on(() => tell('finished', null));
        api.playerPositionChanged.on(e => tell('position', { tick: e.currentTick, seek: !!e.isSeek }));
        api.playbackRangeChanged.on(e => tab.rangeChanged(e.playbackRange));
        api.renderFinished.on(() => setTimeout(tab.drawMarks, 0));
        api.loadSoundFont(tab.bytes(font64), false);
        api.loadSoundFont(tab.bytes(band64), true);
    },
    resources: c => ({ mainGlyphColor: c.text, secondaryGlyphColor: c.muted, staffLineColor: c.line, barSeparatorColor: c.line,
                       barNumberColor: c.accent, scoreInfoColor: c.text }),
    css(c) { for (const [k, v] of Object.entries({ bg: c.bg, accent: c.accent, off: c.line })) document.documentElement.style.setProperty('--' + k, v); },
    colors(c) {
        tab.css(c);
        for (const [k, v] of Object.entries(tab.resources(c))) api.settings.display.resources[k] = alphaTab.model.Color.fromJson(v);
        api.updateSettings();
        if (api.score) api.render();
    },
    bytes: b64 => Uint8Array.from(atob(b64), c => c.charCodeAt(0)),
    font(b64, band64) { api.stop(); if (!api.loadSoundFont(tab.bytes(b64), false)) tell('error', 'sound'); else api.loadSoundFont(tab.bytes(band64), true); },
    load(b64) { targets = {}; marks = []; section = null; api.stop(); if (!api.load(tab.bytes(b64), [0])) tell('error', 'format'); },
    /* A sung line comes as a bassoon or an oboe in many files. A soft electric piano shows the melody without getting in the way. */
    voices(s) {
        const PIANO = 4;
        for (const t of s.tracks) if (/vocal|voice|sing|вокал|голос/i.test(t.name) && !t.staves[0].isPercussion) {
            t.playbackInfo.program = PIANO;
            t.playbackInfo.volume = Math.round(t.playbackInfo.volume * .8);
            for (const f of t.staves) for (const b of f.bars) for (const v of b.voices) for (const x of v.beats) for (const a of x.automations)
                if (a.type === alphaTab.model.AutomationType.Instrument) a.value = PIANO;
        }
    },
    about: s => ({ title: s.title, artist: s.artist, tempo: s.tempo, bars: s.masterBars.length, tracks: s.tracks.map(t => {
        const staff = t.staves[0];
        return { name: t.name, percussion: staff.isPercussion, program: t.playbackInfo.program, tuning: staff.isPercussion ? [] : [...staff.tuning].reverse(), capo: staff.capo };
    }) }),
    showTrack(i) { track = i; marks = []; api.renderTracks([api.score.tracks[i]]); },
    look(o) {
        const d = api.settings.display;
        d.staveProfile = alphaTab.StaveProfile[o.profile]; d.scale = o.scale; d.layoutMode = o.line ? alphaTab.LayoutMode.Horizontal : alphaTab.LayoutMode.Page;
        document.getElementById('scroll').classList.toggle('line', !!o.line);
        api.updateSettings();
        if (api.score) api.render();
    },
    mixer(i, mute, solo, volume) {
        const t = [api.score.tracks[i]];
        api.changeTrackMute(t, mute); api.changeTrackSolo(t, solo); api.changeTrackVolume(t, volume);
    },
    options(o) {
        if ('speed' in o) api.playbackSpeed = o.speed;
        if ('metronome' in o) api.metronomeVolume = o.metronome;
        if ('countIn' in o) api.countInVolume = o.countIn;
        if ('volume' in o) api.masterVolume = o.volume;
        if ('loop' in o) api.isLooping = o.loop;
    },
    /* bars are counted as they are played: a repeated bar is there twice */
    range(first, last) {
        const bars = api.tickCache.masterBars;
        wanted = first === null ? null : { startTick: bars[first].start, endTick: bars[last].end };
        api.playbackRange = wanted;
        api.tickPosition = wanted ? wanted.startTick : 0;
    },
    rangeChanged(r) {
        if (!r) { tell('range', null); return; }
        if (wanted && r.startTick === wanted.startTick && r.endTick === wanted.endTick) return;
        const bars = api.tickCache.masterBars, at = t => Math.max(0, bars.findIndex(b => t >= b.start && t < b.end));
        tell('range', { first: at(r.startTick), last: at(Math.max(r.startTick, r.endTick - 1)) });
    },
    seek(n) { api.tickPosition = api.tickCache.masterBars[n].start; if (!api.isReadyForPlayback) return; api.scrollToCursor(); },
    /* Where it sounds (Windows): the output with this in its name, '' = the one chosen in the system's settings. The browser's own entries
       "default" and "communications" have the name of the same output, but go elsewhere when the system's choice changes.
       Not with api.setOutputDevice: it opens one more output each time, to see if it can, and never closes it. */
    async output(name) {
        const all = name ? await navigator.mediaDevices.enumerateDevices() : [];
        const found = all.find(d => d.kind === 'audiooutput' && d.label.includes(name) && !['default', 'communications'].includes(d.deviceId));
        try { await output.context.setSinkId(found ? found.deviceId : ''); } catch (e) { console.warn('output', String(e)); }
    },
    play() { api.play(); }, pause() { api.pause(); }, stop() { api.stop(); },
    from(first) { api.tickPosition = first === null ? 0 : api.tickCache.masterBars[first].start; api.play(); },

    /* What the chosen track has to play, in ticks, with the bars as they are played, and the tempo that turns ticks into seconds. */
    targets() {
        const out = [], tempo = [], bars = api.tickCache.masterBars;
        targets = {};
        bars.forEach((b, n) => {
            for (const c of b.tempoChanges) tempo.push([c.tick, c.tempo]);
            for (const staff of api.score.tracks[track].staves) {
                if (staff.isPercussion) continue;
                const bar = staff.bars[b.masterBar.index];
                for (const voice of bar ? bar.voices : []) for (const beat of voice.beats) {
                    if (beat.isRest || beat.graceType !== 0) continue;
                    const notes = beat.notes.filter(x => !x.isTieDestination);
                    if (!notes.length) continue;
                    const one = notes[0], id = out.length;
                    let length = beat.playbackDuration;
                    for (let t = one.tieDestination; t && t !== one; t = t.tieDestination) length += t.beat.playbackDuration;
                    targets[id] = beat;
                    out.push({ id, bar: n, tick: b.start + beat.playbackStart, length, pitches: notes.map(x => x.realValue),
                               places: notes.map(x => x.isStringed ? [x.string - 1, x.fret] : null), dead: notes.every(x => x.isDead),
                               slur: notes.length === 1 && !!(one.hammerPullOrigin || one.slideOrigin),
                               bend: notes.length === 1 && one.hasBend && one.maxBendPoint ? one.maxBendPoint.value / 2 : 0 });
                }
            }
        });
        return JSON.stringify({ targets: out, tempo, bars: bars.map(b => [b.start, b.end, b.masterBar.index]),
                                sections: bars.flatMap((b, n) => b.masterBar.section ? [[n, b.masterBar.section.text || b.masterBar.section.marker || '']] : []) });
    },

    /* marks: coloured boxes on the notes. verdicts = [{id, color, ink, sign, bad: [string...]}] */
    clearMarks() { marks = []; tab.drawMarks(); },
    addMarks(list) { marks = marks.filter(m => !list.some(n => n.id === m.id)).concat(list); tab.drawMarks(); },
    drawMarks() {
        const surface = document.querySelector('.at-surface');
        document.querySelectorAll('.mark').forEach(m => m.remove());
        if (!surface || !api.boundsLookup) return;
        const parts = document.createDocumentFragment(), seen = new Set();
        for (const m of [...marks].reverse()) {                        // the last time a repeated bar was played is on top
            const beat = targets[m.id];
            if (!beat || seen.has(beat.id)) continue;
            seen.add(beat.id);
            for (const bounds of api.boundsLookup.findBeats(beat) || []) for (const n of bounds.notes || []) {
                const r = n.noteHeadBounds, box = document.createElement('div');
                if (n.note.isTieDestination) continue;
                box.className = 'mark';
                box.style.cssText = `left:${r.x - 2}px;top:${r.y - 1}px;width:${r.w + 4}px;height:${r.h + 2}px;border:2px solid ${m.color};background:${m.color}44`;
                parts.append(box);
            }
            const b = api.boundsLookup.findBeat(beat);
            if (m.sign && b) {
                const s = document.createElement('div'), r = b.barBounds.masterBarBounds.visualBounds;
                s.className = 'mark';
                s.textContent = m.sign;
                s.style.cssText = `left:${b.onNotesX - 7}px;top:${r.y + r.h + 1}px;width:14px;height:14px;color:${m.color}`;
                parts.append(s);
            }
        }
        surface.append(parts);
    },
    showBar(n) { api.tickPosition = api.tickCache.masterBars[n].start; api.scrollToCursor(); },
};
new QWebChannel(qt.webChannelTransport, channel => { bridge = channel.objects.bridge; tell('page', null); });
