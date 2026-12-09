"""ctypes client for PhotoStudio's mandatory GEGL Warp bridge ABI v2.

A private runtime can be selected with PHOTOSTUDIO_GEGL_ROOT. In a packaged
Windows build the default is the sibling ``gegl-runtime`` directory.
"""
from __future__ import annotations

import ctypes
import logging
import os
from collections import OrderedDict
import platform
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np

ABI_VERSION = 2
STATUS_OK = 0
STATUS_INVALID_ARGUMENT = 1
STATUS_UNAVAILABLE = 2
STATUS_GEGL_FAILURE = 3
STATUS_BUFFER_TOO_SMALL = 4


class Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float)]


class Stroke(ctypes.Structure):
    _fields_ = [
        ("points", ctypes.POINTER(Point)),
        ("point_count", ctypes.c_uint32),
        ("radius_px", ctypes.c_float),
        # Signed percentage, not the UI's historical pixel displacement.
        ("strength_percent", ctypes.c_float),
    ]


class Protection(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float),
                ("radius_px", ctypes.c_float)]


_LOG = logging.getLogger(__name__)
_diagnostics = None
_lock = threading.RLock()
_process_lock = threading.RLock()
_lib = None
_load_error: Optional[str] = None
_dll_handles = []
_dll_directory_handles = []
_field_cache = OrderedDict()
_FIELD_CACHE_LIMIT_BYTES = 256 * 1024 * 1024
_FIELD_CACHE_MAX_ENTRIES = 4
_probe_done = False


def _record_diagnostic(event: str, **fields) -> None:
    global _diagnostics
    try:
        if _diagnostics is None:
            from diagnostics import PhotoDiagnostics
            _diagnostics = PhotoDiagnostics()
        _diagnostics.event(event, **fields)
    except Exception:
        pass


def _runtime_root() -> Path:
    configured = os.environ.get("PHOTOSTUDIO_GEGL_ROOT")
    if configured:
        return Path(configured).expanduser().resolve()
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        candidates = [app_dir / "gegl-runtime"]
        frozen_root = getattr(sys, "_MEIPASS", None)
        if frozen_root:
            candidates.append(Path(frozen_root) / "gegl-runtime")
        return next((path for path in candidates if path.is_dir()), candidates[0])
    return Path(__file__).resolve().parent / "gegl-runtime"


def _runtime_dirs(base: Path) -> list[Path]:
    base = Path(base).expanduser().resolve()
    candidates = [base, base / "bin", base / "lib", base / "lib" / "gegl-0.4",
                  base / "lib" / "babl-0.1", base / "lib" / "gdk-pixbuf-2.0" / "2.10.0" / "loaders"]
    return [p for p in candidates if p.is_dir()]


def _check_windows_pe_architecture(path: Path) -> None:
    """Fail early with a useful error when bridge PE bitness mismatches Python."""
    with path.open("rb") as dll:
        dos = dll.read(64)
        if len(dos) < 64 or dos[:2] != b"MZ":
            raise OSError("GEGL bridge is not a valid Windows PE DLL")
        pe_offset = struct.unpack_from("<I", dos, 0x3C)[0]
        dll.seek(pe_offset)
        header = dll.read(6)
    if len(header) < 6 or header[:4] != b"PE\0\0":
        raise OSError("GEGL bridge has an invalid PE signature")
    machine = struct.unpack_from("<H", header, 4)[0]
    machine_names = {0x014C: "x86", 0x8664: "x86-64", 0xAA64: "ARM64"}
    dll_arch = machine_names.get(machine, f"unknown PE machine 0x{machine:04x}")
    native = platform.machine().lower()
    if "arm64" in native or "aarch64" in native:
        process_arch = "ARM64"
        expected = 0xAA64
    elif struct.calcsize("P") == 8:
        process_arch = "x86-64"
        expected = 0x8664
    else:
        process_arch = "x86"
        expected = 0x014C
    if machine != expected:
        raise OSError(f"GEGL bridge architecture is {dll_arch}, but Python process is {process_arch}")


