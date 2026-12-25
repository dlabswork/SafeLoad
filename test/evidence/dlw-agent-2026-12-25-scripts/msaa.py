"""Start a program, read its controls through MSAA from this separate process, then stop it."""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
import uuid
from ctypes import wintypes

user32, oleacc, ole32, oleaut32 = ctypes.windll.user32, ctypes.windll.oleacc, ctypes.windll.ole32, ctypes.windll.oleaut32


class GUID(ctypes.Structure):
    _fields_ = [('bytes', ctypes.c_ubyte * 16)]


class VARIANT(ctypes.Structure):
    _fields_ = [('vt', ctypes.c_ushort), ('reserved', ctypes.c_ushort * 3),
                ('value', ctypes.c_void_p), ('extra', ctypes.c_void_p)]


IACCESSIBLE = GUID((ctypes.c_ubyte * 16)(*uuid.UUID('618736e0-3c3d-11cf-810c-00aa00389b71').bytes_le))
PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def windows_of(pid):
    found = []

    def top(handle, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(handle):
            found.append(handle)
        return True
    user32.EnumWindows(PROC(top), 0)
    return found


def children(handle):
    found = []
    user32.EnumChildWindows(handle, PROC(lambda child, _: found.append(child) or True), 0)
    return found


def read(handle):
    pointer = ctypes.c_void_p()
    if oleacc.AccessibleObjectFromWindow(wintypes.HWND(handle), 0xFFFFFFFC, ctypes.byref(IACCESSIBLE),
                                         ctypes.byref(pointer)):
        return None
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    me = VARIANT(vt=3, value=0)

    def text(index):
        out = ctypes.c_void_p()
        ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, VARIANT, ctypes.c_void_p)(table[index])(
            pointer, me, ctypes.byref(out))
        if not out.value:
            return ''
        value = ctypes.wstring_at(out.value)
        oleaut32.SysFreeString(out)
        return value
    role = VARIANT()
    ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, VARIANT, ctypes.c_void_p)(table[13])(
        pointer, me, ctypes.byref(role))
    return (role.value or 0), text(10), text(11)


ROLES = {0x2B: 'button', 0x2C: 'checkbox', 0x2A: 'edit', 0x29: 'text', 0x3C: 'tab list', 0x21: 'list', 0x30: 'progress'}

if __name__ == '__main__':
    oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    ole32.CoInitialize(None)
    profile = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__)))
    process = subprocess.Popen(sys.argv[1:], env={**os.environ, 'LOCALAPPDATA': profile})
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and process.poll() is None and not windows_of(process.pid):
            time.sleep(.5)
        time.sleep(3)
        if process.poll() is not None:
            sys.exit(f'program exited with {process.returncode}')
        seen = {}
        for top in windows_of(process.pid):
            title = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(top, title, 200)
            print('window:', title.value)
            for handle in children(top):
                result = read(handle)
                if result and result[0] in ROLES:
                    role, name, value = result
                    seen[handle] = 1
                    print(f'  {ROLES[role]:9} name={name!r} value={value[:40]!r}')
        print('described controls:', len(seen))
    finally:
        process.terminate()
        process.wait(10)
