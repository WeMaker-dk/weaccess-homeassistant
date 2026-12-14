"""Bundled blueprints: copied into the config folder, updated only while untouched.

Files land in blueprints/automation/weaccess and blueprints/script/weaccess.
A file is written when it is missing. An existing file is replaced by a
newer bundled version only while it is exactly what this integration wrote
(its hash matches the one recorded at install or, for files installed
before records were kept, a version an earlier release shipped). Anything else, such as a file the user edited, is left
alone, and so is a no-longer-bundled file unless it is still untouched.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import shutil

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Every version releases up to 0.7.1 installed (sha256, LF line endings).
# Those releases kept no record of what they wrote, so a file matching one
# of these was never edited. Later releases use the stored record instead.
LEGACY_HASHES: dict[str, frozenset[str]] = {
    "automation/weaccess/batteri_og_gateway.yaml": frozenset(
        {
            "4e589a2bc313f111b45637dbba6b5378c1e3ec899f2bf63cf93c29802ad571ac",
            "63f628c017f4cf41f62fd9e338847e2fc31f5f25ccd76d39479afcd02a803039",
        }
    ),
    "automation/weaccess/besked_ved_oplaasning.yaml": frozenset(
        {
            "1b1ac2b413130b18776aa62d430291329fddb3e8397e4ac48a0832349592929e",
            "dbf2096f1ab1cd4810ec05e6800cd98c987d3c1f620592a221b9ba5a1ed5f70c",
        }
    ),
    "automation/weaccess/forkert_kode.yaml": frozenset(
        {
            "66efc0a8c6d20a6249a664cdae63f1efbfa84801c3c32bc188bec185ceadda71",
            "8d349bb0986933f2ff9da0e90ece45711a5c60597b6b68d63e080104604bf30a",
        }
    ),
    "automation/weaccess/gaest_ankommet.yaml": frozenset(
        {
            "3316206c576cfedf130c8293b39eccbc3247b0da62a6a1ed32297c2cd3c07e0a",
            "7c88cd5a58bae7c7b09d8b3a561755c17f4324842d6d9555f4a6abb07b728df9",
        }
    ),
    "automation/weaccess/laas_naar_alle_er_gaaet.yaml": frozenset(
        {
            "89c9c8593c5089f85e288e1e52293bb690ff5798b391744be1a1a347cf768e55",
            "c23c0ea8ea02c7335bceaa21cb8e9671570928b4df1453b890332d6e0c8e5c25",
        }
    ),
    "automation/weaccess/ulaast_for_laenge.yaml": frozenset(
        {"65f3ca420a73c5d4e6b8069b685d678926022235429af2b3dfc07869631b9d43"}
    ),
    "script/weaccess/kode_til_i_dag.yaml": frozenset(
        {
            "3cfc3c40c84d0eb5cb9d55c4101c299a4df887fdfb772e57a3fe09cd6e465616",
            "98069fa1104efebef42a6421df28f318d36d36f1e56d7f7db268b5eea0587040",
        }
    ),
}


def file_hash(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def install_blueprints(source: Path, target_root: Path, installed: dict[str, str]) -> dict[str, str]:
    """Copy the bundled blueprints; return the new record (relative path -> hash written).

    Runs in the executor (file I/O). The caller stores the returned record.
    """
    record = dict(installed)
    bundled = {p.relative_to(source).as_posix(): p for p in source.rglob("*.yaml")}

    def untouched(rel: str, text: str) -> bool:
        digest = file_hash(text)
        if rel in record:
            return digest == record[rel]
        return digest in LEGACY_HASHES.get(rel, frozenset())

    for folder in (target_root / "automation" / DOMAIN, target_root / "script" / DOMAIN):
        for old in folder.glob("*.yaml") if folder.is_dir() else []:
            rel = old.relative_to(target_root).as_posix()
            if rel in bundled:
                continue
            try:
                if untouched(rel, old.read_text(encoding="utf-8")):
                    old.unlink()
            except (OSError, UnicodeError) as err:
                _LOGGER.warning("Could not check the old WeAccess blueprint %s: %s", rel, err)
                continue
            record.pop(rel, None)

    # One file failing does not stop the others, and the record of what
    # was written is always returned so the caller can save it.
    for rel, src in bundled.items():
        dst = target_root / rel
        try:
            new = src.read_text(encoding="utf-8")
            if dst.exists():
                old = dst.read_text(encoding="utf-8")
                if file_hash(old) == file_hash(new):
                    record[rel] = file_hash(new)
                    continue
                if not untouched(rel, old):
                    continue  # edited or not ours: keep it
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".tmp")
            tmp.write_text(new, encoding="utf-8")
            shutil.move(tmp, dst)
            record[rel] = file_hash(new)
        except (OSError, UnicodeError) as err:
            _LOGGER.warning("Could not install the WeAccess blueprint %s: %s", rel, err)
    return record
