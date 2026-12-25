import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from tkinter import ttk
import zipfile

import app
from scanner import Plan, make_safe_folder, safe_xml

ROOT = Path(__file__).resolve().parents[1]


class StructuralAttributeTests(unittest.TestCase):
    def test_reversing_keeps_cell_type_and_xml_space(self):
        sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 '<sheetData><row r="1"><c r="A1" t="inlineStr"><is>'
                 '<t xml:space="preserve">serve the line </t></is></c></row></sheetData></worksheet>')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'book.xlsx'
            with zipfile.ZipFile(path, 'w') as package:
                package.writestr('xl/workbook.xml', '<workbook/>')
                package.writestr('xl/worksheets/sheet1.xml', sheet)
            make_safe_folder(path, Plan('line, serve'))
            with zipfile.ZipFile(path) as package:
                written = package.read('xl/worksheets/sheet1.xml').decode()
        self.assertIn('t="inlineStr"', written)
        self.assertIn('xml:space="preserve"', written)
        self.assertIn('>evres the enil </t>', written)


@unittest.skipUnless(os.name == 'nt', 'NTFS alternate data streams')
class DownloadedMarkTests(unittest.TestCase):
    def test_rewrite_keeps_mark_and_notes_other_streams(self):
        mark = b'[ZoneTransfer]\r\nZoneId=3\r\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'download.txt'
            path.write_text('git')
            Path(f'{path}:Zone.Identifier').write_bytes(mark)
            Path(f'{path}:extra').write_bytes(b'x')
            item = make_safe_folder(path, Plan('git')).files[0]
            self.assertEqual(path.read_text(), 'tig')
            self.assertEqual(Path(f'{path}:Zone.Identifier').read_bytes(), mark)
            self.assertFalse(os.path.exists(f'{path}:extra'))
        self.assertEqual(item.status, 'Processed')
        self.assertTrue(any('not copied' in note and ':extra' in note for note in item.issues), item.issues)


@unittest.skipUnless(os.name == 'nt', 'Windows DPI awareness')
class DpiTests(unittest.TestCase):
    def test_startup_sets_awareness(self):
        code = ('import ctypes, app\n'
                'class Window:\n'
                '    def mainloop(self): pass\n'
                'app.App = Window\n'
                'app.main()\n'
                'value = ctypes.c_int()\n'
                'ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(value))\n'
                'print(value.value)\n')
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.stdout.strip(), '1', result.stderr)

    def test_awareness_fails_quietly(self):
        with patch('ctypes.windll', None, create=True):
            app.set_dpi_awareness()

    def test_pixel_sizes_follow_display_scale(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(app.App, 'winfo_fpixels', return_value=144.0):
            window = app.App(Path(directory) / 'settings.json')
            try:
                window.withdraw()
                self.assertEqual(int(ttk.Style(window).lookup('Treeview', 'rowheight')), 44)
            finally:
                window.destroy()


class FormattingWordTests(unittest.TestCase):
    def test_keeps_schema_words_and_still_reverses_user_text(self):
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
               'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:x="urn:custom">'
               '<w:u w:val="single"/><a:prstGeom prst="line"/>'
               '<w:alias w:val="single"/><w:u x:val="single"/><x:u val="single"/>'
               '<x:item t="single" space="single"/><w:u w:val="single line"/></w:document>')
        written = safe_xml(xml.encode(), Plan('single, line'))[0].decode()
        for kept in ('<w:u w:val="single"/>', 'prst="line"'):
            self.assertIn(kept, written)
        for reversed_ in ('<w:alias w:val="elgnis"/>', '<w:u x:val="elgnis"/>', '<x:u val="elgnis"/>',
                          '<x:item t="elgnis" space="elgnis"/>', '<w:u w:val="elgnis enil"/>'):
            self.assertIn(reversed_, written)

    def test_keeps_every_shape_name_and_language_tag(self):
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
               'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:x="urn:custom">'
               '<a:prstGeom prst="flowChartMagneticDisk"/><a:rPr lang="en-US" altLang="hi-IN"/>'
               '<w:lang w:val="en-US" w:eastAsia="ja-JP" w:bidi="ar-SA"/>'
               '<x:lang val="en-US"/><a:rPr lang="us disk"/></w:document>')
        written = safe_xml(xml.encode(), Plan('us, disk, in, sa'))[0].decode()
        for kept in ('prst="flowChartMagneticDisk"', 'lang="en-US" altLang="hi-IN"',
                     'w:val="en-US" w:eastAsia="ja-JP" w:bidi="ar-SA"'):
            self.assertIn(kept, written)
        self.assertIn('<x:lang val="en-SU"/>', written)
        self.assertIn('lang="su ksid"', written)


    def test_keeps_theme_references_and_renames_styles_consistently(self):
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
               '<w:color w:themeColor="accent1"/><w:rFonts w:asciiTheme="minorHAnsi"/>'
               '<w:style w:styleId="minorNote"/><w:pStyle w:val="minorNote"/></w:document>')
        written = safe_xml(xml.encode(), Plan('minor, accent'))[0].decode()
        for kept in ('w:themeColor="accent1"', 'w:asciiTheme="minorHAnsi"'):
            self.assertIn(kept, written)
        self.assertIn('w:styleId="ronimNote"', written)
        self.assertIn('<w:pStyle w:val="ronimNote"/>', written)


    def test_keeps_enumerated_values_from_the_office_schemas(self):
        xml = ('<root xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
               'xmlns:wp="http://purl.oclc.org/ooxml/drawingml/wordprocessingDrawing" '
               'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
               'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:x="urn:custom">'
               '<c:barDir val="col"/><c:legendPos val="b"/><c:grouping val="clustered"/>'
               '<wp:align>center</wp:align><a:fld type="datetimeFigureOut"><a:t>center col</a:t></a:fld>'
               '<v:stroke dashstyle="dash" joinstyle="miter"/>'
               '<c:v>center col</c:v><x:align>center</x:align><x:barDir val="col"/></root>')
        written = safe_xml(xml.encode(), Plan('col, cluster, center, date, dash, miter'))[0].decode()
        for kept in ('barDir val="col"', 'val="clustered"', '<wp:align>center</wp:align>',
                     'type="datetimeFigureOut"', 'joinstyle="miter"'):
            self.assertIn(kept, written)
        for reversed_ in ('<a:t>retnec loc</a:t>', '<c:v>retnec loc</c:v>', '<x:align>retnec</x:align>',
                          '<x:barDir val="loc"/>'):
            self.assertIn(reversed_, written)


