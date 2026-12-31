"""Windows Explorer-style folder selection through the Shell Common Item Dialog."""

import ctypes
from ctypes import wintypes
from pathlib import Path
from uuid import UUID


class GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


CLSID_FILE_OPEN_DIALOG = GUID.parse("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
IID_I_FILE_OPEN_DIALOG = GUID.parse("D57C7288-D4AD-4768-BE02-9D969532D960")
IID_I_SHELL_ITEM = GUID.parse("43826D1E-E718-42EE-BC55-A1E261C37BFE")

FOS_NOCHANGEDIR = 0x00000008
FOS_PICKFOLDERS = 0x00000020
FOS_FORCEFILESYSTEM = 0x00000040
FOS_PATHMUSTEXIST = 0x00000800
SIGDN_FILESYSPATH = 0x80058000
HRESULT_CANCELLED = 0x800704C7


def _check_hresult(result):
    if result < 0:
        raise OSError(f"Errore della finestra di Windows (0x{result & 0xFFFFFFFF:08X})")


def _method(interface, slot, result_type, *arg_types):
    vtable = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result_type, ctypes.c_void_p, *arg_types)(vtable[slot])


def _release(interface):
    if interface:
        _method(interface, 2, wintypes.ULONG)(interface)  # IUnknown::Release


def pick_folder(title: str, initial_path: str) -> str | None:
    ole32 = ctypes.windll.ole32
    shell32 = ctypes.windll.shell32
    get_foreground = ctypes.windll.user32.GetForegroundWindow
    get_foreground.restype = wintypes.HWND

    dialog = ctypes.c_void_p()
    initial_item = ctypes.c_void_p()
    selected_item = ctypes.c_void_p()
    selected_path = ctypes.c_void_p()
    long = ctypes.c_long

    _check_hresult(ole32.CoInitializeEx(None, 2))  # COINIT_APARTMENTTHREADED
    try:
        _check_hresult(ole32.CoCreateInstance(
            ctypes.byref(CLSID_FILE_OPEN_DIALOG), None, 1,  # CLSCTX_INPROC_SERVER
            ctypes.byref(IID_I_FILE_OPEN_DIALOG), ctypes.byref(dialog),
        ))

        # IFileDialog methods, in their Windows SDK vtable order.
        options = wintypes.DWORD()
        _check_hresult(_method(dialog, 10, long, ctypes.POINTER(wintypes.DWORD))(dialog, ctypes.byref(options)))
        flags = FOS_NOCHANGEDIR | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST
        _check_hresult(_method(dialog, 9, long, wintypes.DWORD)(dialog, options.value | flags))
        _check_hresult(_method(dialog, 17, long, wintypes.LPCWSTR)(dialog, title))  # SetTitle
        if initial_path and Path(initial_path).is_dir():
            result = shell32.SHCreateItemFromParsingName(
                wintypes.LPCWSTR(initial_path), None,
                ctypes.byref(IID_I_SHELL_ITEM), ctypes.byref(initial_item),
            )
            if result >= 0:
                _check_hresult(_method(dialog, 12, long, ctypes.c_void_p)(dialog, initial_item))  # SetFolder

        result = _method(dialog, 3, long, wintypes.HWND)(dialog, get_foreground())  # Show
        if result & 0xFFFFFFFF == HRESULT_CANCELLED:
            return None
        _check_hresult(result)
        _check_hresult(_method(dialog, 20, long, ctypes.POINTER(ctypes.c_void_p))(dialog, ctypes.byref(selected_item)))  # GetResult
        _check_hresult(_method(selected_item, 5, long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
            selected_item, SIGDN_FILESYSPATH, ctypes.byref(selected_path),
        ))
        return ctypes.wstring_at(selected_path)
    finally:
        if selected_path:
            ole32.CoTaskMemFree(selected_path)
        _release(selected_item)
        _release(initial_item)
        _release(dialog)
        ole32.CoUninitialize()
