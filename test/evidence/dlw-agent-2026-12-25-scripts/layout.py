"""Layout and Tab order at a given text size on a simulated 1024x768 screen.

Run from the repository root: python layout.py <capture folder> <factor> [dark], one factor per process
(Tk text scaling is shared by every window in a process)."""
import ctypes, sys, hashlib
from ctypes import wintypes
from pathlib import Path
sys.path.insert(0, '.')
import app
from scanner import FileResult, Hit, Report
capture = Path(sys.argv[1])
app.prefers_dark = lambda: "dark" in sys.argv
def show(*a): pass
def png(window, name):
    """PrintWindow captures only this window, so nothing else on the desktop is recorded."""
    import pymupdf
    window.update()
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    for function in (user32.GetAncestor, user32.GetDC, gdi32.CreateCompatibleDC,
                     gdi32.CreateCompatibleBitmap, gdi32.SelectObject):
        function.restype = ctypes.c_void_p
    handle = user32.GetAncestor(ctypes.c_void_p(window.winfo_id()), 2)
    rect = wintypes.RECT()
    user32.GetClientRect(ctypes.c_void_p(handle), ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(ctypes.c_void_p(screen))
    bitmap = gdi32.CreateCompatibleBitmap(ctypes.c_void_p(screen), w, h)
    gdi32.SelectObject(ctypes.c_void_p(memory), ctypes.c_void_p(bitmap))
    user32.PrintWindow(ctypes.c_void_p(handle), ctypes.c_void_p(memory), 1 | 2)

    class Header(ctypes.Structure):
        _fields_ = [(n, t) for n, t in zip(
            'size width height planes bits compression image x y used important'.split(),
            [wintypes.DWORD, wintypes.LONG, wintypes.LONG, wintypes.WORD, wintypes.WORD] + [wintypes.DWORD] * 6)]

    header = Header(40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(ctypes.c_void_p(memory), ctypes.c_void_p(bitmap), 0, h, pixels, ctypes.byref(header), 0)
    rgb = bytearray(w * h * 3)
    raw = pixels.raw
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
    image = pymupdf.Pixmap(pymupdf.csRGB, w, h, bytes(rgb), False)
    if capture:
        capture.mkdir(parents=True, exist_ok=True)
        image.save(capture / f'{name}.png')
    show(f'capture {name}', f'{w}x{h} sha256 {hashlib.sha256(bytes(rgb)).hexdigest()[:16]}')

FOCUSABLE = ('TButton', 'TCheckbutton', 'TEntry', 'Text', 'Treeview', 'TNotebook')

def walk(w):
    for c in w.winfo_children():
        yield c
        yield from walk(c)

app.App.winfo_screenwidth = lambda self: 1024
app.App.winfo_screenheight = lambda self: 768
for factor in (float(sys.argv[2]),):
    app.text_scale = lambda factor=factor: factor
    r = app.App(settings_path='tmp/probe.json')
    def settle():
        for _ in range(4):
            r.update(); r.scroller.fit(); r.update()
    settle()
    r.finish('done', Report('C:/example', 'now', files=[FileResult(f'f{i}.txt', 'Failed', [Hit(1, 'Line 1', 1, 'git')], []) for i in range(30)]))
    s = r.scroller
    for tab in range(4):
        r.tabs.select(tab); settle()
        width, view, total = s.canvas.winfo_width(), s.canvas.winfo_height(), s.body.winfo_height()
        clipped, squeezed = [], []
        for w in walk(s.body):
            if not w.winfo_ismapped(): continue
            x = w.winfo_rootx() - s.body.winfo_rootx()
            if x + w.winfo_width() > width + 1: clipped.append(str(w))
            if w.winfo_width() + 2 < w.winfo_reqwidth() and w.winfo_class() in ('TButton', 'TCheckbutton', 'TLabel', 'TNotebook'):
                squeezed.append((w.winfo_class(), str(w.cget('text') if 'text' in w.keys() else ''), w.winfo_width(), w.winfo_reqwidth()))
        # keyboard: walk the Tab order, every focused control must end up in view
        r.focus_force(); r.source_entry.focus_set(); settle()
        seen, unseen = [], []
        w = r.focus_get()
        for _ in range(40):
            if w is None or w in seen: break
            seen.append(w)
            s.reveal(); r.update()
            top = w.winfo_rooty() - s.canvas.winfo_rooty()
            if top < -1 or top + min(w.winfo_height(), view) > view + 1: unseen.append((str(w), top, w.winfo_height()))
            w = w.tk_focusNext(); w.focus_set(); r.update()
        reachable = {x for x in walk(s.body) if x.winfo_ismapped() and x.winfo_class() in FOCUSABLE
                     and str(x.cget('state') if 'state' in x.keys() else '') != 'disabled'}
        missed = [str(x) for x in reachable - set(seen)]
        print(f'{factor} tab{tab+1} view={view} total={total} scroll={s.overflowing()} clipped={clipped} squeezed={squeezed} order={len(seen)} missed={missed} offscreen={unseen}')
        s.canvas.yview_moveto(0)
    r.tabs.select(0); settle()
    png(r, f'{int(factor*100)}-top')
    s.canvas.yview_moveto(1); r.update()
    png(r, f'{int(factor*100)}-bottom')
    for c in r.tk.call('after', 'info'): r.after_cancel(c)
    r.destroy()
