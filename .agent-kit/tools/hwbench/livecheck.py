"""livecheck.py [FAMILY:INDEX ...]: does the firmware on the pedal have the effects it should, and do our own ones run?

The arguments are the effects left out of the installed file. Loads every effect of audio/effects/extra, and every missing one, alone into the pedal's
working copy and prints its load and errors. Stores nothing; the stored preset is recalled at the end. Close the app first."""
import sys,time
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[3] / 'src'))
from gp100mods import pedal, bundle
from gp100mods.editor import protocol as P, model
gone={tuple(map(int,a.split(':'))) for a in sys.argv[1:]}
u=pedal.updater(); cat=model.catalog()
with u.Midi(u.discover()[0]) as m:
    c=P.Client(P.MidiTransport(u,m)); print('hello',c.hello()); st=c.status(); print('status',st)
    if st['modified']: sys.exit('the working copy has unsaved changes: nothing touched')
    names=c.names(); print('presets',len(names),names[:4])
    have=c.effects(); every={tuple(map(int,k.split(':'))) for k in bundle.latest(bundle.load_manifest()).effect_map().effects}
    print('effects on the pedal',len(have),'in the map',len(every),'missing of the map',sorted(every-have)[:60])
    print('as chosen:',every-have==gone)
    try:
        bad=[]
        tests=[k for k in sorted(every) if k in {(0,i) for i in range(23,31)}|{(1,i) for i in range(20,26)}|{(6,i) for i in range(29,36)}|{(7,i) for i in range(13,18)}|{(8,i) for i in range(10,15)}]
        tests=[k for k in tests if k not in gone]
        for f,a in tests+sorted(gone):
            c.new_patch()
            try: c.insert_block(0,f,a); r='in'
            except P.PedalError as e: r=f'refused ({e})'
            c.diagnostics(True); time.sleep(.25); d=c.diagnostics()
            line=f"{f}:{a} {r} blocks {c.status()['blocks']} cpu {d['cpu_last']}/{d['cpu_peak']} late {d['late_tx_blocks']} over {d['over_budget_blocks']} fault {d['fault']} errors {d['audio_errors']}"
            print(line)
            if r!='in' and (f,a) not in gone: bad.append((f,a))
        print('tried',len(tests)+len(gone),'bad',bad,'last',line)
    finally:
        c.recall(st['position']); time.sleep(.5); print('after',c.status(),c.names()==names)
