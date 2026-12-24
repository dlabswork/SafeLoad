"""Install the locally built ZIP into a temporary folder, launch it, close it, install again.

usage: python packaged.py <project-copy-dir>   (dist/SafeLoad-Windows-x64.zip must exist)
The launched program gets a temporary LOCALAPPDATA, so the real saved settings are not touched.
Only the process started here is closed or stopped, by its id.
"""
import ctypes, hashlib, json, os, subprocess, sys, tempfile, time
from ctypes import wintypes
from pathlib import Path

copy = Path(sys.argv[1])
root = Path(tempfile.mkdtemp(prefix='safeload-packaged-'))
data = root / 'localappdata'
(data / 'SafeLoad').mkdir(parents=True)
settings = data / 'SafeLoad' / 'settings.json'
settings.write_text('{"keywords": "synthetic, ગુજ"}', encoding='utf-8')
environment = dict(os.environ, LOCALAPPDATA=str(data))
archive = copy / 'dist' / 'SafeLoad-Windows-x64.zip'
target = root / 'installed'


def powershell(command):
    return subprocess.run(['powershell', '-NoProfile', '-Command', command], capture_output=True, text=True,
                          env=environment)


def install():
    result = powershell(f"& ([scriptblock]::Create((Get-Content -LiteralPath '{copy / 'install.ps1'}' -Raw))) "
                        f"-InstallRoot '{target}' -ArchivePath '{archive}' -ChecksumPath '{archive}.sha256' "
                        '-NoLaunch -NoShortcuts')
    print('install exit', result.returncode, result.stderr.strip()[:300])
    return sorted((target / 'versions').rglob('SafeLoad.exe'), key=lambda p: p.stat().st_ctime)


executables = install()
executable = executables[-1]
print('signature', powershell(f"(Get-AuthenticodeSignature -LiteralPath '{executable}').Status").stdout.strip())
print('bundled VERSION', (executable.parent / 'VERSION').read_text().strip())

user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
kernel32.OpenProcess.restype = ctypes.c_void_p


def windows(pid):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(handle)):
            title = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(wintypes.HWND(handle), title, 200)
            found.append((handle, title.value))
        return True

    user32.EnumWindows(each, 0)
    return found


for attempt in ('cold', 'warm'):
    start = time.perf_counter()
    process = subprocess.Popen([str(executable)], env=environment)
    print('started pid', process.pid)
    try:
        shown = []
        while not shown and process.poll() is None and time.perf_counter() - start < 60:
            shown = [w for w in windows(process.pid) if w[1].startswith('SafeLoad')]
            time.sleep(.02)
        print(attempt, 'window after', round(time.perf_counter() - start, 2), 's', [w[1] for w in shown],
              'exit', process.poll())
        if shown:
            time.sleep(1)
            awareness = ctypes.c_int(-1)
            handle = kernel32.OpenProcess(0x1000, False, process.pid)
            ctypes.windll.shcore.GetProcessDpiAwareness(ctypes.c_void_p(handle), ctypes.byref(awareness))
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            print('packaged dpi awareness', awareness.value)
            user32.PostMessageW(wintypes.HWND(shown[0][0]), 0x0010, 0, 0)  # WM_CLOSE to our own window
            print('closed with exit', process.wait(30))
    finally:
        if process.poll() is None:
            process.kill()
            print('stopped our own process', process.pid)
    print('settings after close', json.loads(settings.read_text(encoding='utf-8'))['keywords'])

before = hashlib.sha256(settings.read_bytes()).hexdigest()
print('installed copies after reinstall', len(install()))
print('settings unchanged by update', hashlib.sha256(settings.read_bytes()).hexdigest() == before)
print('root', root)
