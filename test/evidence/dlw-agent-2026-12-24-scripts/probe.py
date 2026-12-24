"""Fault and defect probes. Runs only on synthetic files in a fresh temporary directory.

usage: python probe.py <project-copy-dir>
"""
import hashlib, io, json, os, stat, subprocess, sys, tempfile, threading, time, zipfile
from pathlib import Path

sys.path.insert(0, sys.argv[1])
sys.stdout.reconfigure(encoding='utf-8')
import scanner
from scanner import Keywords, Plan, make_safe_folder, scan_folder

root = Path(tempfile.mkdtemp(prefix='safeload-probe-'))


def folder(name):
    path = root / name
    path.mkdir()
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def show(name, value):
    print(f'{name}: {value}')


# A. CR-only line endings + line removal
d = folder('cr')
(d / 'a.txt').write_bytes(b'keep1\rsecret\rkeep2\r')
make_safe_folder(d, Plan(clean_text='secret'))
show('A cr-only result', (d / 'a.txt').read_bytes())
for label, data in [('lf', b'keep1\nsecret\nkeep2\n'), ('crlf', b'keep1\r\nsecret\r\nkeep2\r\n'),
                    ('crlf-last', b'keep1\r\nsecret'), ('lf-last', b'keep1\nsecret'), ('lf-first', b'secret\nkeep')]:
    (d / 'a.txt').write_bytes(data)
    make_safe_folder(d, Plan(clean_text='secret'))
    show('A ' + label, (d / 'a.txt').read_bytes())

# B. read-only file
d = folder('readonly')
(d / 'r.txt').write_text('secret\n', encoding='utf-8')
os.chmod(d / 'r.txt', stat.S_IREAD)
report = make_safe_folder(d, Plan(reverse_text='secret'))
show('B status', (report.files[0].status, report.files[0].issues))
show('B folder after', sorted(p.name[:10] for p in d.iterdir()))
show('B original', (d / 'r.txt').read_text(encoding='utf-8').strip())
for p in d.iterdir():
    os.chmod(p, stat.S_IWRITE)

# C. internal Office relationship targets
d = folder('rels')
with zipfile.ZipFile(d / 'x.docx', 'w') as z:
    z.writestr('[Content_Types].xml', '<Types xmlns="urn:t"><Override PartName="/word/document.xml"/></Types>')
    z.writestr('_rels/.rels', '<Relationships xmlns="urn:r"><Relationship Id="rId1" Type="urn:main" '
               'Target="word/document.xml"/><Relationship Id="rId2" Type="urn:link" TargetMode="External" '
               'Target="https://example.test/document"/></Relationships>')
    z.writestr('word/document.xml', '<w:document xmlns:w="urn:w"><w:body><w:p><w:r><w:t>a document</w:t></w:r></w:p>'
               '</w:body></w:document>')
report = make_safe_folder(d, Plan(reverse_text='document'))
with zipfile.ZipFile(d / 'x.docx') as z:
    show('C rels', z.read('_rels/.rels').decode())
    show('C parts', z.namelist())
show('C status', report.files[0].status)

# D. line numbering cost with many matches
keys = Keywords('secret')
for lines in (5000, 20000, 40000):
    data = ('x' * 40 + ' secret\n') * lines
    start = time.perf_counter()
    scanner.inspect_file(data.encode(), Path('a.log'), keys)
    t1 = time.perf_counter() - start
    start = time.perf_counter()
    scanner.scan_text(data, keys)
    show(f'D {lines} matches, {len(data) / 1e6:.1f} MB', f'file {t1:.2f}s text {time.perf_counter() - start:.2f}s')

# E. fault paths: corrupt, truncated, encrypted and binary inputs stay byte identical
d = folder('corrupt')
(d / 'bad.docx').write_bytes(b'PK\x03\x04 truncated')
(d / 'bad.pdf').write_bytes(b'%PDF-1.7 truncated')
(d / 'bad.doc').write_bytes(b'\xd0\xcf\x11\xe0 short')
(d / 'bin.txt').write_bytes(b'secret\x00\x01')
(d / 'bad.xlsx').write_bytes(b'')
before = {p.name: digest(p) for p in d.iterdir()}
report = make_safe_folder(d, Plan('secret', 'other'))
show('E statuses', {f.path: f.status for f in report.files})
show('E unchanged', before == {p.name: digest(p) for p in d.iterdir()})
scan = scan_folder(d, keys)
show('E scan', ({f.path: f.status for f in scan.files}, scan.safe))

# F. interrupted write: failure of the final replace and of the data write keeps the original
d = folder('interrupt')
(d / 'a.txt').write_text('secret', encoding='utf-8')
real_replace, real_fdopen = os.replace, os.fdopen


def full(*_a, **_k):
    raise OSError(28, 'No space left on device')


for label, attribute in [('replace', 'replace'), ('write', 'fdopen')]:
    setattr(scanner.os, attribute, full)
    report = make_safe_folder(d, Plan('secret'))
    scanner.os.replace, scanner.os.fdopen = real_replace, real_fdopen
    show(f'F {label}', (report.files[0].status, (d / 'a.txt').read_text(), len(list(d.iterdir()))))

# F2. process killed between temporary write and replace
code = ('import os,sys; sys.path.insert(0, sys.argv[1]); import scanner; '
        'scanner.os.replace=lambda *a: os._exit(9); '
        'scanner.make_safe_folder(sys.argv[2], scanner.Plan("secret"))')
result = subprocess.run([sys.executable, '-c', code, sys.argv[1], str(d)])
show('F2 killed exit, original, names', (result.returncode, (d / 'a.txt').read_text(),
                                         sorted(p.name[:10] for p in d.iterdir())))

# G. cancel stops before the next file
d = folder('cancel')
for i in range(20):
    (d / f'{i:02}.txt').write_text('secret', encoding='utf-8')
cancel = threading.Event()
report = make_safe_folder(d, Plan('secret'), cancel, lambda n, p: cancel.set() if n == 3 else None)
show('G cancelled, processed, untouched', (report.cancelled, len(report.files),
                                           sum(p.read_text() == 'secret' for p in d.iterdir())))

# H. junction is not followed
d = folder('junction')
outside = folder('outside')
(outside / 'o.txt').write_text('secret', encoding='utf-8')
subprocess.run(['cmd', '/c', 'mklink', '/J', str(d / 'link'), str(outside)], capture_output=True)
report = make_safe_folder(d, Plan('secret'))
show('H junction', (len(report.files), report.issues[0][:40], (outside / 'o.txt').read_text()))
os.rmdir(d / 'link')

# I. encodings survive a rewrite
d = folder('enc')
for enc in ('utf-8-sig', 'utf-16', 'utf-32'):
    (d / 'a.txt').write_bytes('héllo secret ગુજ'.encode(enc))
    make_safe_folder(d, Plan('secret'))
    show('I ' + enc, (d / 'a.txt').read_bytes() == 'héllo terces ગુજ'.encode(enc))

# J. alternate data streams across a rewrite
d = folder('ads')
(d / 'a.txt').write_text('secret', encoding='utf-8')
Path(str(d / 'a.txt') + ':Zone.Identifier').write_text('[ZoneTransfer]\nZoneId=3\n')
report = make_safe_folder(d, Plan('secret'))
show('J status, issues, streams after', (report.files[0].status, report.files[0].issues,
                                         scanner.alternate_streams(d / 'a.txt')))
print('root', root)
