"""Native window checks of SafeLoad: journeys, keyboard, accessibility, rendering, lifecycle.

usage: python gui.py <app-dir> [capture-dir]
Uses only synthetic files in a fresh temporary directory and a temporary settings file.
Native message boxes and file dialogs are replaced by scripted answers.
"""
import ctypes, gc, hashlib, json, os, random, subprocess, sys, tempfile, time, tracemalloc, zipfile
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, sys.argv[1])
sys.stdout.reconfigure(encoding='utf-8')
sys.dont_write_bytecode = True
import app as module
import scanner

capture = Path(sys.argv[2]) if len(sys.argv) > 2 else None
root = Path(tempfile.mkdtemp(prefix='safeload-gui-'))
answers = {'askyesno': True, 'askdirectory': '', 'askopenfilename': '', 'asksaveasfilename': ''}
boxes, callback_errors = [], []
module.messagebox.showerror = lambda title, text='', **_: boxes.append((title, text))
module.messagebox.showinfo = module.messagebox.showerror
module.messagebox.askyesno = lambda *a, **k: (boxes.append(('confirm', a[1])), answers['askyesno'])[1]
for name in ('askdirectory', 'askopenfilename', 'asksaveasfilename'):
    setattr(module.filedialog, name, lambda name=name, **_: answers[name])


def show(name, value):
    print(f'{name}: {value}', flush=True)


def make(settings):
    window = module.App(settings_path=settings)
    window.geometry('+-3000+0')
    window.protocol('WM_DELETE_WINDOW', lambda: show('external close request ignored', True))
    window.report_callback_exception = lambda kind, value, trace: callback_errors.append(f'{kind.__name__}: {value}')
    window.update()
    return window


def wait(window, seconds=60):
    end = time.time() + seconds
    while window.running and time.time() < end:
        window.update()
        time.sleep(.01)
    window.update()
    assert not window.running, 'run did not finish'


def tree(path):
    return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest() for p in path.rglob('*') if p.is_file()}


def folder(name, files):
    path = root / name
    path.mkdir()
    for key, value in files.items():
        (path / key).write_bytes(value)
    return path


def put(box, text):
    box.delete('1.0', 'end')
    box.insert('1.0', text)


def detail(window):
    return window.detail.get('1.0', 'end-1c')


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


settings = root / 'settings.json'
window = make(settings)

# 1. first run, DPI and captures
awareness = ctypes.c_int(-1)
ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness))
show('dpi awareness (0 none,1 system,2 monitor), tk scaling', (awareness.value, round(float(window.tk.call('tk', 'scaling')), 3)))
show('first run keywords empty, state', (window.keywords.get('1.0', 'end-1c') == '', window.state_text.get()))
png(window, 'initial')
window.tabs.select(3)
window.update()
put(window.keywords, 'secret')
put(window.raw_text, 'first line\nsecret line')
window.raw_scan()
png(window, 'raw-scan')
window.tabs.select(0)
window.update()

# 2. keyboard: Tab must move focus out of every field
window.focus_force()
window.update()
for tab, box, name in [(1, window.keywords, 'keywords'), (2, window.safe_keywords, 'reverse box'),
                       (2, window.safe_clean, 'remove box'), (0, window.detail, 'details')]:
    window.tabs.select(tab)
    window.update()
    before = box.get('1.0', 'end-1c')
    for event in ('<Tab>', '<Shift-Tab>'):
        box.focus_force()
        window.update()
        box.event_generate(event, when='now')
        window.update()
        show(f'keyboard {name} {event} leaves field', (window.focus_get() is not box, box.get('1.0', 'end-1c') == before))
window.tabs.select(0)
window.update()
seen, widget = [], window.source_entry
for _ in range(40):
    widget = widget.tk_focusNext()
    if widget in seen:
        break
    seen.append(widget)
show('focus ring size, classes', (len(seen), sorted({w.winfo_class() for w in seen})))