def _set_signatures(lib) -> None:
    lib.ps_gegl_warp_abi_version_v2.argtypes = []
    lib.ps_gegl_warp_abi_version_v2.restype = ctypes.c_uint32
    lib.ps_gegl_warp_process_v2.argtypes = [
        ctypes.POINTER(ctypes.c_uint8), ctypes.c_int32, ctypes.c_int32, ctypes.c_int32,
        ctypes.POINTER(Stroke), ctypes.c_uint32,
        ctypes.POINTER(Protection), ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint8), ctypes.c_int32,
        ctypes.POINTER(ctypes.c_float), ctypes.c_int32,
        ctypes.POINTER(ctypes.c_char), ctypes.c_uint32,
    ]
    lib.ps_gegl_warp_process_v2.restype = ctypes.c_int32
    lib.ps_gegl_warp_last_error_v2.argtypes = [ctypes.POINTER(ctypes.c_char), ctypes.c_uint32]
    lib.ps_gegl_warp_last_error_v2.restype = ctypes.c_int32


def _load_library():
    global _lib, _load_error
    with _lock:
        if _lib is not None:
            return _lib
        if _load_error is not None:
            return None
        bridge_name = "photostudio_gegl_warp.dll" if os.name == "nt" else "libphotostudio_gegl_warp.so"
        bridge_value = os.environ.get("PHOTOSTUDIO_GEGL_BRIDGE")
        root = _runtime_root()
        bridge = Path(bridge_value).expanduser() if bridge_value else root / "bin" / bridge_name
        if not bridge.is_file():
            _load_error = f"GEGL bridge not found: {bridge}"
            return None
        dirs = _runtime_dirs(root)
        try:
            if os.name == "nt":
                _check_windows_pe_architecture(bridge)
                # Windows 3.8+: keep these handles alive so dependent runtime
                # DLLs resolve without changing the process/system PATH.
                if not hasattr(os, "add_dll_directory"):
                    raise OSError("Python runtime has no os.add_dll_directory support")
                _dll_directory_handles.extend(os.add_dll_directory(str(d)) for d in dirs)
                # GEGL/Babl read plugin paths during initialization. Initialize
                # via the ABI handshake while private values are in scope.
                old_gegl, old_babl = os.environ.get("GEGL_PATH"), os.environ.get("BABL_PATH")
                os.environ["GEGL_PATH"] = str(root / "lib" / "gegl-0.4")
                os.environ["BABL_PATH"] = str(root / "lib" / "babl-0.1")
                try:
                    for dll in ("libglib-2.0-0.dll", "libgobject-2.0-0.dll",
                                "libbabl-0.1-0.dll", "libgegl-0.4-0.dll"):
                        for directory in dirs:
                            candidate = directory / dll
                            if candidate.is_file():
                                _dll_handles.append(ctypes.WinDLL(str(candidate)))
                                break
                    # Bridge exports extern "C" cdecl functions. CDLL is
                    # required for 32-bit correctness (WinDLL assumes stdcall).
                    lib = ctypes.CDLL(str(bridge))
                    _set_signatures(lib)
                    abi = lib.ps_gegl_warp_abi_version_v2()
                finally:
                    if old_gegl is None:
                        os.environ.pop("GEGL_PATH", None)
                    else:
                        os.environ["GEGL_PATH"] = old_gegl
                    if old_babl is None:
                        os.environ.pop("BABL_PATH", None)
                    else:
                        os.environ["BABL_PATH"] = old_babl
                if abi != ABI_VERSION:
                    raise RuntimeError("GEGL bridge ABI version mismatch (expected v2)")
            else:
                lib = ctypes.CDLL(str(bridge))
                _set_signatures(lib)
                abi = lib.ps_gegl_warp_abi_version_v2()
                if abi != ABI_VERSION:
                    raise RuntimeError("GEGL bridge ABI version mismatch (expected v2)")
            _lib = lib
        except Exception as exc:  # Caller surfaces this as a mandatory-backend failure.
            _load_error = f"Unable to initialize GEGL Warp backend: {exc}"
            return None
        return _lib


