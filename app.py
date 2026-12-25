"""Three-tab, offline desktop interface for keyword inspection and MakeItSafe."""
from pathlib import Path
import bisect
import os
import json
import tempfile
import queue
import threading
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from accessibility import Annotator
from scanner import Keywords, Plan, make_safe_folder, make_safe_text, scan_folder, scan_text

LIGHT = {'bg': '#d7ebf8', 'panel': '#eef7fd', 'ink': '#1a3d5c', 'wash': '#c5e2f6', 'active': '#b7d7f2',
         'off': '#e4eef6', 'off_ink': '#6b7f93', 'bar': '#7eb6e0', 'good': '#11633a', 'bad': '#a61b29',
         'bad_bg': '#fff0f0', 'hit': '#ffd6d6', 'warn': '#8b4300', 'warn_bg': '#fff4de'}
DARK = {'bg': '#121d29', 'panel': '#1a2939', 'ink': '#e3eef8', 'wash': '#25394e', 'active': '#32506c',
        'off': '#1d2c3c', 'off_ink': '#8ea1b4', 'bar': '#4f93c8', 'good': '#7fd6a4', 'bad': '#ff9aa4',
        'bad_bg': '#3d2027', 'hit': '#6e2b35', 'warn': '#ffc078', 'warn_bg': '#3a2b16'}


def prefers_dark():
    """True when Windows is set to dark app colours. Light everywhere else."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] == 0
    except (ImportError, OSError):
        return False


def text_scale():
    """Windows Settings > Accessibility > Text size as a factor, 1.0 to 2.25. Tk does not read it itself."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Accessibility') as key:
            return min(max(winreg.QueryValueEx(key, 'TextScaleFactor')[0], 100), 225) / 100
    except (ImportError, OSError, TypeError):
        return 1.0


def prefers_motion():
    """False when Windows animation effects are turned off."""
    try:
        import ctypes
        enabled = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)  # SPI_GETCLIENTAREAANIMATION
        return bool(enabled.value)
    except (AttributeError, OSError):
        return True


def set_dpi_awareness():
    """Stop Windows stretching the window as a bitmap. Does nothing where unsupported."""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system aware: Tk 8.6 is not per-monitor
    except (AttributeError, OSError):
        pass


def wrap_to_width(label):
    """Wrap a label at the width it is given, so large text is not cut off."""
    label.bind('<Configure>', lambda event: label.configure(wraplength=max(event.width - 20, 200)))
    return label


class ScrollingBody(ttk.Frame):
    """The window contents at their natural height, with a scrollbar when the window is shorter than that.

    Large text on a small screen would otherwise push the results list and footer out of reach.
    """

    def __init__(self, master, background):
        super().__init__(master)
        self.canvas = tk.Canvas(self, bg=background, highlightthickness=0, yscrollincrement=20)
        self.canvas.pack(fill='both', expand=True)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        edge = max(16, self.scrollbar.winfo_reqwidth())  # the scrollbar lies over this margin, so nothing re-wraps
        self.body = ttk.Frame(self.canvas, padding=(16, 16, edge, 16))
        self.item = self.canvas.create_window(0, 0, window=self.body, anchor='nw')
        self.size = None
        self.canvas.bind('<Configure>', self.fit)
        self.bind_all('<MouseWheel>', self.wheel)
        self.bind_all('<KeyRelease-Tab>', self.reveal)

    def fit(self, _=None):
        """Fill the window, or keep the natural height and scroll. Safe to call repeatedly."""
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        needed = self.body.winfo_reqheight()
        size = width, height, needed
        if size == self.size:
            return
        self.size = size
        self.canvas.itemconfigure(self.item, width=width, height=max(height, needed))
        self.canvas.configure(scrollregion=(0, 0, width, max(height, needed)))
        if needed > height:
            self.scrollbar.place(relx=1, rely=0, relheight=1, anchor='ne')
        else:
            self.scrollbar.place_forget()
            self.canvas.yview_moveto(0)

    def overflowing(self):
        return bool(self.scrollbar.winfo_manager())

    def wheel(self, event):
        kind = getattr(event.widget, 'winfo_class', str)()
        if self.overflowing() and kind not in ('Text', 'Treeview'):  # those two scroll their own contents
            self.canvas.yview_scroll(int(-event.delta / 40), 'units')

    def reveal(self, _=None):
        """After Tab or Shift+Tab, bring the focused control into view."""
        widget = self.focus_get()
        if not self.overflowing() or widget is None or not str(widget).startswith(f'{self.body}.'):
            return
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        shown = self.canvas.canvasy(0)
        if top < shown or top + widget.winfo_height() > shown + self.canvas.winfo_height():
            # the view moves in 20 px steps and rounds to the nearest, so aim half a step above the control
            self.canvas.yview_moveto(max(top - 10, 0) / self.body.winfo_height())


