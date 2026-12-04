"""Versioned, portable and strictly validated print-sheet templates."""

from __future__ import annotations

import base64
import json
import math
import struct
from fractions import Fraction

from photo_export import MAX_DPI, MAX_OUTPUT_PIXELS, MAX_SIDE_PX, MIN_DPI, calculate_export_size
from print_layout import MARK_STYLES

MAX_TEMPLATE_BYTES = 8_000_000
MAX_LOGO_BYTES = 4_000_000
MAX_LOGO_PIXELS = 4_000_000
MAX_EDITS = 100_000
MAX_MM = MAX_SIDE_PX * 25.4 / MIN_DPI
PAPER_TYPES = frozenset({"driver", "glossy", "matte", "plain"})
SHEET_PRESETS = frozenset({"10x15", "a4", "custom", "4x6", "13x18", "a5", "letter"})


def _number(value, name, minimum, maximum):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not math.isfinite(value) or not minimum <= value <= maximum):
        raise ValueError(f"Шаблон: некорректное значение «{name}».")
    return float(value)


def _integer(value, name, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"Шаблон: некорректное значение «{name}».")
    return value


def _bool(value, name):
    if not isinstance(value, bool):
        raise ValueError(f"Шаблон: некорректное значение «{name}».")
    return value


def _cell(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("Шаблон: некорректный номер ячейки.")
    return [_integer(v, "номер ячейки", 0, MAX_OUTPUT_PIXELS) for v in value]


def validate_logo_png(data: bytes) -> None:
    """Check size and PNG header before Qt is allowed to decode the image."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_LOGO_BYTES:
        raise ValueError("Изображение рекламного блока слишком велико или пусто.")
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("Изображение рекламного блока должно быть PNG.")
    width, height = struct.unpack(">II", data[16:24])
    if not (1 <= width <= MAX_SIDE_PX and 1 <= height <= MAX_SIDE_PX and
            width * height <= MAX_LOGO_PIXELS):
        raise ValueError("Размер изображения рекламного блока превышает допустимый.")
    from PySide6.QtGui import QImage
    image = QImage.fromData(data, "PNG")
    if image.isNull() or image.width() != width or image.height() != height:
        raise ValueError("Не удалось прочитать PNG рекламного блока.")


def validate_template(data):
    """Return a normalized, fully checked copy; never partially apply a file."""
    if not isinstance(data, dict) or data.get("version") != 1 or isinstance(data.get("version"), bool):
        raise ValueError("Неизвестный формат или версия шаблона печати.")
    try:
        sheet, spacing, grid, marks, ad = (data[key] for key in ("sheet", "spacing", "grid", "marks", "advertisement"))
        if not all(isinstance(item, dict) for item in (sheet, spacing, grid, marks, ad)):
            raise ValueError("Шаблон: отсутствуют настройки листа.")
        preset, orientation = sheet["preset"], sheet["orientation"]
        if preset not in SHEET_PRESETS or orientation not in ("portrait", "landscape"):
            raise ValueError("Шаблон: неизвестный формат или ориентация бумаги.")
        checked_sheet = {"preset": preset, "orientation": orientation,
                         "width_mm": _number(sheet["width_mm"], "ширина", 0.01, MAX_MM),
                         "height_mm": _number(sheet["height_mm"], "высота", 0.01, MAX_MM)}
        photo = data.get("photo")
        checked_photo = None
        if photo is not None:
            if not isinstance(photo, dict) or not isinstance(photo.get("format"), dict):
                raise ValueError("Шаблон: некорректный формат фотографии.")
            info = photo["format"]
            name, units = info["name"], info["units"]
            if not isinstance(name, str) or len(name) > 1000 or units not in ("mm", "cm", "in", "px"):
                raise ValueError("Шаблон: некорректный формат фотографии.")
            width = _number(info["width"], "ширина фото", 0.000001, MAX_MM)
            height = _number(info["height"], "высота фото", 0.000001, MAX_MM)
            px_width = _integer(photo["width_px"], "ширина фото в пикселях", 1, MAX_SIDE_PX)
            px_height = _integer(photo["height_px"], "высота фото в пикселях", 1, MAX_SIDE_PX)
            dpi = _integer(photo["dpi"], "PPI", MIN_DPI, MAX_DPI)
            calculate_export_size(px_width, px_height, "px", dpi)
            checked_photo = {"format": {"name": name, "width": width, "height": height, "units": units},
                             "width_px": px_width, "height_px": px_height, "dpi": dpi}
        checked_spacing = {key: _number(spacing[key], key, 0, MAX_MM)
                           for key in ("top", "bottom", "left", "right", "gap_x", "gap_y")}
        rows = _integer(grid["rows"], "строки", 0, MAX_OUTPUT_PIXELS)
        columns = _integer(grid["columns"], "столбцы", 0, MAX_OUTPUT_PIXELS)
        automatic = _bool(grid["automatic"], "автоматически")
        limit = grid["slot_limit"]
        if limit is not None:
            limit = _integer(limit, "число ячеек", 0, MAX_OUTPUT_PIXELS)
        lists = (grid["hidden"], grid["extra"], grid["positions"])
        if any(not isinstance(items, list) or len(items) > MAX_EDITS for items in lists):
            raise ValueError("Шаблон: слишком много изменений ячеек.")
        hidden = [_cell(key) for key in lists[0]]
        extra = [_cell(key) for key in lists[1]]
        if len({tuple(x) for x in hidden}) != len(hidden) or len({tuple(x) for x in extra}) != len(extra):
            raise ValueError("Шаблон: повторяющаяся ячейка.")
        positions = []
        seen = set()
        for item in lists[2]:
            if not isinstance(item, list) or len(item) != 6:
                raise ValueError("Шаблон: некорректная позиция фото.")
            row, col = _cell(item[:2])
            nums = [_integer(item[i], "координата", 0 if i in (2, 4) else 1, 1_000_000_000)
                    for i in range(2, 6)]
            x, y = Fraction(nums[0], nums[1]), Fraction(nums[2], nums[3])
            if x > MAX_MM / 25.4 or y > MAX_MM / 25.4 or (row, col) in seen:
                raise ValueError("Шаблон: некорректная или повторная позиция фото.")
            seen.add((row, col))
            positions.append([row, col, x.numerator, x.denominator, y.numerator, y.denominator])
        checked_grid = {"automatic": automatic, "rows": rows, "columns": columns,
                        "slot_limit": limit, "hidden": hidden, "extra": extra, "positions": positions}
        enabled, style = _bool(marks["enabled"], "метки"), marks["style"]
        if style not in MARK_STYLES - {"none"}:
            raise ValueError("Шаблон: неизвестный вид меток.")
        rotation = _bool(data["rotation"], "поворот")
        paper_type = data["paper_type"]
        if paper_type not in PAPER_TYPES:
            raise ValueError("Шаблон: неизвестный тип бумаги.")
        text = ad["text"]
        if not isinstance(text, str) or len(text) > 4000:
            raise ValueError("Шаблон: некорректный текст рекламного блока.")
        logo = ad["logo_png"]
        if not isinstance(logo, str) or len(logo) > (MAX_LOGO_BYTES * 4 // 3 + 8):
            raise ValueError("Шаблон: некорректное изображение рекламного блока.")
        logo_bytes = base64.b64decode(logo, validate=True) if logo else b""
        if logo_bytes:
            validate_logo_png(logo_bytes)
        checked_ad = {
            "enabled": _bool(ad["enabled"], "рекламный блок"),
            "x_mm": _number(ad["x_mm"], "положение X", 0, MAX_MM),
            "y_mm": _number(ad["y_mm"], "положение Y", 0, MAX_MM),
            "width_mm": _number(ad["width_mm"], "ширина блока", 0.01, MAX_MM),
            "height_mm": _number(ad["height_mm"], "высота блока", 0.01, MAX_MM),
            "font_pt": _number(ad["font_pt"], "шрифт", 1, 200),
            "text": text, "logo_png": base64.b64encode(logo_bytes).decode("ascii"),
        }
        if checked_ad["enabled"] and not text.strip() and not logo_bytes:
            raise ValueError("Шаблон: рекламный блок пуст.")
    except (KeyError, TypeError, OverflowError, UnicodeError) as error:
        raise ValueError("Шаблон неполон или содержит некорректные данные.") from error
    except base64.binascii.Error as error:
        raise ValueError("Шаблон: повреждено изображение рекламного блока.") from error
    return {"version": 1, "sheet": checked_sheet, "photo": checked_photo, "spacing": checked_spacing,
            "grid": checked_grid, "marks": {"enabled": enabled, "style": style},
            "rotation": rotation, "paper_type": paper_type, "advertisement": checked_ad}


def encode_template(data) -> bytes:
    checked = validate_template(data)
    result = (json.dumps(checked, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(result) > MAX_TEMPLATE_BYTES:
        raise ValueError("Шаблон превышает допустимый размер.")
    return result


def decode_template(raw: bytes):
    if not isinstance(raw, bytes) or len(raw) > MAX_TEMPLATE_BYTES:
        raise ValueError("Шаблон превышает допустимый размер.")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Не удалось прочитать JSON шаблона.") from error
    return validate_template(data)