def availability() -> tuple[bool, str]:
    """Load and exercise GEGL and both required operations once per process."""
    global _probe_done, _load_error, _lib
    with _lock:
        lib = _load_library()
        if lib is None:
            return False, _load_error or "unavailable"
        if not _probe_done:
            try:
                h = w = 16
                _yy, xx = np.mgrid[:h, :w]
                probe = np.zeros((h, w, 4), dtype=np.uint8)
                probe[..., 0] = xx * 16
                probe[..., 3] = 255
                _out, field = process_rgba(probe, {
                    "strokes": [{"points": [[2.0, 8.0], [13.0, 8.0]],
                                 "radius": 5.0, "strength": 35.0}],
                    "protection": [],
                })
                if field.shape != (h, w, 2) or not np.isfinite(field).all() or not np.any(field):
                    raise RuntimeError("GEGL Warp probe returned no finite displacement")
                _probe_done = True
            except Exception as exc:
                _load_error = f"GEGL Warp initialization/probe failed: {exc}"
                _lib = None
                return False, _load_error
        return True, "GEGL Warp ABI v2 runtime probe passed"


def _validated_recipe(recipe: dict):
    stroke_refs = []
    strokes = []
    source_strokes = recipe.get("strokes", ())
    source_zones = recipe.get("protection", ())
    if len(source_strokes) > 100000 or len(source_zones) > 100000:
        raise ValueError("Too many strokes or protection regions")
    total_points = 0
    for data in source_strokes:
        points = data.get("points")
        if points is None:
            raise ValueError(
                "Unsupported warp recipe: strokes must be ordered GEGL polyline paths"
            )
        if len(points) < 2:
            continue
        p = np.asarray(points, dtype=np.float32)
        if p.ndim != 2 or p.shape[1] != 2 or not np.isfinite(p).all():
            raise ValueError("A stroke must contain at least two finite XY points")
        if len(p) > 1000000 or np.any(np.abs(p) > 1.0e7):
            raise ValueError("Stroke point count or coordinate magnitude exceeds supported limits")
        total_points += len(p)
        if total_points > 5000000:
            raise ValueError("Total stroke point count exceeds supported limits")
        radius = float(data.get("radius", 40.0))
        user_strength = float(data.get("strength", 20.0))
        if not np.isfinite(radius) or radius <= 0 or radius > 5000 or not np.isfinite(user_strength):
            raise ValueError("Stroke radius/strength must be finite; radius must be in (0, 5000]")
        # UI intensity ranges 1..60 and historically represented pixels. Map
        # separately into GEGL's signed percent range, retaining Alt reversal.
        strength_percent = max(-100.0, min(100.0, user_strength * (100.0 / 60.0)))
        arr = (Point * len(p))(*(Point(float(x), float(y)) for x, y in p))
        stroke_refs.append(arr)
        strokes.append(Stroke(arr, len(p), radius, strength_percent))
    protection = []
    for zone in source_zones:
        x, y, r = float(zone["x"]), float(zone["y"]), float(zone.get("radius", 40.0))
        if (not np.isfinite([x, y, r]).all() or r <= 0 or r > 32768
                or abs(x) > 1.0e7 or abs(y) > 1.0e7):
            raise ValueError("Protection zones need finite coordinates and radius in (0, 32768]")
        protection.append(Protection(x, y, r))
    stroke_array = (Stroke * len(strokes))(*strokes)
    prot_array = (Protection * len(protection))(*protection)
    return stroke_refs, stroke_array, prot_array