class App(tk.Tk):
    def __init__(self, settings_path=None):
        super().__init__()
        icon = Path(__file__).resolve().parent / 'assets' / 'app.ico'
        if os.name == 'nt' and icon.is_file():
            self.iconbitmap(default=str(icon))
        self.title('SafeLoad | Offline Keyword Scanner')
        self.settings_path = Path(settings_path) if settings_path is not None else (
            Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'SafeLoad' / 'settings.json')
        factor = text_scale()
        if factor > 1:  # fonts are in points, so this enlarges them; the sizes below grow with them
            self.tk.call('tk', 'scaling', float(self.tk.call('tk', 'scaling')) * factor)
        scale = max(1.0, self.winfo_fpixels('1i') / 96)  # pixel sizes below are for 96 DPI
        width = min(round(1120 * scale), self.winfo_screenwidth() - 50)
        height = min(round(780 * scale), self.winfo_screenheight() - 100)
        self.geometry(f'{width}x{height}')
        self.minsize(min(round(920 * scale), width), min(round(660 * scale), height))
        self.colors = colors = DARK if prefers_dark() else LIGHT
        bg, panel, ink, wash = colors['bg'], colors['panel'], colors['ink'], colors['wash']
        self.configure(bg=bg)
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('.', font=('Segoe UI', 10), background=bg, foreground=ink, focuscolor=ink)
        style.configure('TScrollbar', arrowsize=round(13 * scale))
        self.bind_class('TButton', '<Return>', lambda event: event.widget.invoke())  # Tk only binds Space
        style.configure('TFrame', background=bg)
        style.configure('TLabel', background=bg, foreground=ink)
        style.configure('Title.TLabel', font=('Segoe UI', 23, 'bold'), background=bg, foreground=ink)
        style.configure('Status.TLabel', font=('Segoe UI', 13, 'bold'), padding=(8, 6), background=bg, foreground=ink)
        style.configure('TButton', padding=(12, 7), background=wash, foreground=ink)
        style.map('TButton', background=[('active', colors['active']), ('disabled', colors['off'])])
        style.configure('TCheckbutton', background=bg, foreground=ink)
        style.configure('TEntry', fieldbackground=panel, foreground=ink)
        style.configure('TNotebook', background=bg, borderwidth=0)
        style.configure('TNotebook.Tab', padding=(16, 6), background=wash, foreground=ink)
        style.map('TNotebook.Tab', background=[('selected', panel)], foreground=[('selected', ink)])
        style.configure('TPanedwindow', background=bg)
        style.configure('TProgressbar', background=colors['bar'], troughcolor=wash)
        style.configure('Treeview', rowheight=round(29 * scale), background=panel, fieldbackground=panel, foreground=ink)
        style.configure('Treeview.Heading', background=wash, foreground=ink)
        style.configure('TScrollbar', background=wash, troughcolor=bg)
        for name in ('TButton', 'TCheckbutton', 'TEntry'):
            style.map(name, foreground=[('disabled', colors['off_ink'])])
        style.map('TCheckbutton', background=[('active', bg)])
        style.configure('TCheckbutton', indicatorbackground=panel, indicatorforeground=ink)
        style.configure('TEntry', insertcolor=ink)
        style.map('TEntry', bordercolor=[('focus', ink)], lightcolor=[('focus', ink)])
        if colors is DARK:  # clam draws light borders and scrollbars unless every edge colour is set
            for name in ('.', 'TButton', 'TEntry', 'TNotebook', 'TNotebook.Tab', 'TScrollbar', 'TProgressbar',
                         'Treeview', 'Treeview.Heading'):
                style.configure(name, bordercolor=wash, lightcolor=wash, darkcolor=wash)
            style.configure('TScrollbar', arrowcolor=ink, gripcount=0, troughcolor=bg)
            style.map('TScrollbar', background=[('disabled', bg)], arrowcolor=[('disabled', colors['off_ink'])])
            style.configure('TEntry', bordercolor=colors['off_ink'])  # input edges stay visible (3:1)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.report = None
        self.safe_report = None
        self.running = False
        self.source = tk.StringVar()
        self.case = tk.BooleanVar(value=False)
        self.safe_case = tk.BooleanVar(value=False)
        self.view = 'files'
        self.view_details = {'files': '', 'raw': 'Paste or type text on the left, then scan it or make it safe.'}
        self.state_text = tk.StringVar(value='Not Scanned — Choose A Folder Or File And Enter Keywords')
        self.progress_text = tk.StringVar(value='All file processing stays on this computer.')
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.scroller = ScrollingBody(self, bg)
        self.scroller.pack(fill='both', expand=True)
        shell = self.scroller.body
        ttk.Label(shell, text='SafeLoad', style='Title.TLabel').pack(anchor='w')
        ttk.Label(shell, text='Scan Folders For Keywords. Review File Status.').pack(anchor='w', pady=(2, 10))
        self.tabs = tabs = ttk.Notebook(shell)
        tabs.pack(fill='x')
        directory = ttk.Frame(tabs, padding=(12, 8))
        keywords = ttk.Frame(tabs, padding=(12, 8))
        tabs.add(directory, text='1  Directory')
        tabs.add(keywords, text='2  Keywords')
        makesafe = ttk.Frame(tabs, padding=(12, 8))
        tabs.add(makesafe, text='3  MakeItSafe')
        rawtab = ttk.Frame(tabs, padding=(12, 8))
        tabs.add(rawtab, text='4  RawTextScan')
        directory.columnconfigure(1, weight=1)
        source_label = ttk.Label(directory, text='Folder Or File')
        source_label.grid(row=0, column=0, sticky='w', padx=(0, 16))
        self.source_entry = ttk.Entry(directory, textvariable=self.source)
        self.source_entry.grid(row=0, column=1, sticky='ew', pady=5)
        self.browse_source = ttk.Button(directory, text='Browse Folder…', command=self.choose_source)
        self.browse_source.grid(row=0, column=2, padx=(10, 0))
        self.browse_file = ttk.Button(directory, text='Browse File…', command=self.choose_file)
        self.browse_file.grid(row=0, column=3, padx=(8, 0))
        wrap_to_width(ttk.Label(
            directory, text='A folder includes its subfolders; choose a single file to process only that file. '
                            'Scanning only reads files; matching files appear first.')).grid(
            row=1, column=0, columnspan=4, sticky='we', pady=(4, 0))
        keyword_header = ttk.Frame(keywords)
        keyword_header.pack(fill='x')
        keyword_header.columnconfigure(0, weight=1)
        wrap_to_width(ttk.Label(keyword_header, text='Keywords Or Phrases, Separated By Commas')).grid(
            row=0, column=0, sticky='we')
        self.case_check = ttk.Checkbutton(keyword_header, text='Case-Sensitive Matching', variable=self.case)
        self.case_check.grid(row=0, column=1, sticky='e')
        self.keywords = tk.Text(keywords, height=2, font=('Segoe UI', 11), wrap='word', relief='solid', bd=1,
                                bg=panel, fg=ink, insertbackground=ink)
        self.keywords.pack(fill='x', pady=4)
        wrap_to_width(ttk.Label(keywords, text='Literal substring matches, including inside longer words. '
                                'Commas separate entries; no regex.')).pack(fill='x', pady=(4, 0))
        makesafe.columnconfigure(0, weight=1, uniform='safe')
        makesafe.columnconfigure(1, weight=1, uniform='safe')
        wrap_to_width(ttk.Label(makesafe, text='Reverse These Keywords (git → tig)')).grid(row=0, column=0, sticky='we')
        wrap_to_width(ttk.Label(makesafe, text='Remove Every Line Containing These Keywords')).grid(
            row=0, column=1, sticky='we', padx=(12, 0))
        self.safe_keywords = tk.Text(makesafe, height=2, font=('Segoe UI', 11), wrap='word', relief='solid', bd=1,
                                     bg=panel, fg=ink, insertbackground=ink)
        self.safe_keywords.grid(row=1, column=0, sticky='ew', pady=4)
        self.safe_clean = tk.Text(makesafe, height=2, font=('Segoe UI', 11), wrap='word', relief='solid', bd=1,
                                  bg=panel, fg=ink, insertbackground=ink)
        self.safe_clean.grid(row=1, column=1, sticky='ew', pady=4, padx=(12, 0))
        safe_row = ttk.Frame(makesafe)
        safe_row.grid(row=2, column=0, columnspan=2, sticky='ew')
        self.safe_case_check = ttk.Checkbutton(safe_row, text='Case-Sensitive Matching', variable=self.safe_case)
        self.safe_case_check.pack(side='left', padx=(0, 12))
        wrap_to_width(ttk.Label(safe_row, text='Uses the folder or file from tab 1. The button below becomes '
                                'MakeItSafe Folder or MakeItSafe File. Lines are removed first, then matches '
                                'reversed.')).pack(side='left', fill='x', expand=True)
        raw_row = ttk.Frame(rawtab)
        raw_row.pack(fill='x')
        self.raw_paste_button = ttk.Button(raw_row, text='Paste From Clipboard', command=self.raw_paste)
        self.raw_paste_button.pack(side='left')
        self.raw_scan_button = ttk.Button(raw_row, text='Scan Text', command=self.raw_scan)
        self.raw_scan_button.pack(side='left', padx=8)
        self.raw_safe_button = ttk.Button(raw_row, text='MakeItSafe Text', command=self.raw_make_safe)
        self.raw_safe_button.pack(side='left')
        self.raw_copy_button = ttk.Button(raw_row, text='Copy Text', command=self.raw_copy)
        self.raw_copy_button.pack(side='left', padx=8)
        self.raw_clear_button = ttk.Button(raw_row, text='Clear', command=self.raw_clear)
        self.raw_clear_button.pack(side='left')
        wrap_to_width(ttk.Label(rawtab, text='Scan Text uses the keywords from tab 2. MakeItSafe Text uses the boxes '
                                'in tab 3 and rewrites the text here; Ctrl+Z undoes it. Nothing is saved or sent '
                                'anywhere.')).pack(fill='x', pady=(6, 0))
        controls = ttk.Frame(shell)
        controls.pack(fill='x', pady=8)
        self.scan_button = ttk.Button(controls, text='Scan Folder', command=self.act)
        self.scan_button.pack(side='left')
        self.stop_button = ttk.Button(controls, text='Cancel', command=self.cancel.set, state='disabled')
        self.stop_button.pack(side='left', padx=8)
        self.export_button = ttk.Button(controls, text='Save Report…', command=self.export, state='disabled')
        self.export_button.pack(side='right')
        self.status = wrap_to_width(ttk.Label(shell, textvariable=self.state_text, style='Status.TLabel'))
        self.status.pack(fill='x')
        wrap_to_width(ttk.Label(shell, textvariable=self.progress_text)).pack(fill='x', pady=(4, 4))
        self.bar = ttk.Progressbar(shell, mode='indeterminate')
        self.bar.pack(fill='x', pady=(0, 8))
        stacked = width / scale < 600  # large text in a narrow window: results above details, not beside
        self.panes = panes = ttk.Panedwindow(shell, orient='vertical' if stacked else 'horizontal')
        panes.pack(fill='both', expand=True)
        self.listing = listing = ttk.Frame(panes)
        details = ttk.Frame(panes)
        panes.add(listing, weight=3)
        panes.add(details, weight=2)
        self.raw_frame = ttk.Frame(panes)
        self.raw_text = tk.Text(self.raw_frame, height=5, wrap='word', undo=True, maxundo=-1, font=('Consolas', 10),
                                relief='solid', bd=1, padx=8, pady=6, bg=panel, fg=ink, insertbackground=ink)
        raw_scroll = ttk.Scrollbar(self.raw_frame, command=self.raw_text.yview)
        self.raw_text.configure(yscrollcommand=raw_scroll.set)
        raw_scroll.pack(side='right', fill='y')
        self.raw_text.pack(fill='both', expand=True)
        self.raw_text.tag_configure('hit', background=colors['hit'], foreground=ink)
        self.raw_text.bind('<<Modified>>', self.raw_modified)
        self.table = ttk.Treeview(listing, columns=('status', 'path', 'matches', 'keywords'), height=5, show='headings', selectmode='browse')
        for name, title, column_width in [('status', 'Status', 110), ('path', 'File', 390),
                                   ('matches', 'Matches', 65), ('keywords', 'Keywords', 150)]:
            self.table.heading(name, text=title)
            self.table.column(name, width=round(column_width * scale), minwidth=round(45 * scale), stretch=name == 'path')
        scroll = ttk.Scrollbar(listing, orient='vertical', command=self.table.yview)
        horizontal = ttk.Scrollbar(listing, orient='horizontal', command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        self.table.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        listing.rowconfigure(0, weight=1)
        listing.columnconfigure(0, weight=1)
        self.table.tag_configure('Failed', foreground=colors['bad'], background=colors['bad_bg'])
        self.table.tag_configure('OK', foreground=colors['good'])
        self.table.tag_configure('Not Scanned', foreground=colors['warn'], background=colors['warn_bg'])
        self.table.tag_configure('Processed', foreground=colors['good'])
        self.table.tag_configure('Partly Processed', foreground=colors['warn'], background=colors['warn_bg'])
        self.table.tag_configure('Skipped', foreground=colors['warn'], background=colors['warn_bg'])
        self.table.tag_configure('Error', foreground=colors['bad'], background=colors['bad_bg'])
        self.table.bind('<<TreeviewSelect>>', self.show_details)
        self.detail = tk.Text(details, width=34, height=5, wrap='word', state='disabled',
                              font=('Segoe UI', 10), padx=12, pady=10, relief='flat',
                              bg=panel, fg=ink, insertbackground=ink)
        detail_scroll = ttk.Scrollbar(details, command=self.detail.yview)
        self.detail.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.pack(side='right', fill='y')
        self.detail.pack(fill='both', expand=True)
        ttk.Label(shell, wraplength=min(1000, width - 60), text='Safe = no configured keyword matches in inspected text, within documented format limits. '
                  'Not a security certification.\nOK = no keyword match. Failed = keyword match. Not Scanned = unable to check the file.').pack(before=panes, side='bottom', fill='x', pady=(8, 0))
        self.fit_width(width, source_label)
        self.annotator = Annotator(
            {self.source_entry: 'Folder Or File', self.keywords: 'Keywords Or Phrases, Separated By Commas',
             self.safe_keywords: 'Reverse These Keywords',
             self.safe_clean: 'Remove Every Line Containing These Keywords',
             self.raw_text: 'Text To Scan Or Make Safe', self.detail: 'Details', self.table: 'Files And Results',
             tabs: 'Steps', self.bar: 'Progress'},
            {self.source_entry: self.source.get,
             tabs: lambda: tabs.tab(tabs.select(), 'text'),
             self.table: lambda: '; '.join(', '.join(map(str, self.table.item(i, 'values'))) for i in self.table.selection()),
             **{box: (lambda box=box: box.get('1.0', 'end-1c'))
                for box in (self.keywords, self.safe_keywords, self.safe_clean, self.raw_text, self.detail)}})
        self.load_settings()
        self.after(100, self.poll)
        for variable in (self.source, self.case):
            variable.trace_add('write', self.invalidate)
        self.source.trace_add('write', self.tab_changed)
        self.keywords.bind('<<Modified>>', self.keywords_modified)
        tabs.bind('<<NotebookTabChanged>>', self.tab_changed)
        self.table.bind('<FocusIn>', self.focus_row)
        self.table.bind('<Up>', self.focus_row)
        self.table.bind('<Down>', self.focus_row)
        # Tk text boxes trap Tab and show no focus. Ctrl+I still types a tab character.
        for box in (self.keywords, self.safe_keywords, self.safe_clean, self.raw_text, self.detail):
            box.configure(highlightthickness=2, highlightcolor=ink, highlightbackground=bg)
            box.bind('<Tab>', lambda event: event.widget.tk_focusNext().focus_set() or 'break')
            box.bind('<Shift-Tab>', lambda event: event.widget.tk_focusPrev().focus_set() or 'break')

    def fit_width(self, width, source_label):
        """Large text in a narrow window: rearrange what would otherwise be cut off."""
        self.update_idletasks()  # requested sizes are known only after this
        room = width - 90  # margins of the window and of a tab
        browse = self.browse_source.winfo_reqwidth() + self.browse_file.winfo_reqwidth()
        if source_label.winfo_reqwidth() + browse * 2 > room:  # the path box needs as much as both buttons
            self.source_entry.grid(columnspan=3)
            self.browse_source.grid(row=1, column=1, sticky='e')
            self.browse_file.grid(row=1, column=2, sticky='e')
            self.source_entry.master.grid_slaves(row=1, column=0)[0].grid(row=2)
        raw_buttons = self.raw_paste_button.master.pack_slaves()
        if sum(button.winfo_reqwidth() + 8 for button in raw_buttons) > room:
            for button in raw_buttons:
                button.pack_forget()
            for place, button in enumerate(raw_buttons):
                button.grid(row=place // 3, column=place % 3, sticky='we', padx=(0, 8), pady=(0, 4))
        label_font = font.nametofont('TkDefaultFont').copy()
        label_font.configure(family='Segoe UI', size=10)
        names = [self.tabs.tab(tab, 'text') for tab in self.tabs.tabs()]
        if sum(label_font.measure(name) + 36 for name in names) > width - 60:
            ttk.Style(self).configure('TNotebook.Tab', padding=(4, 6))
            if sum(label_font.measure(name) + 12 for name in names) > width - 60:
                for tab, name in zip(self.tabs.tabs(), names):
                    self.tabs.tab(tab, text=name.split()[-1])

    def focus_row(self, _=None):
        """Arrow keys do nothing in a Tk list until a row has focus, so give one focus."""
        rows = self.table.get_children()
        if not rows or self.table.focus():
            return None
        row = (self.table.selection() or rows)[0]
        self.table.focus(row)
        self.table.selection_set(row)
        return 'break'

    def load_settings(self):
        try:
            settings = json.loads(self.settings_path.read_text(encoding='utf-8'))
            if not isinstance(settings, dict) or not isinstance(settings.get('keywords'), str):
                raise ValueError('Invalid saved settings.')
            self.keywords.insert('1.0', settings['keywords'])
            self.case.set(settings.get('case_sensitive') is True)
            if isinstance(settings.get('safe_keywords'), str):
                self.safe_keywords.insert('1.0', settings['safe_keywords'])
            if isinstance(settings.get('safe_clean_keywords'), str):
                self.safe_clean.insert('1.0', settings['safe_clean_keywords'])
            self.safe_case.set(settings.get('safe_case_sensitive') is True)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self.progress_text.set('Saved Keywords Could Not Be Loaded. Enter Them Again.')

    def save_settings(self):
        temporary = None
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings = {'keywords': self.keywords.get('1.0', 'end-1c'),
                        'case_sensitive': self.case.get(),
                        'safe_keywords': self.safe_keywords.get('1.0', 'end-1c'),
                        'safe_clean_keywords': self.safe_clean.get('1.0', 'end-1c'),
                        'safe_case_sensitive': self.safe_case.get()}
            handle, temporary = tempfile.mkstemp(prefix='.settings-', dir=self.settings_path.parent)
            with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                json.dump(settings, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, self.settings_path)
            return True
        except OSError as exc:
            messagebox.showerror('Cannot Save Keywords',
                                 f'Keywords could not be saved locally: {exc}')
            return False
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def invalidate(self, *_):
        if self.running or not self.report:
            return
        self.report = None
        self.state_text.set('Not Scanned — Settings Changed; Scan Again')
        self.status.configure(foreground=self.colors['ink'])
        self.export_button.configure(state='disabled')
        self.table.delete(*self.table.get_children())
        self.set_details('Scan again to check the current folder or file and keywords.')

    def keywords_modified(self, _=None):
        if self.keywords.edit_modified():
            self.invalidate()
            self.keywords.edit_modified(False)

    def choose_source(self):
        path = filedialog.askdirectory(title='Choose Source Folder')
        if path:
            self.source.set(path)

    def choose_file(self):
        path = filedialog.askopenfilename(title='Choose Source File')
        if path:
            self.source.set(path)

    def start(self):
        if self.running:
            return
        try:
            keys = Keywords(self.keywords.get('1.0', 'end'), self.case.get())
            if not self.source.get().strip():
                raise ValueError('Choose a source folder or file.')
        except ValueError as exc:
            messagebox.showerror('Cannot Start', str(exc))
            return
        if not self.save_settings():
            return
        self.report = None
        self.safe_report = None
        self.table.heading('matches', text='Matches')
        self.running = True
        self.cancel.clear()
        self.table.delete(*self.table.get_children())
        self.set_details('Select a file to inspect match locations and review reasons.')
        self.state_text.set('Scanning — No Safety Result Yet')
        self.status.configure(foreground=self.colors['ink'])
        self.lock(True)
        self.export_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        if prefers_motion():
            self.bar.start(12)
        source = self.source.get()

        def work():
            try:
                report = scan_folder(source, keys, self.cancel,
                                     lambda n, p: self.events.put(('progress', (n, p))))
                self.events.put(('done', report))
            except Exception as exc:
                self.events.put(('error', f'{type(exc).__name__}: {exc}'))
        threading.Thread(target=work, daemon=True).start()

    def lock(self, busy):
        state = 'disabled' if busy else 'normal'
        for control in (self.scan_button, self.source_entry, self.browse_source, self.browse_file,
                        self.case_check, self.safe_case_check, self.keywords, self.safe_keywords, self.safe_clean,
                        self.raw_paste_button, self.raw_scan_button, self.raw_safe_button, self.raw_copy_button, self.raw_clear_button):
            control.configure(state=state)
        self.raw_text.configure(state=state)
        self.tab_changed()

    def making_safe(self):
        return self.tabs.index(self.tabs.select()) == 2

    def raw_mode(self):
        return self.tabs.index(self.tabs.select()) == 3

    def tab_changed(self, *_):
        """One action button: Scan Folder on tabs 1 and 2, MakeItSafe Folder on tab 3; blocked on tab 4,
        whose own buttons sit in the tab."""
        raw = self.raw_mode()
        if not self.running:
            path = self.source.get().strip()
            noun = 'File' if path and Path(path).is_file() else 'Folder'
            self.scan_button.configure(text=('MakeItSafe ' if self.making_safe() else 'Scan ') + noun,
                                       state='disabled' if raw else 'normal')
            reports = self.safe_report or self.report
            self.export_button.configure(state='normal' if reports and not raw else 'disabled')
        view = 'raw' if raw else 'files'
        if view != self.view:  # swap the result list for the paste box, keeping each side's details text
            self.view_details[self.view] = self.detail.get('1.0', 'end-1c')
            if raw:
                self.panes.forget(self.listing)
                self.panes.insert(0, self.raw_frame, weight=3)
            else:
                self.panes.forget(self.raw_frame)
                self.panes.insert(0, self.listing, weight=3)
            self.view = view
            self.set_details(self.view_details[view])

    def act(self):
        if self.making_safe():
            self.start_safe()
        else:
            self.start()

    def raw_content(self):
        return self.raw_text.get('1.0', 'end-1c')

    def raw_modified(self, _=None):
        if self.raw_text.edit_modified():
            self.raw_text.tag_remove('hit', '1.0', 'end')
            self.raw_text.edit_modified(False)

    def raw_highlight(self, spans):
        self.raw_text.tag_remove('hit', '1.0', 'end')
        # Count from the start of each line: Tk walks the text for every "1.0+Nc", which stalls on large pastes.
        breaks = [-1] + [i for i, char in enumerate(self.raw_content()) if char == '\n']

        def index(offset):
            line = bisect.bisect_left(breaks, offset)
            return f'{line}.0+{offset - breaks[line - 1] - 1}c'

        for start, end in spans:
            self.raw_text.tag_add('hit', index(start), index(end))
        self.raw_text.edit_modified(False)

    def raw_replace(self, text):
        """Swap the whole text as one undo step."""
        box = self.raw_text
        box.edit_separator()
        box.configure(autoseparators=False)
        box.delete('1.0', 'end')
        box.insert('1.0', text)
        box.configure(autoseparators=True)
        box.edit_separator()
        box.edit_modified(False)

    def raw_paste(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            messagebox.showinfo('Clipboard Empty', 'The clipboard holds no text.')
            return
        self.raw_replace(text)
        self.state_text.set('Not Scanned — Text Pasted')
        self.status.configure(foreground=self.colors['ink'])
        self.progress_text.set(f'{len(text)} characters pasted. Select Scan Text or MakeItSafe Text.')

    def raw_copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.raw_content())
        self.progress_text.set('Text copied to the clipboard.')

    def raw_clear(self):
        self.raw_replace('')
        self.state_text.set('Not Scanned — Paste Text And Enter Keywords')
        self.status.configure(foreground=self.colors['ink'])
        self.set_details(self.view_details['raw'])

    def raw_report(self, scan, text):
        lines = [f'{text.count(chr(10)) + 1} lines · {len(text)} characters']
        if scan.hits:
            lines.extend(['', 'Keyword Matches (highlighted in the text):'])
            for hit in scan.hits:
                lines.append(f'Keyword {json.dumps(hit.keyword_text, ensure_ascii=False)} · {hit.location} · {hit.count} match(es)')
        return lines

    def raw_scan(self):
        text = self.raw_content()
        try:
            keys = Keywords(self.keywords.get('1.0', 'end'), self.case.get())
            if not text.strip():
                raise ValueError('Paste or type some text first.')
            scan = scan_text(text, keys)
        except ValueError as exc:
            messagebox.showerror('Cannot Scan Text', str(exc))
            return
        if not self.save_settings():
            return
        self.raw_highlight(scan.spans)
        failed = bool(scan.hits)
        self.state_text.set('Unsafe — Keyword Matches Found' if failed else 'Safe — No Keyword Matches Found')
        self.status.configure(foreground=self.colors['bad' if failed else 'good'])
        self.progress_text.set(f'{sum(h.count for h in scan.hits)} match(es) in the pasted text.')
        self.set_details('\n'.join(['Status: ' + ('Failed' if failed else 'OK'),
                                    'Reason: ' + ('Keyword Match Found.' if failed else 'No Keyword Match Found.'), ''] +
                                   self.raw_report(scan, text) +
                                   (['', 'Use the MakeItSafe tab boxes, then MakeItSafe Text, to reverse or remove them.'] if failed else [])))

    def raw_make_safe(self):
        text = self.raw_content()
        try:
            plan = Plan(self.safe_keywords.get('1.0', 'end'), self.safe_clean.get('1.0', 'end'), self.safe_case.get())
            if not text.strip():
                raise ValueError('Paste or type some text first.')
            new, reversed_counts, removed, left = make_safe_text(text, plan)
        except ValueError as exc:
            messagebox.showerror('Cannot Make Text Safe', str(exc))
            return
        if not self.save_settings():
            return
        if new != text:
            self.raw_replace(new)
        self.raw_highlight(left.spans)
        lines = ['Text rewritten in the box (Ctrl+Z undoes it).' if new != text else 'Nothing to change.', '']
        for word, number in reversed_counts.items():
            lines.append(f'"{word}" has been replaced with "{word[::-1]}": {number} time(s)')
        for word, number in removed.items():
            lines.append(f'Lines containing "{word}" have been removed: {number} line(s)')
        if left.hits:
            lines.extend(['', 'Keywords still present (highlighted):'] + [
                f'Keyword {json.dumps(h.keyword_text, ensure_ascii=False)} · {h.location} · {h.count} match(es)' for h in left.hits])
        self.state_text.set('MakeItSafe Complete' if not left.hits else 'MakeItSafe Finished — Review Remaining Items')
        self.status.configure(foreground=self.colors['good' if not left.hits else 'bad'])
        self.progress_text.set(f'{sum(reversed_counts.values())} reversed · {sum(removed.values())} lines removed')
        self.set_details('\n'.join(lines))

    def start_safe(self):
        if self.running:
            return
        try:
            plan = Plan(self.safe_keywords.get('1.0', 'end'), self.safe_clean.get('1.0', 'end'),
                        self.safe_case.get())
            if not self.source.get().strip():
                raise ValueError('Choose a source folder or file in tab 1.')
        except ValueError as exc:
            messagebox.showerror('Cannot Start', str(exc))
            return
        lines = []
        if plan.reverse_words:
            lines.append('Written backwards: ' + ', '.join(f'{w} → {w[::-1]}' for w in plan.reverse_words[:5])
                         + (' …' if len(plan.reverse_words) > 5 else ''))
        if plan.clean_words:
            lines.append('Lines removed that contain: ' + ', '.join(plan.clean_words[:5])
                         + (' …' if len(plan.clean_words) > 5 else ''))
        if not messagebox.askyesno('Confirm MakeItSafe',
                                   f'This rewrites matching files in place, with no backup:\n{self.source.get()}\n\n'
                                   + '\n'.join(lines) + '\n\nContinue?', icon='warning'):
            return
        if not self.save_settings():
            return
        self.report = None
        self.safe_report = None
        self.table.heading('matches', text='Changes')
        self.running = True
        self.cancel.clear()
        self.table.delete(*self.table.get_children())
        self.set_details('Select a file to see what was replaced.')
        self.state_text.set('Processing — Files Are Being Changed')
        self.status.configure(foreground=self.colors['ink'])
        self.lock(True)
        self.export_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        if prefers_motion():
            self.bar.start(12)
        source = self.source.get()

        def work():
            try:
                report = make_safe_folder(source, plan, self.cancel,
                                          lambda n, p: self.events.put(('progress', (n, p))))
                self.events.put(('safe_done', report))
            except Exception as exc:
                self.events.put(('error', f'{type(exc).__name__}: {exc}'))
        threading.Thread(target=work, daemon=True).start()

    def finish_safe(self, report):
        self.running = False
        self.bar.stop()
        self.lock(False)
        self.stop_button.configure(state='disabled')
        self.safe_report = report
        self.export_button.configure(state='normal')
        count = {}
        for item in report.files:
            count[item.status] = count.get(item.status, 0) + 1
        changed = count.get('Processed', 0) + count.get('Partly Processed', 0)
        clean = not report.cancelled and not report.issues and not (
            count.get('Partly Processed') or count.get('Error'))
        if report.cancelled:
            state = f'MakeItSafe Cancelled — {changed} Files Were Already Changed'
        elif clean:
            state = f'MakeItSafe Complete — {changed} Files Processed'
        else:
            state = f'MakeItSafe Finished — {changed} Files Processed, Review Remaining Items'
        self.state_text.set(state)
        self.status.configure(foreground=self.colors['good' if clean else 'bad'])
        self.progress_text.set(f'{len(report.files)} files · ' + ' · '.join(
            f'{count.get(s, 0)} {s}' for s in ('Processed', 'Partly Processed', 'Skipped', 'Unchanged', 'Error')))
        for i, item in enumerate(report.files):
            self.table.insert('', 'end', iid=str(i), values=(item.status, item.path,
                              sum(item.replaced.values()) + sum(item.removed.values()),
                              ', '.join(dict.fromkeys([*item.replaced, *item.removed]))), tags=(item.status,))
        for i, issue in enumerate(report.issues):
            self.table.insert('', 0, iid=f'issue-{i}', values=('Error', issue, ''), tags=('Error',))
        lines = ['MakeItSafe target:', report.source]
        if report.reverse_words:
            lines.extend(['', 'Reversed:'])
            for word, total in report.totals.items():
                files = sum(word in item.replaced for item in report.files)
                lines.append(f'"{word}" has been replaced with "{word[::-1]}": {total} time(s) in {files} file(s)')
        if report.clean_words:
            lines.extend(['', 'Removed:'])
            for word, total in report.removed_totals.items():
                files = sum(word in item.removed for item in report.files)
                lines.append(f'Lines containing "{word}" have been removed: {total} line(s) in {files} file(s)')
        lines.extend(['', 'Select a file to see what changed. Run a scan with all of the words '
                      'to confirm nothing remains.'])
        self.set_details('\n'.join(lines))
        self.select_only_file(len(report.files))

    def select_only_file(self, count):
        """A one-file result has nothing to pick, so show that file's details straight away."""
        if count == 1:
            self.table.selection_set('0')
            self.show_details()

    def poll(self):
        latest = None
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == 'progress':
                latest = value
            elif kind == 'safe_done':
                latest = None
                self.finish_safe(value)
            else:
                latest = None
                self.finish(kind, value)
        if latest:
            self.progress_text.set(f'Inspected {latest[0]} files · {latest[1]}')
        self.scroller.fit()  # status and label text can change height
        self.annotator.refresh(self)
        self.after(100, self.poll)

    def finish(self, kind, value):
        self.running = False
        self.bar.stop()
        self.lock(False)
        self.stop_button.configure(state='disabled')
        if kind == 'error':
            self.state_text.set('Scan Incomplete — Unable To Finish')
            self.status.configure(foreground=self.colors['bad'])
            self.progress_text.set(value)
            messagebox.showerror('Scan Failed', value)
            return
        self.report = value
        self.export_button.configure(state='normal')
        failed = sum(f.status == 'Failed' for f in value.files)
        unscanned = sum(f.status == 'Not Scanned' for f in value.files)
        state = 'Unsafe — Keyword Matches Found' if failed else 'Safe — No Keyword Matches Found'
        if not failed and not value.safe:
            state = 'Scan Incomplete — Some Files Could Not Be Checked'
        if value.cancelled:
            state = 'Scan Incomplete — Cancelled'
        self.state_text.set(state)
        self.status.configure(foreground=self.colors['good' if value.safe else 'bad'])
        self.progress_text.set(f'{len(value.files)} files · {failed} Failed · '
                               f'{unscanned} Not Scanned · {len(value.files) - failed - unscanned} OK')
        for i, item in enumerate(value.files):
            self.table.insert('', 'end', iid=str(i), values=(item.status, item.path,
                              sum(h.count for h in item.found),
                              ', '.join(dict.fromkeys(h.keyword_text for h in item.found))), tags=(item.status,))
        # Keep folder-level inspection failures above the OK files, after matches.
        position = failed + unscanned
        for i, issue in enumerate(value.issues):
            self.table.insert('', position, iid=f'issue-{i}', values=('Not Scanned', issue, ''), tags=('Not Scanned',))
            position += 1
        self.set_details('Scanned:\n' + value.source +
                         '\n\nSelect a failed file to see keyword locations or inspection issues. '
                         'Resolve files manually, then scan again.\n\nScanning never modifies files. '
                         'Reports include matched keyword names and may contain sensitive terms and paths.')
        self.select_only_file(len(value.files))

    def set_details(self, text):
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', text)
        self.detail.configure(state='disabled')

    def show_details(self, _=None):
        selection = self.table.selection()
        if self.safe_report and selection:
            self.show_safe_details(selection[0])
            return
        if not selection or not self.report:
            return
        key = selection[0]
        if key.startswith('issue-'):
            self.set_details('Status: Not Scanned\nReason: ' + self.report.issues[int(key.split('-')[1])])
            return
        item = self.report.files[int(key)]
        reason = {'OK': 'No Keyword Match Found.', 'Failed': 'Keyword Match Found.',
                  'Not Scanned': item.issues[0] if item.issues else 'No Scan Result Was Available.'}[item.status]
        lines = [item.path, '', 'Status: ' + item.status, 'Reason: ' + reason]
        if item.status == 'Not Scanned' and len(item.issues) > 1:
            lines.extend(['', 'Additional Scan Details:'] + item.issues[1:])
        lines.extend(['', 'Keyword Matches:'])
        for hit in item.found:
            keyword = json.dumps(hit.keyword_text, ensure_ascii=False) if hit.keyword_text else f'#{hit.keyword}'
            lines.append(f'Keyword {keyword} · {hit.location} · {hit.count} match(es)')
        if not item.found:
            lines.append('Not Checked.' if item.status == 'Not Scanned' else 'None In Inspected Text.')
        if item.issues and item.status != 'Not Scanned':
            lines.extend(['', 'Scan Notes:'] + item.issues)
        if item.status == 'Failed':
            lines.extend(['', 'Review this file manually, resolve keyword matches, then scan again.'])
        self.set_details('\n'.join(lines))

    def show_safe_details(self, key):
        if key.startswith('issue-'):
            self.set_details('Status: Error\nReason: ' + self.safe_report.issues[int(key.split('-')[1])])
            return
        item = self.safe_report.files[int(key)]
        lines = [item.path, '', 'Status: ' + item.status]
        if item.replaced:
            lines.extend(['', 'Reversed:'])
            lines.extend(f'"{w}" has been replaced with "{w[::-1]}": {n} time(s)' for w, n in item.replaced.items())
        if item.removed:
            lines.extend(['', 'Removed:'])
            lines.extend(f'Lines containing "{w}" have been removed: {n} line(s)' for w, n in item.removed.items())
        if not item.replaced and not item.removed:
            lines.extend(['', 'Nothing changed.'])
        if item.issues:
            lines.extend(['', 'Notes:'] + item.issues)
        self.set_details('\n'.join(lines))

    def export(self):
        current = self.safe_report or self.report
        if not current:
            return
        path = filedialog.asksaveasfilename(title='Save Report Outside Scanned Folder',
                                          defaultextension='.json', initialfile='makeitsafe-report.json' if self.safe_report else 'keyword-report.json',
                                          filetypes=[('JSON report', '*.json')])
        if path:
            try:
                target = Path(path).resolve()
                folder = Path(current.source)
                if target == folder or folder in target.parents:
                    raise ValueError('Save reports outside the scanned folder; reports can contain sensitive paths.')
                current.save(target)
            except Exception as exc:
                messagebox.showerror('Cannot Save Report', str(exc))

    def close(self):
        if not self.save_settings():
            return
        if self.running:
            self.cancel.set()
            self.state_text.set('Cancelling — Waiting For Current File; Folder Is Not Verified')
            self.after(150, self.wait_close)
        else:
            self.destroy()

    def wait_close(self):
        if self.running:
            self.after(150, self.wait_close)
        else:
            self.destroy()


def main():
    set_dpi_awareness()  # before the first window exists
    App().mainloop()


if __name__ == '__main__':
    main()
