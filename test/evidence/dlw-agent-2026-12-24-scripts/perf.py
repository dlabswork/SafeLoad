"""Timing, retention and on-screen capture checks, synthetic data only.

usage: python perf.py <app-dir> <mode: stall|leak|capture> [capture-dir]
"""
import collections, gc, sys, tempfile, time
from pathlib import Path

here = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
app_dir, mode = sys.argv[1], sys.argv[2]
sys.path.insert(0, app_dir)
sys.stdout.reconfigure(encoding='utf-8')
import app as module
import scanner

root = Path(tempfile.mkdtemp(prefix='safeload-perf-'))


def timed(label, call):
    start = time.perf_counter()
    value = call()
    print(f'{label}: {time.perf_counter() - start:.3f}s', flush=True)
    return value


window = module.App(settings_path=root / 'settings.json')
window.update()

if mode == 'stall':
    window.tabs.select(3)
    window.keywords.insert('1.0', 'secret')
    for lines in (2000, 20000):
        text = 'some words and a secret here\n' * lines
        window.raw_replace(text)
        window.update()
        scan = timed(f'{lines} scan_text', lambda: scanner.scan_text(text, scanner.Keywords('secret')))
        timed(f'{lines} highlight', lambda: (window.raw_highlight(scan.spans), window.update()))
        timed(f'{lines} report', lambda: (window.set_details('\n'.join(window.raw_report(scan, text))), window.update()))
        timed(f'{lines} whole raw_scan', lambda: (window.raw_scan(), window.update()))
        covered = window.raw_text.tag_ranges('hit')
        print('first and last highlight', window.raw_text.get(*covered[:2]), window.raw_text.get(*covered[-2:]),
              len(covered) // 2, flush=True)

elif mode == 'leak':
    source = root / 'leak'
    source.mkdir()
    for i in range(30):
        (source / f'{i}.txt').write_bytes(b'secret\n' * 50)
    window.keywords.insert('1.0', 'secret')
    window.source.set(str(source))

    def cycle(times):
        for _ in range(times):
            window.scan_button.invoke()
            while window.running:
                window.update()
                time.sleep(.01)
            window.update()
        gc.collect()
        return collections.Counter(type(o).__name__ for o in gc.get_objects())

    cycle(5)
    first = cycle(5)
    for label in ('+25', '+50', '+75'):
        later = cycle(25)
        print(label, 'objects', sum(later.values()), 'growth', (later - first).most_common(5), flush=True)

else:
    import ctypes, hashlib
    from ctypes import wintypes
    import pymupdf
    source = here.joinpath('gui.py').read_text(encoding='utf-8')
    scope = {'ctypes': ctypes, 'wintypes': wintypes, 'hashlib': hashlib, 'capture': Path(sys.argv[3]),
             'show': lambda name, value: print(f'{name}: {value}', flush=True)}
    exec(source[source.index('def png('):source.index("\n\nsettings = root")], scope)
    window.geometry('974x668+40+40')
    window.lift()
    time.sleep(.5)
    window.update()
    scope['png'](window, 'initial')
    window.tabs.select(3)
    window.keywords.insert('1.0', 'secret')
    window.raw_replace('first line\nsecret line')
    window.raw_scan()
    time.sleep(.5)
    scope['png'](window, 'raw-scan')
    print('screen', window.winfo_screenwidth(), window.winfo_screenheight(), 'scaling', window.tk.call('tk', 'scaling'))

window.destroy()