# 3. UI Automation: what a screen reader can see
script = ('Add-Type -AssemblyName UIAutomationClient;'
          f'$r=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{ctypes.windll.user32.GetAncestor(window.winfo_id(), 2)});'
          '$a=$r.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition);'
          '"elements=$($a.Count)";'
          '"named=$(@($a|?{$_.Current.Name}).Count)";'
          '$a|%{"$($_.Current.ControlType.ProgrammaticName)|$($_.Current.Name)"}|group|sort Count -desc|select -first 8|%{"$($_.Count) x $($_.Name)"}')
process = subprocess.Popen(['powershell', '-NoProfile', '-Command', script], stdout=subprocess.PIPE, text=True)
while process.poll() is None:
    window.update()
    time.sleep(.01)
show('uia', ' ; '.join(process.stdout.read().split('\n')).strip(' ;'))


# 4. contrast (WCAG ratio) of the palette pairs
def luminance(colour):
    values = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
    return .2126 * r + .7152 * g + .0722 * b


for fg, bg in [(module.INK, module.BG), (module.INK, module.PANEL), (module.INK, module.WASH), ('#a61b29', module.BG),
               ('#11633a', module.BG), ('#11633a', module.PANEL), ('#8b4300', '#fff4de'), ('#a61b29', '#fff0f0'),
               ('#a61b29', '#ffd6d6')]:
    a, b = sorted([luminance(fg), luminance(bg)], reverse=True)
    show(f'contrast {fg} on {bg}', round((a + .05) / (b + .05), 2))


# 5. layout at default and minimum size, minimize and restore
def clipped(widget):
    out = []
    for child in widget.winfo_children():
        if child.winfo_ismapped():
            right = child.winfo_rootx() + child.winfo_width() - window.winfo_rootx()
            bottom = child.winfo_rooty() + child.winfo_height() - window.winfo_rooty()
            tiny = child.winfo_class() in ('TButton', 'TCheckbutton') and (
                child.winfo_width() < child.winfo_reqwidth() - 1 or child.winfo_height() < child.winfo_reqheight() - 1)
            if right > window.winfo_width() + 1 or bottom > window.winfo_height() + 1 or tiny:
                out.append(f'{child.winfo_class()}:{child}')
            out += clipped(child)
    return out


minimum = window.minsize()
for label, size in [('default', window.geometry().split('+')[0]), ('minimum', f'{minimum[0]}x{minimum[1]}')]:
    window.geometry(size + '+-3000+0')
    for tab in range(4):
        window.tabs.select(tab)
        window.update()
        show(f'layout {label} {size} tab {tab + 1} clipped', clipped(window)[:4])
window.tabs.select(0)
png(window, 'minimum')
window.iconify()
window.update()
state = window.state()
window.deiconify()
window.update()
show('minimize, restore', (state, window.state()))

# 6. journeys
files = {'a.txt': b'keep\nsecret\n', 'b.txt': b'clean\n'}
source = folder('journey', files)
before = tree(source)
answers['askdirectory'] = str(source)
window.browse_source.invoke()
window.scan_button.invoke()
wait(window)
show('J1 scan folder', (window.state_text.get(), [window.table.item(i, 'values')[0] for i in window.table.get_children()],
                        tree(source) == before))
