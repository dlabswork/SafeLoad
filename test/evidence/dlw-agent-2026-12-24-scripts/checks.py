"""Security, fault, compatibility and timing checks on synthetic data. usage: python checks.py <app-dir> <prior-release-dir>"""
import cProfile, hashlib, io, json, os, platform, pstats, statistics, subprocess, sys, tempfile, time, tracemalloc, zipfile
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
sys.stdout.reconfigure(encoding='utf-8')
import scanner
from scanner import Keywords, Plan, make_safe_folder, scan_folder

root = Path(tempfile.mkdtemp(prefix='safeload-checks-'))


def folder(name):
    (root / name).mkdir()
    return root / name


# XML entity and oversized package
d = folder('xml')
(root / 'private.txt').write_text('secret', encoding='utf-8')
with zipfile.ZipFile(d / 'xxe.docx', 'w') as z:
    z.writestr('word/document.xml', f'<!DOCTYPE d [<!ENTITY e SYSTEM "{(root / "private.txt").as_uri()}">]><d><p><t>&e;</t></p></d>')
with zipfile.ZipFile(d / 'big.docx', 'w', zipfile.ZIP_DEFLATED) as z:
    with z.open('word/document.xml', 'w', force_zip64=True) as stream:
        for _ in range(260):
            stream.write(bytes(1024 * 1024))
before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.iterdir())]
print('scan entity/oversize', [(f.path, f.status, f.issues[-1][:60], len(f.found)) for f in scan_folder(d, Keywords('secret')).files])
print('makesafe entity/oversize', [(f.path, f.status) for f in make_safe_folder(d, Plan('secret')).files],
      'unchanged', before == [hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.iterdir())])

# low memory, change during processing, failing write
d = folder('faults')
(d / 'a.txt').write_text('secret', encoding='utf-8')
with patch.object(Path, 'read_bytes', side_effect=MemoryError):
    r = make_safe_folder(d, Plan('secret')).files[0]
print('low memory', r.status, (d / 'a.txt').read_text(), len(list(d.iterdir())))
real = scanner.safe_text


def changes_meanwhile(data, plan):
    (d / 'a.txt').write_text('secret edited by someone else', encoding='utf-8')
    return real(data, plan)


with patch('scanner.safe_text', changes_meanwhile):
    r = make_safe_folder(d, Plan('secret')).files[0]
print('changed during run', r.status, r.issues[0][:60], '|', (d / 'a.txt').read_text())
real_fdopen = os.fdopen


class Full:
    def __init__(self, handle, *_):
        self.stream = real_fdopen(handle, 'wb')

    def __enter__(self):
        return self

    def write(self, _):
        raise OSError(28, 'No space left on device')

    def __exit__(self, *_):
        self.stream.close()


with patch('scanner.os.fdopen', Full):
    r = make_safe_folder(d, Plan('secret')).files[0]
print('disk full', r.status, (d / 'a.txt').read_text()[:6], 'entries', len(list(d.iterdir())))

# settings across the prior release, both directions
code = ('import sys; sys.dont_write_bytecode=True; sys.path.insert(0, sys.argv[1]); from app import App; '
        'a=App(settings_path=sys.argv[2]); a.update(); '
        'sys.argv[3]=="write" and (a.keywords.insert("1.0", sys.argv[4]), a.save_settings()); '
        'sys.stdout.buffer.write(a.keywords.get("1.0","end-1c").encode()); a.destroy()')
for writer, reader, label in [(sys.argv[2], sys.argv[1], 'upgrade'), (sys.argv[1], sys.argv[2], 'rollback')]:
    path = str(root / f'{label}.json')
    subprocess.run([sys.executable, '-c', code, writer, path, 'write', 'alpha, beta'], capture_output=True)
    out = subprocess.run([sys.executable, '-c', code, reader, path, 'read'], capture_output=True)
    print(label, 'settings read back:', out.stdout.decode(), 'exit', out.returncode)


# timings
def samples(label, call, count=10):
    values = []
    for _ in range(count):
        start = time.perf_counter()
        call()
        values.append(time.perf_counter() - start)
    ordered = sorted(values)
    print(f'{label}: n={count} median {statistics.median(values):.3f}s p90 {ordered[int(count * .9) - 1]:.3f}s '
          f'max {ordered[-1]:.3f}s stdev {statistics.stdev(values):.3f}s first {values[0]:.3f}s')


d = folder('corpus')
for i in range(500):
    (d / f'{i:03}.txt').write_bytes((b'ordinary line of synthetic text\n' * 300) + (b'secret\n' if i % 10 == 0 else b''))
print('host', platform.platform(), platform.machine(), platform.python_version(), 'cpus', os.cpu_count())
start_code = ('import sys; sys.dont_write_bytecode=True; sys.path.insert(0, sys.argv[1]); from app import App; '
              'a=App(settings_path=sys.argv[2]); a.update(); a.destroy()')
samples('process start to first window', lambda: subprocess.run(
    [sys.executable, '-c', start_code, sys.argv[1], str(root / 'start.json')], check=True, capture_output=True))
samples('scan 500 files / 4.8 MB', lambda: scan_folder(d, Keywords('secret')))
tracemalloc.start()
scan_folder(d, Keywords('secret'))
print('scan peak traced MiB', round(tracemalloc.get_traced_memory()[1] / 1048576, 1))
tracemalloc.stop()
large = folder('large')
(large / 'l.log').write_bytes(b'ordinary line of synthetic text\n' * 700000)
samples('one 21 MB file (not cancellable mid-file)', lambda: scan_folder(large, Keywords('secret')), 3)
profile = cProfile.Profile()
profile.runcall(scan_folder, d, Keywords('secret'))
text = io.StringIO()
pstats.Stats(profile, stream=text).strip_dirs().sort_stats('tottime').print_stats(6)
print(text.getvalue().split('Ordered by:')[1][:900])
