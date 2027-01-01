#!/usr/bin/env python3
# Copyright (c) 2027 Serhat Kucukler (serhatkucukler). CC BY 4.0, https://creativecommons.org/licenses/by/4.0/
# Source: https://github.com/serhatkucukler/second-brain-context-ownership
"""vault_scan.py: who writes what, and what the AI may read, in a Markdown vault.

What the AI writes on its own goes under NO CONTEXT, the dated archive. It is not read when
facts are wanted, because the AI's old guesses would falsify the context; it is opened on
request, as a record. Four layers, decided by the name of the file (and of the folder it sits in):

  NO CONTEXT   the archive; closed by default, the human and the AI may both add to it
  ADDRESSING   the index of a large folder; most folders need none, their file names are enough
  ASUMM        Aggregated Summary, written by the human and the AI together
  note         everything else; written by the human, read when needed

Usage:
  vault_scan.py VAULT                          show the layers and list the problems
  vault_scan.py VAULT FILE                     say whether one file may be opened, and how much of it
  vault_scan.py VAULT --find TEXT              names of open files with TEXT in the path
  vault_scan.py VAULT --archive FOLDER TEXT    names of NO CONTEXT files in one folder; on request only

The overview counts plain notes and NO CONTEXT files per folder. A plain note is named there only if it is
the source of a summary and has changed. This file contains no code that writes; vault_write.py does that.

Exit codes: 0 fine, 1 problems found, 2 failed.
Standard library only. No network access.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

# With a capital N and C the label counts anywhere; otherwise not right after a letter ("casino context").
NO_CONTEXT = re.compile(r"N[oO][\s_-]*C(?i:ontext)|(?<![^\W\d_])(?i:no[\s_-]*context)")
LIST_BLOCK = "AI-FILE-LIST"
SUMMARY_BLOCK = "AI-SUMMARY"
SOURCE_LINE = re.compile(r"^- `(?P<path>[^`]+)` · sha256:(?P<hash>[0-9a-f]{12})$", re.MULTILINE)
SOURCE_HEAD = re.compile(r"\*\*Sources\*\* \(recorded \d{4}-\d{2}-\d{2}\)")
MOST_NAMES = 40   # a longer list would only fill the context
# Line breaks, control characters and marks that turn the writing direction: one name could look like several.
ODD = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


class Refused(Exception):
    """The request would break a rule, so nothing is written."""


# ------------------------------------------------------------------ layers

def layer_of(rel: Path) -> str:
    """Layer of a note, from its path relative to the vault.

    NO CONTEXT counts for the file itself and for the files directly inside a
    folder that carries the label. It does not spread to subfolders.
    """
    if NO_CONTEXT.search(rel.name) or NO_CONTEXT.search(rel.parent.name):
        return "NO CONTEXT"
    name = rel.name.lstrip("-_ ")
    if name.startswith(("ADDRESSING", "ADRESSING")):
        return "ADDRESSING"
    if name.startswith("ASUMM"):
        return "ASUMM"
    return "note"


def vault_dir(text: str) -> Path:
    if Path(text).expanduser().is_symlink():
        raise Refused("this is a symbolic link; name the real folder")
    vault = Path(text).expanduser().resolve()
    if not vault.is_dir():
        raise Refused(f"not a folder: {text}")
    try:
        beside = [plain(name) for name in os.listdir(vault.parent)]
    except OSError:
        raise Refused("the folder above the vault cannot be listed, so the spelling of its name cannot be checked") from None
    if vault != vault.parent and plain(vault.name) not in beside:
        raise Refused("the name on disk is spelled differently")   # a disk that ignores case
    if NO_CONTEXT.search(vault.name):
        raise Refused("this folder carries the NO CONTEXT label itself; name the vault above it")
    if vault.name.startswith("."):
        raise Refused("this is a hidden folder, not a vault")
    return vault


def inside(vault: Path, text: str) -> Path:
    """Turn user input into a path inside the vault, checked step by step from the vault down.

    The reasons name no path: it could be the title of a NO CONTEXT file.
    """
    raw = Path(text).expanduser()
    if raw.is_absolute():
        if not raw.is_relative_to(vault):
            raise Refused("outside the vault; give the path relative to the vault folder")
        raw = raw.relative_to(vault)
    path = vault
    for part in raw.parts:
        if part == "..":
            raise Refused("outside the vault; the path must not contain ..")
        if part.startswith("."):
            raise Refused("hidden file or folder, not a note")
        if ODD.search(part):
            raise Refused("the name contains a line break or a control character; rename it first")
        above, path = path, path / part
        if path.is_symlink():
            raise Refused("symbolic links are not followed")
        if path.exists() and plain(part) not in map(plain, os.listdir(above)):
            raise Refused("the name on disk is spelled differently")   # a disk that ignores case
    return path


def plain(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def shown(name) -> str:
    """A name or a line for the screen, always on one line."""
    return ODD.sub(lambda found: f"\\u{ord(found[0]):04x}", str(name))


def listable(name) -> bool:
    """Whether a name can stand between backticks in a list without breaking the list."""
    return not ODD.search(str(name)) and "`" not in str(name) and "<!--" not in str(name)


def unreadable(error: OSError):
    raise Refused("a folder could not be read, so the picture would be incomplete")


def is_note(path: Path) -> bool:
    """A Markdown file of any layer; no links, hidden or special files."""
    return path.name.endswith(".md") and not path.name.startswith(".") and not path.is_symlink() and path.is_file()


def notes(vault: Path):
    """Yield every Markdown file as a path relative to the vault."""
    for root, dirs, files in os.walk(vault, onerror=unreadable):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if is_note(Path(root) / name):
                yield (Path(root) / name).relative_to(vault)


def read(path: Path) -> str:
    """Read without touching line endings, so that writing back changes nothing else."""
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"not valid UTF-8: {path.name}") from None


def fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


# ------------------------------------------------------------------ markers

def markers(block: str) -> tuple[str, str]:
    return f"<!-- {block}:START -->", f"<!-- {block}:END -->"


def block_span(text: str, block: str) -> tuple[int, int] | None:
    """Position of the text between the markers, or None if there is no block."""
    start, end = markers(block)
    counts = text.count(start), text.count(end)
    if counts == (0, 0):
        return None
    if counts != (1, 1) or text.index(start) > text.index(end):
        raise Refused(f"the {block} markers are broken (START {counts[0]}, END {counts[1]}); repair them by hand")
    return text.index(start) + len(start), text.index(end)


# ------------------------------------------------------------------ scan

def folder_list(vault: Path, folder: Path) -> str:
    """File list for an index. NO CONTEXT files are counted, not named."""
    hidden, odd, files, dirs = 0, 0, [], []
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or path.name.startswith("."):
            continue
        note = is_note(path)
        layer = layer_of(path.relative_to(vault)) if note else None
        if layer == "NO CONTEXT":
            hidden += 1
        elif layer == "ADDRESSING" or not note and not path.is_dir():
            continue
        elif not listable(path.name):
            odd += 1
        else:
            (files if note else dirs).append(path.name)
    lines = ["**Folders**", ""] + [f"- `{name}/`" for name in dirs] + [""] if dirs else []
    lines += ["**Files**", ""] + ([f"- `{name}`" for name in files] or ["- (none)"])
    if hidden:
        lines += ["", f"NO CONTEXT files not listed: {hidden}"]
    if odd:
        lines += ["", f"names that would break this list, not listed: {odd}"]
    return "\n".join(lines)


def summary_state(vault: Path, rel: Path) -> tuple[list[str], list[str]]:
    """Problems of one ASUMM file (no sources, missing, changed or off-limits ones), and the sources that are open notes."""
    text = read(vault / rel)
    span = block_span(text, SUMMARY_BLOCK)
    if span is None:
        return [f"{rel}: no {SUMMARY_BLOCK} block, so the AI has no place to write"], []
    rows = [row for row in text[span[0]:span[1]].replace("\r\n", "\n").split("\n") if row.strip()]
    heads = [i for i, row in enumerate(rows) if row.strip().startswith("**Sources**")]
    if len(heads) > 1 or heads and not SOURCE_HEAD.fullmatch(rows[heads[0]]) \
            or any(SOURCE_LINE.fullmatch(row) for row in rows[:heads[0] if heads else None]):
        return [f"{rel}: the list of sources cannot be read"], []
    lines = [SOURCE_LINE.fullmatch(row) for row in rows[heads[0] + 1:]] if heads else []
    problems, sources = [], []
    if not lines:
        problems.append(f"{rel}: the summary names no sources")
    elif None in lines:
        problems.append(f"{rel}: a line in the list of sources cannot be read")
    for source, saved in (line.groups() for line in lines if line):
        try:
            path = inside(vault, source)
        except Refused as reason:
            problems.append(f"{rel}: a source cannot be used: {reason}")
            continue
        source = path.relative_to(vault).as_posix()   # never the full path
        layer = layer_of(path.relative_to(vault))
        if layer == "NO CONTEXT":
            problems.append(f"{rel}: a source is now NO CONTEXT")   # without its title
        elif not path.is_file():
            problems.append(f"{rel}: a source is gone or was renamed")   # perhaps to NO CONTEXT
        elif layer != "note" or path.suffix != ".md":
            problems.append(f"{rel}: source is not a plain note: {source}")
        else:
            sources.append(source)
            if fingerprint(path) != saved:
                problems.append(f"{rel}: source changed since the summary: {source}")
    return problems, sources


def index_problems(vault: Path, rel: Path) -> list[str]:
    text = read(vault / rel)
    span = block_span(text, LIST_BLOCK)
    if span and text[span[0]:span[1]].replace("\r\n", "\n").strip() != folder_list(vault, (vault / rel).parent):
        return [f"{rel}: the file list is out of date"]
    return []


def scan(vault: Path) -> int:
    layers: dict[str, list[Path]] = {"NO CONTEXT": [], "ADDRESSING": [], "ASUMM": [], "note": []}
    for rel in notes(vault):
        layers[layer_of(rel)].append(rel)

    titles = {"NO CONTEXT": "the archive, opened on request", "ADDRESSING": "the index of a large folder",
              "ASUMM": "shared, read for an overview", "note": "the user's, read when needed"}
    print(f"vault: {shown(vault.name)}")
    for layer, title in titles.items():
        print(f"\n{layer} ({title}): {len(layers[layer])}")
        if layer in ("NO CONTEXT", "note"):   # private titles, or simply too many: count them
            for folder, count in sorted(Counter(rel.parent for rel in layers[layer]).items()):
                print(f"  {count} in {shown(folder.as_posix()) + '/' if folder.name else 'the top folder'}")
            continue
        for rel in layers[layer]:
            print(f"  {shown(rel.as_posix())}")

    problems = []
    for rel in layers["ASUMM"]:
        try:
            problems += summary_state(vault, rel)[0]
        except Refused as reason:
            problems.append(f"{rel}: {reason}")
    for rel in layers["ADDRESSING"]:
        try:
            problems += index_problems(vault, rel)
        except Refused as reason:
            problems.append(f"{rel}: {reason}")

    print(f"\nproblems: {len(problems)}")
    for line in problems:
        print(f"  {shown(line)}")
    return 1 if problems else 0


def check(vault: Path, name: str) -> int:
    """Say whether one file may be opened. If its AI block is out of date, only the human part above the block."""
    rel = inside(vault, name).relative_to(vault)
    if rel.suffix != ".md" or not (vault / rel).is_file():
        raise Refused("this is not a Markdown file in the vault")
    layer = layer_of(rel)
    if layer == "NO CONTEXT":
        print("NO CONTEXT: closed, unless the user asked for this very file")
        return 1
    problems, sources = [], []
    if layer == "ASUMM":
        problems, sources = summary_state(vault, rel)
    elif layer == "ADDRESSING":
        problems = index_problems(vault, rel)
    if not problems:
        print(f"{rel}: the sources are unchanged" if layer == "ASUMM" else f"{layer}: may be opened")
        return 0
    print(*problems, sep="\n")
    text = read(vault / rel)
    span = block_span(text, SUMMARY_BLOCK if layer == "ASUMM" else LIST_BLOCK)
    above = text[:span[0]].count("\n") if span else 0   # without markers nobody can tell whose text it is
    print(f"read only the first {above} lines, the human part; the AI part may repeat or name a note that changed or is closed by now"
          if above else "do not open it: no human part is marked off from the AI part")
    if sources:
        print("made from:", *sources, sep="\n  ")
    return 1


def find(vault: Path, text: str, archive: str | None = None) -> int:
    """Search the names, not the contents: of all open files, or of the NO CONTEXT files in one folder."""
    wanted = plain(text).casefold()
    if archive is None:
        hits = [rel.as_posix() for rel in notes(vault)
                if layer_of(rel) != "NO CONTEXT" and wanted in plain(rel.as_posix()).casefold()]
    else:
        folder = inside(vault, archive)
        if not folder.is_dir():
            raise Refused("no such folder in the vault")
        if not wanted.strip():
            raise Refused("name a date or a word to search for")
        here = [path.relative_to(vault) for path in sorted(folder.iterdir()) if is_note(path)]
        hits = [rel.as_posix() for rel in here if layer_of(rel) == "NO CONTEXT" and wanted in plain(rel.name).casefold()]
    print("\n".join(map(shown, hits[:MOST_NAMES])) or "no file with this in its name")
    if len(hits) > MOST_NAMES:
        print(f"... and {len(hits) - MOST_NAMES} more; search for something more exact")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("vault")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("file", nargs="?", help="one file to check before it is opened, instead of the whole vault")
    what.add_argument("--find", metavar="TEXT", help="list open files with TEXT in the path")
    what.add_argument("--archive", nargs=2, metavar=("FOLDER", "TEXT"), help="list NO CONTEXT files in FOLDER with TEXT in the name")
    args = parser.parse_args(argv)
    try:
        vault = vault_dir(args.vault)
        if args.archive:
            return find(vault, args.archive[1], args.archive[0])
        if args.find is not None:
            return find(vault, args.find)
        return check(vault, args.file) if args.file else scan(vault)
    except (Refused, OSError) as reason:   # an OSError names the full path, so only its kind is shown
        print(f"failed: {getattr(reason, 'strerror', None) or reason}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
