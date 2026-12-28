#!/usr/bin/env python3
"""Validate QGIS plugin sources and the packaged release zip."""

from __future__ import annotations

import argparse
import ast
import configparser
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

PLUGIN_DIRNAME = "italy_inspire_cadastre_downloader"
VERSION_RE = re.compile(r"^\d+\.\d+(\.\d+)?$")

REQUIRED_METADATA = (
    "name",
    "qgisMinimumVersion",
    "description",
    "version",
    "author",
    "email",
)

REQUIRED_FILES = (
    "__init__.py",
    "metadata.txt",
    "Italy_Inspire_Cadastre_Downloader.py",
    "Italy_Inspire_Cadastre_Downloader_dialog.py",
    "Italy_Inspire_Cadastre_Downloader_dialog_base.ui",
    "resources.py",
    "LICENSE",
    "icons/icon.png",
    "i18n/ItalyInspireCadastreDownloader_es.qm",
    "i18n/ItalyInspireCadastreDownloader_it.qm",
    "styles/map.qml",
    "styles/ple.qml",
    "styles/ple_en.qml",
    "styles/ple_it.qml",
)

FORBIDDEN_PREFIXES = (
    ".git/",
    ".github/",
    "scripts/",
    "img/",
    "__pycache__/",
)

FORBIDDEN_NAMES = {
    ".gitignore",
    ".gitattributes",
}


class ValidationError(Exception):
    pass


def fail(message: str) -> None:
    raise ValidationError(message)


def normalize_version(raw: str) -> str:
    version = raw.strip()
    if version.startswith("v"):
        version = version[1:]
    if not VERSION_RE.fullmatch(version):
        fail(
            f"Invalid version '{raw}'. Expected a tag like 0.4.1 or v0.4.1."
        )
    return version


def read_metadata(path: Path) -> configparser.SectionProxy:
    if not path.is_file():
        fail(f"Missing metadata file: {path}")

    parser = configparser.ConfigParser()
    read_files = parser.read(path, encoding="utf-8")
    if not read_files:
        fail(f"Could not read metadata file: {path}")
    if "general" not in parser:
        fail("metadata.txt is missing the [general] section")
    return parser["general"]


def validate_metadata(plugin_root: Path, expected_version: str) -> None:
    metadata = read_metadata(plugin_root / "metadata.txt")
    missing = [
        field
        for field in REQUIRED_METADATA
        if not metadata.get(field, fallback="").strip()
    ]
    if missing:
        fail(f"metadata.txt is missing required fields: {', '.join(missing)}")

    metadata_version = metadata.get("version", fallback="").strip()
    if metadata_version != expected_version:
        fail(
            "metadata.txt version "
            f"'{metadata_version}' does not match tag version '{expected_version}'"
        )

    icon = metadata.get("icon", fallback="").strip()
    if icon and not (plugin_root / icon).is_file():
        fail(f"metadata.txt icon path does not exist: {icon}")


def validate_python(plugin_root: Path) -> None:
    python_files = sorted(plugin_root.rglob("*.py"))
    if not python_files:
        fail("No Python files found in the plugin")

    for path in python_files:
        source = path.read_text(encoding="utf-8")
        try:
            ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            fail(f"Python syntax error in {path.relative_to(plugin_root)}: {exc}")

    init_source = (plugin_root / "__init__.py").read_text(encoding="utf-8")
    if "def classFactory" not in init_source:
        fail("__init__.py must define classFactory()")


def validate_xml_assets(plugin_root: Path) -> None:
    xml_files = [
        plugin_root / "Italy_Inspire_Cadastre_Downloader_dialog_base.ui",
        *sorted((plugin_root / "styles").glob("*.qml")),
    ]
    for path in xml_files:
        if not path.is_file():
            fail(f"Missing XML asset: {path.relative_to(plugin_root)}")
        try:
            ElementTree.parse(path)
        except ElementTree.ParseError as exc:
            fail(f"Invalid XML in {path.relative_to(plugin_root)}: {exc}")


def validate_required_files(plugin_root: Path) -> None:
    missing = [name for name in REQUIRED_FILES if not (plugin_root / name).is_file()]
    if missing:
        fail("Missing required plugin files: " + ", ".join(missing))


def validate_sources(plugin_root: Path, expected_version: str) -> None:
    validate_required_files(plugin_root)
    validate_metadata(plugin_root, expected_version)
    validate_python(plugin_root)
    validate_xml_assets(plugin_root)


def validate_zip(zip_path: Path, expected_version: str) -> None:
    expected_name = f"{PLUGIN_DIRNAME}-{expected_version}.zip"
    if zip_path.name != expected_name:
        fail(f"Zip name must be {expected_name}, got {zip_path.name}")
    if not zip_path.is_file():
        fail(f"Zip file not found: {zip_path}")

    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        if not names:
            fail("Zip archive is empty")

        top_levels = {name.split("/", 1)[0] for name in names if name}
        if top_levels != {PLUGIN_DIRNAME}:
            fail(
                "Zip must contain a single top-level folder "
                f"'{PLUGIN_DIRNAME}/', found: {sorted(top_levels)}"
            )

        relative_names = []
        for name in names:
            if name.endswith("/"):
                relative = name[len(PLUGIN_DIRNAME) + 1 :]
            elif name.startswith(PLUGIN_DIRNAME + "/"):
                relative = name[len(PLUGIN_DIRNAME) + 1 :]
            else:
                fail(f"Unexpected zip entry outside plugin folder: {name}")

            if not relative:
                continue

            relative_names.append(relative.rstrip("/"))
            lowered = relative.lower()
            if any(relative.startswith(prefix) or f"/{prefix}" in relative for prefix in FORBIDDEN_PREFIXES):
                fail(f"Zip contains excluded path: {name}")
            if Path(relative).name in FORBIDDEN_NAMES:
                fail(f"Zip contains excluded file: {name}")
            if lowered.endswith(".pyc") or "/__pycache__/" in f"/{relative}":
                fail(f"Zip contains compiled Python cache: {name}")

        missing = [name for name in REQUIRED_FILES if name not in relative_names]
        if missing:
            fail("Zip is missing required files: " + ", ".join(missing))

        metadata_name = f"{PLUGIN_DIRNAME}/metadata.txt"
        with archive.open(metadata_name) as metadata_file:
            parser = configparser.ConfigParser()
            parser.read_string(metadata_file.read().decode("utf-8"))
            packaged_version = parser.get("general", "version", fallback="").strip()
            if packaged_version != expected_version:
                fail(
                    "Packaged metadata.txt version "
                    f"'{packaged_version}' does not match tag version '{expected_version}'"
                )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Release version from the git tag")
    parser.add_argument(
        "--source",
        type=Path,
        help="Plugin source directory to validate before packaging",
    )
    parser.add_argument("--zip", dest="zip_path", type=Path, help="Packaged zip to validate")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        version = normalize_version(args.version)
        if not args.source and not args.zip_path:
            fail("Provide --source and/or --zip")
        if args.source:
            validate_sources(args.source, version)
            print(f"Source validation OK for version {version}")
        if args.zip_path:
            validate_zip(args.zip_path, version)
            print(f"Zip validation OK: {args.zip_path.name}")
    except ValidationError as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
