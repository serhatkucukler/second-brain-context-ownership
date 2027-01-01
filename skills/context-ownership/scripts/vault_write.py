#!/usr/bin/env python3
# Copyright (c) 2027 Serhat Kucukler (serhatkucukler). CC BY 4.0, https://creativecommons.org/licenses/by/4.0/
# Source: https://github.com/serhatkucukler/second-brain-context-ownership
"""vault_write.py: everything the AI may write in a vault, and nothing else.

Commands:
  vault_write.py address VAULT FOLDER [--apply CODE]
      Refresh the file list in "ADDRESSING - <folder>.md".
  vault_write.py summary VAULT FILE --source NOTE [--source NOTE ...] [--apply CODE] < TEXT
      Replace the AI block in an ASUMM file and record which notes it came from.
  vault_write.py report VAULT FOLDER TOPIC [--apply CODE] < TEXT
      Save a new report in a NO CONTEXT folder as "YYYYMMDD - topic.md", with the date of today.
      An existing file is never opened or changed.

New text is taken from standard input only, never from a file named as an argument.

All three show the new text and print a code. The old text is not shown, because it
could come from a note that is closed by now. With --apply and that code they write
exactly what was shown; if the file, the text or a source given with --source changed
in between, they refuse. "address" and "summary" write between two markers and leave
every other character of the file as it was.
If the block is missing it is added at the end; if the file is missing it is created.

Exit codes: 0 fine, 2 refused or failed.
Standard library only. No network access.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True   # leave no cache folder next to the installed skill
from vault_scan import (LIST_BLOCK, NO_CONTEXT, SOURCE_LINE, SUMMARY_BLOCK, Refused, block_span,  # noqa: E402
                        fingerprint, folder_list, inside, layer_of, listable, markers, read, vault_dir)

BACKUP_ROOT = Path.home() / ".context-ownership-backups"


def with_block(text: str, block: str, content: str) -> str:
    """Replace what is between the markers, or add the block at the end."""
    if f"<!-- {block}" in content:
        raise Refused(f"the new text contains a {block} marker")
    span = block_span(text, block)
    newline = "\r\n" if "\r\n" in text else "\n"
    content = content.replace("\r\n", "\n").replace("\n", newline)
    if span:
        return text[:span[0]] + newline + content + newline + text[span[1]:]
    start, end = markers(block)
    gap = "" if text.endswith("\n") else newline
    return f"{text}{gap}{newline}{start}{newline}{content}{newline}{end}{newline}"


def write(vault: Path, path: Path, old: str | None, new: str, block: str, apply: str | None) -> None:
    """Preview the change; with the code of that preview, create the file, or back up the old one and replace it."""
    rel = path.relative_to(vault)
    if old == new:
        print(f"no change: {rel}\n\n{block}")
        return
    seen = "\0".join((str(vault), str(rel), "new file" if old is None else "file", old or "", new))
    code = hashlib.sha256(seen.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    if apply not in (None, code):
        raise Refused("this is not what the preview showed; something changed since then, so preview it again")
    print(f"{rel}: new file\n\n{new}" if old is None else f"{rel}: only the AI block changes, to\n\n{block}")
    if apply is None:
        print(f"\npreview only; to write exactly this, add: --apply {code}")
        return
    if old is None:
        create(path, new)
        print(f"\nwritten: {rel}")
        return
    if BACKUP_ROOT.is_symlink():
        raise Refused("the backup folder is a symbolic link")
    BACKUP_ROOT.mkdir(mode=0o700, exist_ok=True)
    BACKUP_ROOT.chmod(0o700)
    saved = BACKUP_ROOT / datetime.now().strftime("%Y%m%d-%H%M%S-%f") / vault.name / rel
    saved.parent.mkdir(parents=True)
    shutil.copy2(path, saved)
    print(f"\nbackup: ~/{BACKUP_ROOT.name}/{saved.relative_to(BACKUP_ROOT)}")
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".context-ownership-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(new.encode("utf-8"))
        os.chmod(temp, path.stat().st_mode & 0o777)
        if read(path) != old:
            raise Refused(f"the file changed while this command was running: {rel}")
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    print(f"written: {rel}")


def create(path: Path, text: str) -> None:
    """Write a new file. If the name is taken, even since a moment ago, that file stays as it is."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        out = open(path, "xb")
    except FileExistsError:
        raise Refused("a file with this name exists; it is not opened or changed") from None
    try:
        with out:
            out.write(text.encode("utf-8"))
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def new_text() -> str:
    """The text to write. Standard input only, so that no file can be pulled in by its path."""
    body = sys.stdin.read().strip()
    if not body:
        raise Refused("the new text is empty")
    return body


