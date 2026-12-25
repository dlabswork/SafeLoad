"""Names, roles and values for screen readers.

Tk 8.6 draws its own widgets and tells Windows nothing about them. Windows lets a program annotate its own
windows (MSAA Dynamic Annotation, which UI Automation also reads), so no extra package is needed.
Does nothing on other systems.
"""
import ctypes
import os
import tkinter as tk
import uuid

ROLES = {'TButton': 0x2B, 'TCheckbutton': 0x2C, 'TEntry': 0x2A, 'Text': 0x2A, 'TLabel': 0x29,
         'TNotebook': 0x3C, 'Treeview': 0x21, 'TProgressbar': 0x30}
LIMIT = 4000  # characters of a text box handed to the screen reader
OBJID_CLIENT, CHILDID_SELF, VT_I4, NAME_CHANGE, VALUE_CHANGE = 0xFFFFFFFC, 0, 3, 0x800C, 0x800E


class GUID(ctypes.Structure):
    _fields_ = [('bytes', ctypes.c_ubyte * 16)]

    def __init__(self, text):
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class VARIANT(ctypes.Structure):
    _fields_ = [('vt', ctypes.c_ushort), ('reserved', ctypes.c_ushort * 3),
                ('value', ctypes.c_void_p), ('extra', ctypes.c_void_p)]


NAME = GUID('608d3df8-8128-4aa7-a428-f55e49267291')
ROLE = GUID('cb905ff2-7bd1-4c05-b3c8-e6c241364d70')
VALUE = GUID('123fe443-211a-4615-9527-c45a7e93717a')


def annotation_service():
    """The system IAccPropServices object, or None where it is not available."""
    if os.name != 'nt':
        return None
    try:
        ctypes.windll.ole32.CoInitialize(None)
        pointer = ctypes.c_void_p()
        failed = ctypes.windll.ole32.CoCreateInstance(
            ctypes.byref(GUID('b5f8350b-0548-48b1-a6ee-88bd00b4a5e7')), None, 1,
            ctypes.byref(GUID('6e26e776-04f0-495d-80e4-3330352e3169')), ctypes.byref(pointer))
        return None if failed else pointer
    except OSError:
        return None


class Annotator:
    def __init__(self, names, values=None):
        """names: {widget: fixed name}. values: {widget: function returning the text it shows}."""
        self.names, self.values, self.sent = names, values or {}, {}
        self.service = annotation_service()
        if self.service:
            table = ctypes.cast(self.service, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            window = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, GUID)
            self.set_property = ctypes.WINFUNCTYPE(ctypes.HRESULT, *window, VARIANT)(table[6])
            self.set_text = ctypes.WINFUNCTYPE(ctypes.HRESULT, *window, ctypes.c_wchar_p)(table[7])

    def describe(self, widget):
        """(role, name, value) for one widget; None for parts that need no description."""
        role = ROLES.get(widget.winfo_class())
        if role is None:
            return None
        name = self.names.get(widget)
        if name is None and 'text' in widget.keys():
            name = str(widget.cget('text'))
            variable = str(widget.cget('textvariable')) if 'textvariable' in widget.keys() else ''
            if variable:
                name = str(widget.getvar(variable))
        value = self.values[widget]() if widget in self.values else None
        return role, name or '', None if value is None else value[:LIMIT]

    def refresh(self, root):
        """Annotate every widget whose description changed since the last call."""
        if not self.service:
            return
        pending = [root]
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            try:
                description = self.describe(widget)
                if description is None or self.sent.get(widget) == description:
                    continue
                self.annotate(widget.winfo_id(), description, self.sent.get(widget))
                self.sent[widget] = description
            except (tk.TclError, OSError):
                continue  # closing, or Windows refused: the app works the same without the description

    def annotate(self, handle, description, old):
        role, name, value = description
        target = (self.service, handle, OBJID_CLIENT, CHILDID_SELF)
        self.set_property(*target, ROLE, VARIANT(vt=VT_I4, value=role))
        self.set_text(*target, NAME, name)
        if value is not None:
            self.set_text(*target, VALUE, value)
        if old is not None:
            for event, changed in ((NAME_CHANGE, old[1] != name), (VALUE_CHANGE, old[2] != value)):
                if changed:
                    ctypes.windll.user32.NotifyWinEvent(event, ctypes.c_void_p(handle), -4, CHILDID_SELF)
