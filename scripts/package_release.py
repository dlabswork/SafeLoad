"""Package the Windows bundle, matching source and licenses for public releases."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

parser = argparse.ArgumentParser()
parser.add_argument('--version', help='MAJOR.MINOR.PATCH; default: the latest release tag, else 0.0.0')
args = parser.parse_args()
if not args.version:
    try:
        tag = subprocess.run(['git', 'describe', '--tags', '--abbrev=0', '--match', 'v*'], capture_output=True,
                             text=True, cwd=Path(__file__).resolve().parents[1]).stdout.strip()
    except OSError:
        tag = ''
    args.version = tag.lstrip('v') or '0.0.0'
if not re.fullmatch(r'\d+\.\d+\.\d+', args.version):
    parser.error('Version must use MAJOR.MINOR.PATCH.')
root = Path(__file__).resolve().parents[1]
bundle = root / 'dist' / 'SafeLoad'
if not (bundle / 'SafeLoad.exe').is_file():
    parser.error('Build dist/SafeLoad/SafeLoad.exe before packaging.')
source = bundle / 'Source'
source.mkdir(exist_ok=True)
for name in ('app.py', 'accessibility.py', 'scanner.py', 'office_values.py', 'legacy.py', 'requirements.txt', 'README.md', 'INSTALL.md', 'LICENSE', 'install.ps1',
             'Start SafeLoad.cmd', 'Build Windows App.cmd'):
    shutil.copy2(root / name, source / name)
for name in ('tests', 'scripts', 'assets'):
    shutil.copytree(root / name, source / name, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__'))
for name in ('README.md', 'INSTALL.md', 'LICENSE', 'install.ps1'):
    shutil.copy2(root / name, bundle / name)
(bundle / 'VERSION').write_text(args.version + '\n', encoding='ascii')
packages = Path(sys.prefix) / 'Lib' / 'site-packages'
for info in packages.glob('*.dist-info'):
    for path in info.rglob('*'):
        if path.is_file() and any(word in path.name.lower() for word in ('license', 'copying', 'notice')):
            target = bundle / 'ThirdPartyLicenses' / path.relative_to(packages)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
archive = root / 'dist' / 'SafeLoad-Windows-x64.zip'
with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
    for path in sorted(bundle.rglob('*')):
        if path.is_file():
            z.write(path, path.relative_to(bundle.parent))
checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
archive.with_suffix('.zip.sha256').write_text(checksum + '\n', encoding='ascii')
# The installer and existing download links use the fixed name above; keep a named copy per version too.
final = root / 'out' / 'desktop' / args.version / f'safeload-{args.version}-windows-x64.zip'
final.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(archive, final)
final.with_suffix('.zip.sha256').write_text(checksum + '\n', encoding='ascii')
print(f'{archive} ({archive.stat().st_size / 1048576:.1f} MiB)')
print(f'Versioned copy: {final}')
print(f'SHA-256: {checksum}')