def cmd_address(args) -> int:
    vault = vault_dir(args.vault)
    folder = inside(vault, args.folder)
    if not folder.is_dir():
        raise Refused(f"not a folder: {args.folder}")
    if NO_CONTEXT.search(folder.name):
        raise Refused("this folder is NO CONTEXT, so it gets no index")
    found = [p for p in sorted(folder.glob("*.md")) if layer_of(p.relative_to(vault)) == "ADDRESSING" and (p.is_file() or p.is_symlink())]
    if len(found) > 1:
        raise Refused(f"more than one ADDRESSING file in {folder.name}; keep one")
    path = found[0] if found else folder / f"ADDRESSING - {folder.name}.md"
    if path.is_symlink():
        raise Refused("symbolic links are not followed")
    if path.exists() and not path.is_file():
        raise Refused("something that is not a file has this name")
    old = read(path) if found else None
    base = old if old is not None else (
        f"# ADDRESSING - {folder.name}\n\n"
        "**Purpose:** (one sentence, written by you)\n\n"
        "| If the question is about | Read |\n|---|---|\n| (your words) | (a file below) |\n")
    block = folder_list(vault, folder)
    write(vault, path, old, with_block(base, LIST_BLOCK, block), block, args.apply)
    return 0


def cmd_summary(args) -> int:
    vault = vault_dir(args.vault)
    path = inside(vault, args.file)
    layer = layer_of(path.relative_to(vault))
    if layer != "ASUMM" or path.suffix != ".md":
        raise Refused(f"only ASUMM files have an AI block; this is: {layer}")
    if not path.parent.is_dir():
        raise Refused("the folder of this file does not exist")
    if path.exists() and not path.is_file():
        raise Refused("something that is not a file has this name")
    lines = []
    for text in args.source:
        source = inside(vault, text)
        rel = source.relative_to(vault)
        if layer_of(rel) == "NO CONTEXT":
            raise Refused("NO CONTEXT cannot be a source")   # without its title
        if layer_of(rel) != "note" or source.suffix != ".md":
            raise Refused(f"a summary is made from plain notes, not from this: {rel}")
        if not source.is_file() or not listable(rel):
            raise Refused(f"no such note, or a name that cannot be recorded: {rel}")
        lines.append(f"- `{rel.as_posix()}` · sha256:{fingerprint(source)}")
    body = new_text()
    if SOURCE_LINE.search(body) or "**Sources**" in body:
        raise Refused("the summary text contains a list of sources; use --source instead")
    content = f"{body}\n\n**Sources** (recorded {datetime.now():%Y-%m-%d})\n\n" + "\n".join(dict.fromkeys(lines))
    old = read(path) if path.is_file() else None
    base = old if old is not None else (
        f"# {path.stem}\n\n## Human part\n\n(Yours. The AI reads it and does not change it.)\n\n## AI part\n")
    write(vault, path, old, with_block(base, SUMMARY_BLOCK, content), content, args.apply)
    return 0


def slug(topic: str) -> str:
    """The topic as part of a file name: small letters, no accents, hyphens. One topic always gets one spelling."""
    text = unicodedata.normalize("NFKD", topic.replace("ı", "i")).casefold()
    text = unicodedata.normalize("NFC", "".join(c for c in text if not unicodedata.combining(c)))
    return re.sub(r"[\W_]+", "-", text)[:60].strip("-")


def cmd_report(args) -> int:
    vault = vault_dir(args.vault)
    folder, name = inside(vault, args.folder), slug(args.topic)
    if folder == vault or not NO_CONTEXT.search(folder.name):
        raise Refused("reports go into a folder with NO CONTEXT in its name")
    if not name:
        raise Refused("the topic needs at least one letter or digit")
    if folder.exists() and not folder.is_dir():
        raise Refused("this is a file, not a folder")
    path = inside(vault, str(folder / f"{datetime.now():%Y%m%d} - {name}.md"))   # refuses a link with this name too
    if path.exists():
        raise Refused("a report with this date and topic exists; it is not opened or changed, choose another topic")
    body = new_text()
    write(vault, path, None, body + "\n", body, args.apply)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    address = commands.add_parser("address", help="refresh the file list of a folder")
    address.add_argument("vault")
    address.add_argument("folder", help="folder inside the vault; use . for the vault itself")
    address.set_defaults(run=cmd_address)
    summary = commands.add_parser("summary", help="replace the AI block of an ASUMM file with the text from standard input")
    summary.add_argument("vault")
    summary.add_argument("file", help='file inside the vault, named "ASUMM ..."')
    summary.add_argument("--source", action="append", required=True, help="note the summary came from")
    summary.set_defaults(run=cmd_summary)
    report = commands.add_parser("report", help="save the text from standard input as a new report under NO CONTEXT")
    report.add_argument("vault")
    report.add_argument("folder", help="folder inside the vault, with NO CONTEXT in its name")
    report.add_argument("topic", help='a few words; the file is named "YYYYMMDD - topic.md"')
    report.set_defaults(run=cmd_report)
    for command in (address, summary, report):
        command.add_argument("--apply", metavar="CODE", help="write what the preview with this code showed")
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (Refused, OSError) as reason:   # an OSError names the full path, so only its kind is shown
        print(f"refused: {getattr(reason, 'strerror', None) or reason}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
