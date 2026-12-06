"""Упаковка Windows onedir-сборки PhotoStudio в portable ZIP и расчёт SHA-256.

Использование:
    python build_tools/package_portable_zip.py dist/PhotoStudio dist/PhotoStudio-win64-portable.zip
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence


@dataclass(frozen=True)
class PackageResult:
    zip_path: Path
    sha256_path: Path
    sha256: str
    file_count: int
    zip_size: int


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def package_portable_zip(
    bundle_dir: str | Path,
    output_zip: str | Path,
    *,
    root_name: Optional[str] = None,
) -> PackageResult:
    src = Path(bundle_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"Каталог сборки не найден: {src}")
    exe = src / "PhotoStudio.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"В каталоге сборки отсутствует PhotoStudio.exe: {exe}")

    dest = Path(output_zip).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = dest.with_name(f".{dest.name}.tmp")
    top_dir = root_name or src.name

    files = sorted(p for p in src.rglob("*") if p.is_file())
    if not files:
        raise ValueError(f"Каталог сборки пуст: {src}")

    with zipfile.ZipFile(
        tmp_zip, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as zf:
        for file_path in files:
            rel = file_path.relative_to(src).as_posix()
            arcname = f"{top_dir}/{rel}"
            zf.write(file_path, arcname=arcname)

    with zipfile.ZipFile(tmp_zip, mode="r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(f"Повреждённая запись в архиве: {bad}")
        expected_exe = f"{top_dir}/PhotoStudio.exe"
        if expected_exe not in zf.namelist():
            raise ValueError(f"В архиве отсутствует {expected_exe}")

    os.replace(tmp_zip, dest)

    digest = sha256_file(dest)
    sha_path = dest.with_name(f"{dest.name}.sha256")
    tmp_sha = sha_path.with_name(f".{sha_path.name}.tmp")
    tmp_sha.write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
    os.replace(tmp_sha, sha_path)

    return PackageResult(
        zip_path=dest,
        sha256_path=sha_path,
        sha256=digest,
        file_count=len(files),
        zip_size=dest.stat().st_size,
    )


def _configure_stdio_utf8() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(
        description="Создать portable ZIP и .sha256 для Windows onedir-сборки PhotoStudio."
    )
    parser.add_argument("bundle_dir", help="Путь к каталогу сборки (например, dist/PhotoStudio)")
    parser.add_argument(
        "output_zip",
        help="Путь к итоговому ZIP-файлу (например, dist/PhotoStudio-win64-portable.zip)",
    )
    parser.add_argument(
        "--root-name",
        default=None,
        help="Имя корневой папки внутри ZIP (по умолчанию совпадает с именем bundle_dir)",
    )
    args = parser.parse_args(argv)
    result = package_portable_zip(
        args.bundle_dir, args.output_zip, root_name=args.root_name
    )
    print(f"ZIP: {result.zip_path} ({result.zip_size} B, {result.file_count} files)")
    print(f"SHA256: {result.sha256} ({result.sha256_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
