"""Exercise Win32 HBITMAP conversion and pointer-sized DC signatures with fakes."""
import ctypes
from ctypes import wintypes
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

try:
    from PySide6.QtGui import QImage
except ImportError as error:
    DEPENDENCY_ERROR = str(error)
else:
    DEPENDENCY_ERROR = None


class FakeFunction:
    def __init__(self, callback=lambda *args: 1):
        self.callback = callback
        self.argtypes = None
        self.restype = ctypes.c_int  # ctypes' default if a signature is omitted
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.callback(*args)


class FakeLibrary:
    def __init__(self):
        self.functions = {}

    def __getattr__(self, name):
        if name not in self.functions:
            self.functions[name] = FakeFunction()
        return self.functions[name]


@unittest.skipIf(DEPENDENCY_ERROR is not None, DEPENDENCY_ERROR)
class ThumbnailWinApiTests(unittest.TestCase):
    def test_bitmap_conversion_preserves_pointer_sized_device_context(self):
        libraries = {name: FakeLibrary() for name in ("shell32", "ole32", "gdi32", "user32")}
        handle = 0x12345678ABCDEF00
        user32, gdi32 = libraries["user32"], libraries["gdi32"]
        get_dc = user32.GetDC
        get_dc.callback = lambda *_: handle if get_dc.restype is wintypes.HDC else ctypes.c_int(handle).value

        class Bitmap(ctypes.Structure):
            _fields_ = [
                ("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long),
                ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                ("bmPlanes", ctypes.c_ushort), ("bmBitsPixel", ctypes.c_ushort),
                ("bmBits", ctypes.c_void_p),
            ]

        def get_object(_bitmap, _size, pointer):
            bitmap = ctypes.cast(pointer, ctypes.POINTER(Bitmap)).contents
            bitmap.bmWidth, bitmap.bmHeight = 2, 2
            bitmap.bmPlanes, bitmap.bmBitsPixel = 1, 32
            return ctypes.sizeof(Bitmap)

        def get_dibits(dc, _bitmap, _start, lines, buffer, _info, _colors):
            self.assertEqual(dc, handle)
            ctypes.memmove(buffer, bytes((0, 0, 255, 255)) * 4, 16)  # opaque red BGRA
            return lines

        gdi32.GetObjectW.callback = get_object
        gdi32.GetDIBits.callback = get_dibits
        module_path = Path(__file__).resolve().parents[1] / "thumbnail_provider.py"
        spec = importlib.util.spec_from_file_location("fake_win_thumbnail_provider", module_path)
        provider = importlib.util.module_from_spec(spec)
        with patch.object(sys, "platform", "win32"), \
             patch.object(ctypes, "WinDLL", side_effect=lambda name, **_: libraries[name], create=True):
            spec.loader.exec_module(provider)
            self.assertIs(provider.user32.GetDC.restype, wintypes.HDC)
            self.assertEqual(provider.user32.ReleaseDC.argtypes, [wintypes.HWND, wintypes.HDC])
            self.assertEqual(provider.gdi32.DeleteObject.argtypes, [wintypes.HGDIOBJ])
            image = provider._bitmap_to_qimage(wintypes.HBITMAP(7))
        self.assertIsInstance(image, QImage)
        self.assertEqual((image.width(), image.height()), (2, 2))
        self.assertEqual(image.pixelColor(0, 0).getRgb(), (255, 0, 0, 255))
        self.assertEqual(provider.user32.ReleaseDC.calls[-1], (None, handle))

    def test_shell_returns_thumbnails_not_generic_file_icons(self):
        libraries = {name: FakeLibrary() for name in ("shell32", "ole32", "gdi32", "user32")}
        module_path = Path(__file__).resolve().parents[1] / "thumbnail_provider.py"
        spec = importlib.util.spec_from_file_location("fake_win_thumbnail_provider", module_path)
        provider = importlib.util.module_from_spec(spec)
        interface, bitmap = ctypes.c_void_p(123), wintypes.HBITMAP(7)
        image = QImage(2, 2, QImage.Format.Format_ARGB32)
        with patch.object(sys, "platform", "win32"), \
             patch.object(ctypes, "WinDLL", side_effect=lambda name, **_: libraries[name], create=True):
            spec.loader.exec_module(provider)
            with patch.object(provider, "_get_shell_image_factory", return_value=interface), \
                 patch.object(provider, "_get_hbitmap", side_effect=[None, bitmap]) as get_image, \
                 patch.object(provider, "_bitmap_to_qimage", return_value=image), \
                 patch.object(provider, "_release_interface") as release:
                result = provider.get_thumbnail(str(module_path), 60, 60)
            self.assertIs(result, image)
            self.assertEqual([call.args[3] for call in get_image.call_args_list],
                             [provider.SIIGBF_INCACHEONLY | provider.SIIGBF_THUMBNAILONLY,
                              provider.SIIGBF_THUMBNAILONLY])
            release.assert_called_once_with(interface)
            self.assertEqual(provider.gdi32.DeleteObject.calls[-1], (bitmap,))
            self.assertEqual(len(provider.ole32.CoUninitialize.calls), 1)