def _fingerprint(recipe, width, height):
    return (int(width), int(height), repr((recipe or {}).get("strokes", ())),
            repr((recipe or {}).get("protection", ())))


def _remember_field(key, field):
    if field.nbytes > _FIELD_CACHE_LIMIT_BYTES:
        with _lock:
            _field_cache.clear()
        return
    with _lock:
        _field_cache[key] = field.copy()
        _field_cache.move_to_end(key)
        while (len(_field_cache) > _FIELD_CACHE_MAX_ENTRIES
               or sum(value.nbytes for value in _field_cache.values()) > _FIELD_CACHE_LIMIT_BYTES):
            _field_cache.popitem(last=False)


def process_rgba(rgba: np.ndarray, recipe: dict, *, diagnostic: bool = False):
    """Run finished user strokes; return RGBA uint8 and map-relative float2 field."""
    started = time.perf_counter()
    lib = _load_library()
    if lib is None:
        raise RuntimeError(_load_error or "GEGL backend unavailable")
    pixels = np.ascontiguousarray(rgba, dtype=np.uint8)
    if pixels.ndim != 3 or pixels.shape[2] != 4:
        raise ValueError("Input must be HxWx4 RGBA")
    height, width = pixels.shape[:2]
    if not (0 < width <= 32768 and 0 < height <= 32768) or width * height > 50_000_000:
        raise ValueError("Image dimensions out of supported bounds (maximum 50 million pixels)")
    inp = np.ascontiguousarray(pixels)
    out = np.empty_like(inp)
    field = np.empty((height, width, 2), dtype=np.float32)
    refs, stroke_array, prot_array = _validated_recipe(recipe or {})
    message = ctypes.create_string_buffer(2048)
    with _process_lock:
        status = lib.ps_gegl_warp_process_v2(
            inp.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)), width, height, int(inp.strides[0]),
            stroke_array, len(stroke_array), prot_array, len(prot_array),
            out.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)), int(out.strides[0]),
            field.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), int(field.strides[0]),
            message, len(message),
        )
    if status != STATUS_OK:
        detail = message.value.decode("utf-8", "replace") or f"bridge status {status}"
        raise RuntimeError(f"GEGL Warp v2 failed ({status}): {detail}")
    if not np.isfinite(field).all():
        raise RuntimeError("GEGL bridge returned non-finite displacement values")
    _remember_field(_fingerprint(recipe, width, height), field)
    if diagnostic:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        stroke_count = len((recipe or {}).get("strokes", ()))
        _LOG.info(
            "GEGL Warp ABI v2 processed image successfully: %dx%d, %d strokes, %.2f ms",
            width, height, stroke_count, elapsed_ms,
        )
        _record_diagnostic(
            "warp.gegl_processed", width=width, height=height,
            strokes=stroke_count, elapsed_ms=elapsed_ms, backend="GEGL ABI v2",
        )
    return out, field


def displacement_for_recipe(recipe: dict, width: int, height: int) -> np.ndarray:
    key = _fingerprint(recipe, width, height)
    with _lock:
        cached = _field_cache.get(key)
        if cached is not None:
            _field_cache.move_to_end(key)
    if cached is not None:
        return cached
    # The float2 map is independent of source pixels, but the ABI returns it
    # alongside map-relative RGBA output. Use a carrier only when a caller asks
    # for coordinates before the image-render cache has been populated.
    carrier = np.zeros((height, width, 4), dtype=np.uint8)
    carrier[:, :, 3] = 255
    _, field = process_rgba(carrier, recipe)
    return field


def clear_cache():
    with _lock:
        _field_cache.clear()


def _reset_for_tests():
    global _lib, _load_error, _dll_handles, _dll_directory_handles, _probe_done
    _lib = None
    _load_error = None
    _probe_done = False
    _dll_handles = []
    for handle in _dll_directory_handles:
        try:
            handle.close()
        except Exception:
            pass
    _dll_directory_handles = []
    clear_cache()