answers['asksaveasfilename'] = str(source / 'report.json')
boxes.clear()
window.export_button.invoke()
show('J5 report inside folder refused', (boxes[-1][0], not (source / 'report.json').exists()))
answers['asksaveasfilename'] = ''
window.export_button.invoke()
show('J5 cancelled dialog writes nothing', sorted(p.name for p in root.glob('*.json')))
answers['asksaveasfilename'] = str(root / 'report.json')
window.export_button.invoke()
report = json.loads((root / 'report.json').read_text(encoding='utf-8'))
show('J5 report saved', (report['safe_for_configured_keywords'], len(report['files'])))
window.source.set(str(source / 'b.txt'))
window.update()
show('J2 single file button', window.scan_button['text'])
window.scan_button.invoke()
wait(window)
show('J2 single file result', window.state_text.get())
window.source.set(str(source))
window.tabs.select(2)
put(window.safe_keywords, 'secret')
window.update()
answers['askyesno'] = False
window.scan_button.invoke()
window.update()
show('J3 declined confirmation changes nothing', (window.running, tree(source) == before))
answers['askyesno'] = True
window.scan_button.invoke()
wait(window)
show('J3 confirmed', (window.state_text.get(), (source / 'a.txt').read_bytes()))
window.scan_button.invoke()
wait(window)
show('J3 repeated run changes nothing more', (window.state_text.get(), (source / 'a.txt').read_bytes()))
window.tabs.select(3)
window.update()
put(window.safe_keywords, '')
put(window.safe_clean, 'secret')
window.raw_clear()
window.clipboard_clear()
window.clipboard_append('one\nsecret\ntwo')
window.raw_paste()
window.raw_make_safe()
made = window.raw_content()
window.raw_text.edit_undo()
show('J4 paste, make safe, undo', (made, window.raw_content(), window.state_text.get()))
window.clipboard_clear()

# 7. empty, missing and denied cases
window.tabs.select(0)
(root / 'empty').mkdir()
for label, value in [('empty folder', str(root / 'empty')), ('missing path', str(root / 'nope')), ('no source', '')]:
    boxes.clear()
    window.source.set(value)
    window.scan_button.invoke()
    wait(window)
    show('case ' + label, (window.state_text.get(), [b[0] for b in boxes]))
boxes.clear()
put(window.keywords, '')
window.scan_button.invoke()
show('case no keywords', [b[0] for b in boxes])

# 8. non-BMP text: highlight position and saved settings
window.tabs.select(3)
put(window.keywords, 'secret')
window.update()
window.raw_replace('\U0001F600\U0001F600 ગુજ secret end')
window.raw_scan()
ranges = window.raw_text.tag_ranges('hit')
show('unicode highlight covers', repr(window.raw_text.get(*ranges[:2])) if ranges else 'nothing')
put(window.keywords, 'secret, \U0001F600, ગુજ')
show('unicode settings saved', (window.save_settings(), json.loads(settings.read_text(encoding='utf-8'))['keywords']))
window.close()

# 9. returning user, older, newer and corrupt settings
window = make(settings)
show('returning user keywords restored', window.keywords.get('1.0', 'end-1c'))
window.destroy()
for label, body in [('older format', '{"keywords": "old"}'), ('newer format', '{"keywords": "new", "schema": 9}'),
                    ('truncated', '{"keywords": "ol'), ('wrong type', '[1]'), ('binary', b'\xff\xfe\x00')]:
    settings.write_bytes(body if isinstance(body, bytes) else body.encode())
    window = make(settings)
    show('settings ' + label, (window.keywords.get('1.0', 'end-1c'), window.progress_text.get()[:30]))
    window.destroy()

# 10. close during a MakeItSafe run: each file is either done or untouched
many = folder('many', {f'{i:03}.txt': b'secret\n' * 2000 for i in range(150)})
settings.unlink()
window = make(settings)
window.source.set(str(many))
window.tabs.select(2)
put(window.safe_keywords, 'secret')
window.update()
window.scan_button.invoke()
while window.running and not any(many.joinpath(f'{i:03}.txt').read_bytes().startswith(b'terces') for i in range(3)):
    window.update()
window.close()
while True:
    try:
        window.update()
        window.winfo_exists()
    except module.tk.TclError:
        break
    time.sleep(.01)
contents = [p.read_bytes() for p in many.iterdir()]
show('close during run: done, untouched, other, leftovers', (
    contents.count(b'terces\n' * 2000), contents.count(b'secret\n' * 2000),
    sum(c not in (b'terces\n' * 2000, b'secret\n' * 2000) for c in contents), len(contents) - 150))

