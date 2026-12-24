"""Loading and denied-file states in the window, plus profiling overhead. usage: python denied.py <app-dir>"""
import cProfile, ctypes, os, stat, sys, tempfile, time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import app as module
import scanner

root = Path(tempfile.mkdtemp(prefix='safeload-denied-'))
(root / 'files').mkdir()
locked = root / 'files' / 'r.txt'
locked.write_text('secret', encoding='utf-8')
os.chmod(locked, stat.S_IREAD)
module.messagebox.askyesno = lambda *a, **k: True
window = module.App(settings_path=root / 'settings.json')
window.geometry('+-3000+0')
window.source.set(str(root / 'files'))
window.tabs.select(2)
window.safe_keywords.insert('1.0', 'secret')
window.update()
window.scan_button.invoke()
print('loading:', window.state_text.get(), '| scan button', window.scan_button['state'], '| cancel', window.stop_button['state'])
while window.running:
    window.update()
    time.sleep(.01)
window.update()
print('denied:', window.state_text.get(), '|', window.detail.get('1.0', 'end-1c').split('\n')[2], '|',
      locked.read_text(encoding='utf-8'), sorted(p.name for p in locked.parent.iterdir()))
os.chmod(locked, stat.S_IWRITE)
window.destroy()

corpus = root / 'corpus'
corpus.mkdir()
for i in range(500):
    (corpus / f'{i}.txt').write_bytes(b'ordinary line of synthetic text\n' * 300)


def run(profile):
    times = []
    for _ in range(5):
        start = time.perf_counter()
        if profile:
            cProfile.Profile().runcall(scanner.scan_folder, corpus, scanner.Keywords('secret'))
        else:
            scanner.scan_folder(corpus, scanner.Keywords('secret'))
        times.append(time.perf_counter() - start)
    return sorted(times)[2]


run(False)
plain, profiled = run(False), run(True)
print(f'profiling overhead: median plain {plain:.3f}s profiled {profiled:.3f}s ratio {profiled / plain:.2f}')
memory = ctypes.c_ulonglong()
ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(memory))
print('installed RAM GiB', round(memory.value / 1048576, 1))