@unittest.skipUnless(os.name == 'nt', 'Windows permissions')
class PermissionTests(unittest.TestCase):
    def acl(self, path):
        saved = path.parent / 'acl.txt'
        subprocess.run(['icacls', str(path), '/save', str(saved)], check=True, capture_output=True)
        return saved.read_text(encoding='utf-16-le').splitlines()[1]

    def test_rewrite_keeps_explicit_and_inherited_permissions(self):
        who = subprocess.run(['whoami'], check=True, capture_output=True, text=True).stdout.strip()
        for change in (['/inheritance:r', '/grant:r', who + ':F'], ['/grant', '*S-1-1-0:R'], []):
            with self.subTest(change=change[:1]), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'private.txt'
                path.write_text('git')
                if change:
                    subprocess.run(['icacls', str(path), *change], check=True, capture_output=True)
                before = self.acl(path)
                item = make_safe_folder(path, Plan('git')).files[0]
                self.assertEqual((item.status, item.issues), ('Processed', []))
                self.assertEqual(self.acl(path), before)

    def test_uncopied_permissions_are_noted(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('scanner.copy_permissions', side_effect=PermissionError('denied')):
            path = Path(directory) / 'private.txt'
            path.write_text('git')
            item = make_safe_folder(path, Plan('git')).files[0]
            self.assertEqual(path.read_text(), 'tig')
        self.assertTrue(any('permissions could not be copied' in note for note in item.issues), item.issues)


@unittest.skipUnless(os.name == 'nt', 'Windows screen reader annotations')
class ScreenReaderTests(unittest.TestCase):
    def test_every_control_is_named_for_screen_readers(self):
        with tempfile.TemporaryDirectory() as directory:
            window = app.App(Path(directory) / 'settings.json')
            window.withdraw()
            try:
                window.update()
                window.table.insert('', 'end', iid='0', values=('Failed', 'a.txt', 1, 'git'))
                window.table.selection_set('0')
                window.annotator.refresh(window)
                described = window.annotator.sent
                self.assertFalse([str(w) for w, (_, name, _value) in described.items() if not name])
                self.assertEqual(described[window.source_entry][1], 'Folder Or File')
                self.assertEqual(described[window.scan_button][1], 'Scan Folder')
                self.assertEqual(described[window.table][2], 'Failed, a.txt, 1, git')
            finally:
                for callback in window.tk.call('after', 'info'):
                    window.after_cancel(callback)
                window.destroy()

    def test_both_palettes_define_the_same_colours(self):
        self.assertEqual(set(app.LIGHT), set(app.DARK))

if __name__ == '__main__':
    unittest.main()