# 11. seeded exploration with a model of the files
words = ['secret', 'git', 'ગુજ', 'a b', '', ',', 'aa', 'x' * 501, '<t>', '"', '\U0001F600']
for seed in (1, 2, 3):
    chance = random.Random(seed)
    source = folder(f'explore{seed}', {f'{i}.txt': ' '.join(chance.choices(words[:4], k=20)).encode() for i in range(5)})
    window = make(root / f'explore{seed}.json')
    log, broken = [], []
    for step in range(150):
        action = chance.choice(['tab', 'words', 'safewords', 'source', 'act', 'raw', 'rawscan', 'rawsafe',
                                'case', 'export', 'select', 'cancel'])
        log.append(action)
        state = tree(source)
        if action == 'tab':
            window.tabs.select(chance.randrange(4))
        elif action == 'words':
            put(window.keywords, ', '.join(chance.choices(words, k=chance.randrange(3))))
        elif action == 'safewords':
            put(chance.choice([window.safe_keywords, window.safe_clean]), ', '.join(chance.choices(words, k=chance.randrange(3))))
        elif action == 'source':
            window.source.set(chance.choice([str(source), str(source / '0.txt'), str(root / 'nope'), '']))
        elif action == 'raw':
            window.raw_replace(' '.join(chance.choices(words, k=10)))
        elif action == 'case':
            window.case.set(not window.case.get())
        elif action == 'cancel':
            window.stop_button.invoke()
        elif action == 'export':
            answers['asksaveasfilename'] = str(root / f'explore{seed}-report.json')
            window.export_button.invoke()
        elif action == 'select' and window.table.get_children():
            window.table.selection_set(chance.choice(window.table.get_children()))
        elif action == 'rawscan' and window.raw_mode():
            window.raw_scan_button.invoke()
        elif action == 'rawsafe' and window.raw_mode():
            window.raw_safe_button.invoke()
        elif action == 'act' and not window.raw_mode():
            writes = window.making_safe()
            answers['askyesno'] = chance.random() < .5
            window.scan_button.invoke()
            wait(window)
            if (not writes or not answers['askyesno']) and tree(source) != state:
                broken.append((step, 'files changed without a confirmed MakeItSafe'))
        window.update()
        if action not in ('act',) and tree(source) != state:
            broken.append((step, action + ' changed files'))
        if window.report and window.report.safe and any(f.found for f in window.report.files):
            broken.append((step, 'Safe with matches'))
    show(f'exploration seed {seed} steps, violations, callback errors', (len(log), broken[:3], callback_errors[:3]))
    window.destroy()

# 12. warm repeat cycles: retained Python objects, traced memory and GDI/USER handles
source = folder('leak', {f'{i}.txt': b'secret\n' * 50 for i in range(30)})
window = make(root / 'leak.json')
put(window.keywords, 'secret')
window.source.set(str(source))
window.update()


def cycle(times):
    for _ in range(times):
        window.scan_button.invoke()
        wait(window)
    gc.collect()
    current = ctypes.windll.kernel32.GetCurrentProcess
    current.restype = ctypes.c_void_p
    handles = [ctypes.windll.user32.GetGuiResources(ctypes.c_void_p(current()), kind) for kind in (0, 1)]
    return len(gc.get_objects()), tracemalloc.get_traced_memory()[0] // 1024, handles


tracemalloc.start()
cycle(10)
for label in ('after warm-up', '+25', '+50'):
    show('leak ' + label + ' (objects, KiB, [gdi, user])', cycle(25 if label != 'after warm-up' else 5))
tracemalloc.stop()

# 13. main-thread cost of showing a large result
source = folder('big', {f'{i:05}.txt': b'secret' for i in range(5000)})
report = scanner.scan_folder(source, scanner.Keywords('secret'))
window.table.delete(*window.table.get_children())
start = time.perf_counter()
window.finish('done', report)
window.update()
show('main thread: list 5000 results, seconds', round(time.perf_counter() - start, 3))
start = time.perf_counter()
window.tabs.select(3)
window.raw_replace('some words and a secret here\n' * 20000)
window.raw_scan()
window.update()
show('main thread: paste and scan 0.6 MB / 20000 matches, seconds', round(time.perf_counter() - start, 3))
window.destroy()
show('tk callback errors', callback_errors[:5])
