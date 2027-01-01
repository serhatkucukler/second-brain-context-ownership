"""Tests for vault_scan.py and vault_write.py. They write only inside temporary folders."""
import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo-vault"

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "skills" / "context-ownership" / "scripts"))
import vault_scan  # noqa: E402
import vault_write  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.vault = self.home / "vault"
        self.vault.mkdir()
        self.backups = self.home / "backups"
        patch = mock.patch.object(vault_write, "BACKUP_ROOT", self.backups)
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, name, text="text\n"):
        path = self.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def code_in(self, out):
        found = re.search(r"--apply ([0-9a-f]{8})$", out, re.MULTILINE)
        return found and f"--apply={found[1]}"

    def run_it(self, command, *args, stdin=""):
        if "--apply" in args:   # as a user would: preview first, then pass on the code it printed
            shown = self.run_it(command, *(a for a in args if a != "--apply"), stdin=stdin)
            if not self.code_in(shown[1]):
                return shown
            args = [self.code_in(shown[1]) if a == "--apply" else a for a in args]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("sys.stdin", io.StringIO(stdin)):
            if command == "scan":
                code = vault_scan.main([str(self.vault), *map(str, args)])
            else:
                code = vault_write.main([command, str(self.vault), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def summarise(self, *extra, name="ASUMM - a.md", text="New summary.", source="a.md"):
        return self.run_it("summary", name, "--source", source, *extra, stdin=text)


class Layers(Base):
    def test_names_decide_the_layer(self):
        cases = {
            "a.md": "note",
            "ASUMM - a.md": "ASUMM",
            "- ASUMM a.md": "ASUMM",
            "My ASUMM.md": "note",
            "ADDRESSING - a.md": "ADDRESSING",
            "ADRESSING - a.md": "ADDRESSING",
            "NO CONTEXT a.md": "NO CONTEXT",
            "a (no-context).md": "NO CONTEXT",
            "No_Context.md": "NO CONTEXT",
            "casino context.md": "note",
            "CASINO CONTEXT.md": "NO CONTEXT",
            "GünlükNO CONTEXT.md": "NO CONTEXT",
            "GünlükNoContext.md": "NO CONTEXT",
            "günlükno context.md": "note",
            "Casino Context.md": "note",
            "ASUMM NO CONTEXT.md": "NO CONTEXT",
            "NO CONTEXT Box/a.md": "NO CONTEXT",
            "NO CONTEXT Box/ASUMM - a.md": "NO CONTEXT",
            "NO CONTEXT Box/Open/a.md": "note",
        }
        for name, layer in cases.items():
            self.assertEqual(vault_scan.layer_of(Path(name)), layer, name)


class Scan(Base):
    def test_no_context_titles_and_text_are_not_printed(self):
        self.put("Work/NO CONTEXT secret title.md", "secret body")
        self.put("Work/a.md")
        _, out, err = self.run_it("scan")
        self.assertNotIn("secret", out + err)
        self.assertIn("1 in Work/", out)

    def test_clean_vault_has_no_problems(self):
        self.put("a.md")
        self.run_it("address", ".", "--apply")
        self.summarise("--apply")
        self.run_it("address", ".", "--apply")
        code, out, _ = self.run_it("scan")
        self.assertEqual((code, "problems: 0" in out), (0, True), out)

    def test_reports_changed_and_missing_sources(self):
        self.put("a.md")
        self.summarise("--apply")
        self.put("a.md", "changed\n")
        code, out, _ = self.run_it("scan")
        self.assertEqual(code, 1)
        self.assertIn("source changed since the summary: a.md", out)
        (self.vault / "a.md").unlink()
        self.assertIn("a source is gone or was renamed", self.run_it("scan")[1])

    def test_a_note_closed_by_renaming_is_not_named(self):
        self.put("secret title.md")
        self.summarise("--apply", source="secret title.md", text="Secret fact.")
        (self.vault / "secret title.md").rename(self.vault / "NO CONTEXT secret title.md")
        self.put("b.md")
        for code, out, err in (self.run_it("scan"), self.run_it("scan", "ASUMM - a.md"), self.summarise("--apply", source="b.md")):
            self.assertNotIn("secret", (out + err).lower())

    def test_checks_one_summary(self):
        self.put("a.md")
        self.put("other.md")
        self.summarise("--apply")
        code, out, _ = self.run_it("scan", "ASUMM - a.md")
        self.assertEqual((code, out), (0, "ASUMM - a.md: the sources are unchanged\n"))
        self.put("a.md", "changed\n")
        code, out, _ = self.run_it("scan", "ASUMM - a.md")
        self.assertEqual(code, 1)
        self.assertIn("source changed since the summary: a.md", out)
        self.assertIn("made from:\n  a.md\n", out)
        for name in ("missing.md", "ASUMM - missing.md", "../ASUMM - a.md"):
            self.assertEqual(self.run_it("scan", name)[0], 2, name)

    def test_of_an_outdated_summary_only_the_human_part_is_offered(self):
        self.put("a.md", "open\nprivate paragraph\n")
        self.summarise("--apply", text="Private paragraph.")
        self.put("NO CONTEXT moved.md", "private paragraph\n")
        self.put("a.md", "open\n")
        code, out, _ = self.run_it("scan", "ASUMM - a.md")
        above = int(re.search(r"only the first (\d+) lines", out)[1])
        text = (self.vault / "ASUMM - a.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual((code, text[above]), (1, "<!-- AI-SUMMARY:START -->"))
        self.assertNotIn("Private", "\n".join(text[:above]))

    def test_nothing_is_offered_when_no_human_part_is_marked_off(self):
        self.put("a.md")
        self.summarise("--apply", text="Old AI text.")
        page = self.vault / "ASUMM - a.md"
        text = page.read_text(encoding="utf-8")
        self.put("a.md", "changed\n")
        bare = text.replace("<!-- AI-SUMMARY:START -->\n", "").replace("<!-- AI-SUMMARY:END -->\n", "")
        for broken in (bare, text[text.index("<!-- AI-SUMMARY:START"):]):   # no markers, or nothing above them
            page.write_text(broken, encoding="utf-8")
            code, out, _ = self.run_it("scan", "ASUMM - a.md")
            self.assertEqual(code, 1)
            self.assertIn("do not open it", out)
            self.assertNotIn("read only", out)

    def test_of_an_outdated_index_only_your_table_is_offered(self):
        self.put("Work/secret title.md")
        self.run_it("address", "Work", "--apply")
        name = "Work/ADDRESSING - Work.md"
        self.assertEqual(self.run_it("scan", name)[0], 0)
        (self.vault / "Work/secret title.md").rename(self.vault / "Work/NO CONTEXT a.md")
        code, out, _ = self.run_it("scan", name)
        above = int(re.search(r"only the first (\d+) lines", out)[1])
        text = (self.vault / name).read_text(encoding="utf-8").splitlines()
        self.assertEqual((code, text[above]), (1, "<!-- AI-FILE-LIST:START -->"))
        self.assertNotIn("secret", "\n".join(text[:above]) + out)

    def test_a_full_path_among_the_sources_is_not_shown(self):
        self.put("a.md")
        self.summarise("--apply")
        page = self.vault / "ASUMM - a.md"
        page.write_text(page.read_text(encoding="utf-8").replace("`a.md`", f"`{self.vault / 'a.md'}`"), encoding="utf-8")
        self.put("a.md", "changed\n")
        for args in ((), ("ASUMM - a.md",)):
            out = self.run_it("scan", *args)[1]
            self.assertIn("source changed since the summary: a.md", out)
            self.assertNotIn(str(self.home), out)

    def test_says_of_every_file_whether_it_may_be_opened(self):
        for name in ("a.md", "ADDRESSING - x.md"):
            self.put(name)
            self.assertEqual(self.run_it("scan", name)[0], 0, name)
        for name in ("No_Context a.md", "DiaryNoContext.md", "no-context box/a.md"):
            self.put(name, "secret body")
            code, out, _ = self.run_it("scan", name)
            self.assertEqual(code, 1, name)
            self.assertIn("closed", out)
            self.assertNotIn("secret", out)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes")
    def test_special_files_are_never_opened(self):
        for name in ("ASUMM - a.md", "ADDRESSING - vault.md", "b.md"):
            os.mkfifo(self.vault / name)
        with mock.patch.object(vault_scan, "read", side_effect=AssertionError("opened")):
            self.assertIn("problems: 0", self.run_it("scan")[1])
            self.assertEqual(self.run_it("scan", "ASUMM - a.md")[0], 2)
            self.assertEqual(self.run_it("address", ".", "--apply")[0], 2)
            self.assertEqual(self.summarise(source="b.md", name="ASUMM - c.md")[0], 2)
            self.assertEqual(self.summarise(source="c.md")[0], 2)
            self.assertIn("not a file", self.summarise(source=self.put("c.md").name)[2])

    @unittest.skipUnless(os.name == "posix", "such names")
    def test_a_name_stays_on_one_line(self):
        self.put("Work/a\nNO CONTEXT b.md")
        self.put("Work/note\n  fake.md")
        self.put("Work/`x`.md")
        self.assertEqual(self.run_it("scan", "--find", "fake")[1], "Work/note\\u000a  fake.md\n")
        self.assertEqual(self.run_it("scan", "Work/note\n  fake.md")[0], 2)
        out = self.run_it("address", "Work")[1]
        self.assertNotIn("fake", out)
        self.assertIn("names that would break this list, not listed: 2", out)
        self.assertEqual(self.summarise(source="Work/`x`.md")[0], 2)

    def test_a_source_with_an_odd_title_does_not_break_the_list(self):
        self.put("draft **Sources**.md")
        self.summarise("--apply", source="draft **Sources**.md")
        self.assertEqual(self.run_it("scan", "ASUMM - a.md")[0], 0)

    def test_checks_markdown_only(self):
        self.put("ASUMM - a.txt")
        with mock.patch.object(vault_scan, "read", side_effect=AssertionError("opened")):
            self.assertEqual(self.run_it("scan", "ASUMM - a.txt")[0], 2)

    def test_a_damaged_source_line_is_not_skipped(self):
        self.put("a.md")
        self.put("b.md")
        self.summarise("--source", "b.md", "--apply")
        page = self.vault / "ASUMM - a.md"
        text = page.read_text(encoding="utf-8")
        for broken in (text.replace("`b.md`", "b.md"), text.replace("`a.md`", "`a.md` ")):
            self.assertNotEqual(broken, text)
            page.write_text(broken, encoding="utf-8")
            code, out, _ = self.run_it("scan", "ASUMM - a.md")
            self.assertEqual(code, 1)
            self.assertIn("a line in the list of sources cannot be read", out)

    def test_a_damaged_list_of_sources_is_not_trusted(self):
        self.put("a.md")
        self.put("b.md")
        self.summarise("--source", "b.md", "--apply")
        page = self.vault / "ASUMM - a.md"
        text = page.read_text(encoding="utf-8")
        head, first = re.search(r"(\*\*Sources\*\*.*\n)\n(- `a.md`.*\n)", text).groups()
        for broken in (text.replace(head + "\n" + first, head.rstrip() + " " + first),   # first source on the heading line
                       text.replace(first, first + head),                               # a second heading below it
                       text.replace(first, "").replace(head, first + head),             # a source above the heading
                       text.replace(head, "")):                                         # no heading at all
            self.assertNotEqual(broken, text)
            page.write_text(broken, encoding="utf-8")
            code, out, _ = self.run_it("scan", "ASUMM - a.md")
            self.assertEqual(code, 1, broken)
            self.assertNotIn("unchanged", out)

    def test_error_texts_show_no_full_path(self):
        (self.vault / "ASUMM - a.md").write_bytes(b"\xff\xfe")
        (self.vault / "ADDRESSING - a.md").write_bytes(b"\xff\xfe")
        for args in ((), ("ASUMM - a.md",)):
            _, out, err = self.run_it("scan", *args)
            self.assertIn("not valid UTF-8", out + err)
            self.assertNotIn(str(self.home), out + err)

    def test_a_folder_above_that_cannot_be_listed_is_explained(self):
        real = os.listdir

        def locked(path):
            if Path(path) == self.home:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        with mock.patch.object(vault_scan.os, "listdir", locked):
            code, out, err = self.run_it("scan")
        self.assertEqual(code, 2)
        self.assertIn("the folder above the vault cannot be listed", err)
        self.assertNotIn(str(self.home), out + err)

    def test_a_folder_that_cannot_be_read_stops_the_scan(self):
        self.put("Work/a.md")
        real = os.scandir

        def locked(path):
            if str(path).endswith("Work"):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        with mock.patch.object(vault_scan.os, "scandir", locked):
            code, out, err = self.run_it("scan")
        self.assertEqual(code, 2)
        self.assertNotIn(str(self.home), out + err)

    def test_a_labelled_vault_cannot_be_opened_by_other_letters(self):
        self.vault = self.home / "DiaryNO CONTEXT"
        self.put("a.md")
        self.vault = self.home / "diaryno context"   # the same folder on macOS and Windows
        self.assertEqual(self.run_it("scan")[0], 2)

    def test_a_folder_without_an_index_is_normal(self):
        self.put("Work/a.md")
        code, out, _ = self.run_it("scan")
        self.assertEqual(code, 0)
        self.assertNotIn("index in", out)

    def test_finds_open_files_by_name_and_keeps_closed_ones_out(self):
        self.put("Work/Bike log.md", "bike body")
        self.put("Work/NO CONTEXT bike secret.md", "bike body")
        self.put("other.md", "bike inside the text only")
        self.assertEqual(self.run_it("scan", "--find", "BIKE"), (0, "Work/Bike log.md\n", ""))
        self.assertIn("no file with this", self.run_it("scan", "--find", "secret")[1])

    def test_archive_lists_only_closed_files_of_that_name(self):
        self.put("NO CONTEXT Reports/20260430 - tools.md", "secret body")
        self.put("NO CONTEXT Reports/20260531 - tools.md", "secret body")
        self.put("20260531 - open note.md")
        self.put("NO CONTEXT Private/20260512 - secret title.md")
        self.put("NO CONTEXT Reports/NO CONTEXT Old/20260501 - secret title.md")
        self.assertEqual(self.run_it("scan", "--archive", "NO CONTEXT Reports", "202605"),
                         (0, "NO CONTEXT Reports/20260531 - tools.md\n", ""))
        self.assertEqual(self.run_it("scan", "--archive", ".", "open")[1], "no file with this in its name\n")
        for folder, text in (("NO CONTEXT Reports", " "), ("NO CONTEXT Nowhere", "2026"), ("..", "2026")):
            code, out, err = self.run_it("scan", "--archive", folder, text)
            self.assertEqual((code, out), (2, ""), folder)

    def test_the_archive_search_looks_into_no_other_folder(self):
        self.put("NO CONTEXT Reports/20260531 - tools.md")
        self.put("Work/a.md")
        with mock.patch.object(vault_scan, "notes", side_effect=AssertionError("walked the vault")):
            self.assertEqual(self.run_it("scan", "--archive", "NO CONTEXT Reports", "2026")[0], 0)

    def test_a_long_list_of_names_is_cut(self):
        for i in range(vault_scan.MOST_NAMES + 2):
            self.put(f"note {i:03}.md")
        out = self.run_it("scan", "--find", "note")[1].splitlines()
        self.assertEqual((len(out), out[-1][:10]), (vault_scan.MOST_NAMES + 1, "... and 2 "))

    def test_names_behind_links_are_not_listed(self):
        outside = self.home / "elsewhere"
        outside.mkdir()
        (outside / "secret title.md").write_text("x", encoding="utf-8")
        (self.vault / "NO CONTEXT Reports").symlink_to(outside)
        code, out, err = self.run_it("scan", "--archive", "NO CONTEXT Reports", "title")
        self.assertEqual((code, out), (2, ""))
        self.assertNotIn("secret", self.run_it("scan", "--find", "title")[1] + err)

    def test_plain_notes_are_counted_not_listed(self):
        self.put("Work/some title.md")
        out = self.run_it("scan")[1]
        self.assertIn("1 in Work/", out)
        self.assertNotIn("some title", out)

    def test_reports_stale_list_and_broken_markers(self):
        self.put("One/a.md")
        self.run_it("address", "One", "--apply")
        self.put("One/b.md")
        self.put("Two/c.md")
        self.put("Two/ASUMM - c.md", "<!-- AI-SUMMARY:START -->\n")
        _, out, _ = self.run_it("scan")
        self.assertIn("ADDRESSING - One.md: the file list is out of date", out)
        self.assertIn("markers are broken", out)

    def test_a_closed_source_is_reported_without_its_name(self):
        self.put("secret title.md")
        self.summarise("--apply", source="secret title.md")
        text = (self.vault / "ASUMM - a.md").read_text(encoding="utf-8")
        self.put("ASUMM - a.md", text.replace("secret title.md", "NO CONTEXT secret title.md"))
        (self.vault / "secret title.md").rename(self.vault / "NO CONTEXT secret title.md")
        _, out, err = self.run_it("scan")
        self.assertIn("a source is now NO CONTEXT", out)
        self.assertNotIn("secret", out + err)

    def test_an_unusable_source_is_reported_without_its_path(self):
        self.put("a.md")
        (self.vault / "NO CONTEXT secret link.md").symlink_to(self.vault / "a.md")
        for source in ("NO CONTEXT secret link.md", "../secret.md", ".secret/a.md"):
            self.put("ASUMM - a.md", f"<!-- AI-SUMMARY:START -->\n**Sources** (recorded 2026-01-01)\n- `{source}` · sha256:0123456789ab\n<!-- AI-SUMMARY:END -->\n")
            _, out, err = self.run_it("scan")
            self.assertIn("a source cannot be used", out)
            self.assertNotIn("secret", out + err)

    def test_only_markdown_sources_are_opened(self):
        self.put("a.pdf")
        self.put("ASUMM - a.md", "<!-- AI-SUMMARY:START -->\n**Sources** (recorded 2026-01-01)\n- `a.pdf` · sha256:0123456789ab\n<!-- AI-SUMMARY:END -->\n")
        with mock.patch.object(vault_scan, "fingerprint", side_effect=AssertionError("opened")):
            self.assertIn("source is not a plain note: a.pdf", self.run_it("scan")[1])

    def test_hidden_folders_are_left_out(self):
        self.put(".plugin-data/a.md")
        self.put("Box/.more/ASUMM - b.md")
        _, out, _ = self.run_it("scan")
        self.assertNotIn(".plugin-data", out)
        self.assertNotIn(".more", out)

    def test_scan_writes_nothing(self):
        self.put("a.md")
        self.put("ASUMM - a.md")
        before = sorted(self.home.rglob("*"))
        self.run_it("scan")
        self.assertEqual(sorted(self.home.rglob("*")), before)


class VaultFolder(Base):
    def test_a_hidden_vault_folder_is_refused(self):
        self.vault = self.home / ".settings"
        self.put("a.md")
        self.assertEqual(self.run_it("scan")[0], 2)
        self.assertEqual(self.run_it("address", ".", "--apply")[0], 2)

    def test_a_linked_vault_folder_is_refused(self):
        self.put("a.md")
        link = self.home / "NO CONTEXT link"
        link.symlink_to(self.vault)
        self.vault = link
        self.assertEqual(self.run_it("scan")[0], 2)
        self.assertEqual(self.run_it("address", ".", "--apply")[0], 2)

    def test_a_vault_folder_with_the_label_is_refused(self):
        self.vault = self.home / "NO CONTEXT Box"
        index = self.put("ADDRESSING - NO CONTEXT Box.md", "secret index\n")
        self.put("a.md")
        for code, out, err in (self.run_it("scan"), self.run_it("address", ".", "--apply"), self.summarise("--apply")):
            self.assertEqual(code, 2)
            self.assertNotIn("secret", out + err)
        self.assertEqual(index.read_text(encoding="utf-8"), "secret index\n")


class Address(Base):
    def test_preview_does_not_write(self):
        self.put("a.md")
        code, out, _ = self.run_it("address", ".")
        self.assertEqual(code, 0)
        self.assertIn("preview only", out)
        self.assertEqual([p.name for p in self.vault.iterdir()], ["a.md"])

    def test_human_text_survives_and_hidden_files_are_counted(self):
        self.put("Box/a.md")
        self.put("Box/NO CONTEXT secret.md")
        human = "# My index\n\nMy own words.\n"
        index = self.put("Box/ADDRESSING - Box.md", human)
        self.run_it("address", "Box", "--apply")
        self.put("Box/b.md")
        self.run_it("address", "Box", "--apply")
        text = index.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(human))
        self.assertIn("- `b.md`", text)
        self.assertNotIn("secret", text)
        self.assertIn("NO CONTEXT files not listed: 1", text)
        self.assertEqual(text.count("AI-FILE-LIST:START"), 1)

    def test_second_run_changes_nothing(self):
        self.put("a.md")
        self.run_it("address", ".", "--apply")
        self.assertIn("no change", self.run_it("address", ".", "--apply")[1])

    def test_refuses_no_context_folder_broken_markers_and_two_indexes(self):
        self.put("NO CONTEXT Box/a.md")
        self.assertEqual(self.run_it("address", "NO CONTEXT Box", "--apply")[0], 2)
        broken = self.put("Box/ADDRESSING - Box.md", "<!-- AI-FILE-LIST:END -->\n<!-- AI-FILE-LIST:START -->\n")
        before = broken.read_bytes()
        self.assertEqual(self.run_it("address", "Box", "--apply")[0], 2)
        self.assertEqual(broken.read_bytes(), before)
        self.put("Two/ADDRESSING - a.md")
        self.put("Two/ADDRESSING - b.md")
        self.assertEqual(self.run_it("address", "Two", "--apply")[0], 2)


class Summary(Base):
    def test_only_the_block_changes_and_a_backup_is_kept(self):
        self.put("a.md")
        text = ("# Mine\r\n\r\nBefore.\r\n<!-- AI-SUMMARY:START -->\r\nold\r\n"
                "<!-- AI-SUMMARY:END -->\r\nAfter, no newline at the end")
        path = self.put("ASUMM - a.md", text)
        code, _, err = self.summarise("--apply")
        self.assertEqual(code, 0, err)
        new = path.read_bytes().decode("utf-8")
        self.assertTrue(new.startswith("# Mine\r\n\r\nBefore.\r\n<!-- AI-SUMMARY:START -->\r\nNew summary."))
        self.assertTrue(new.endswith("<!-- AI-SUMMARY:END -->\r\nAfter, no newline at the end"))
        self.assertNotIn("old", new)
        self.assertEqual(new.count("\n"), new.count("\r\n"))
        saved = [p for p in self.backups.rglob("*") if p.is_file()]
        self.assertEqual([p.read_bytes().decode("utf-8") for p in saved], [text])

    def test_refuses_every_other_layer(self):
        self.put("a.md")
        for name in ("note.md", "ADDRESSING - x.md", "NO CONTEXT x.md", "NO CONTEXT Box/ASUMM - x.md"):
            path = self.put(name, "mine\n")
            self.assertEqual(self.summarise("--apply", name=name)[0], 2, name)
            self.assertEqual(path.read_text(encoding="utf-8"), "mine\n")

    def test_refuses_bad_sources_and_bad_text(self):
        self.put("a.md")
        self.put("NO CONTEXT b.md")
        outside = self.home / "outside.md"
        outside.write_text("x", encoding="utf-8")
        for source in ("NO CONTEXT b.md", "missing.md", "../outside.md", outside):
            self.assertEqual(self.summarise("--apply", source=source)[0], 2, source)
        for text in ("", "x <!-- AI-SUMMARY:END --> y", "- `a.md` · sha256:0123456789ab", "x\n**Sources** (recorded 2026-01-01)"):
            self.assertEqual(self.summarise("--apply", text=text)[0], 2, text)
        self.assertFalse((self.vault / "ASUMM - a.md").exists())

    def test_a_refused_source_is_not_named(self):
        self.put("NO CONTEXT secret.md")
        code, out, err = self.summarise(source="NO CONTEXT secret.md")
        self.assertEqual(code, 2)
        self.assertNotIn("secret", out + err)

    def test_writes_only_what_the_preview_showed(self):
        self.put("a.md")
        mine = self.put("ASUMM - a.md", "mine\n")
        code = self.code_in(self.summarise()[1])
        self.assertEqual(self.summarise(code, text="Other text.")[0], 2)
        self.assertEqual(self.summarise("--apply=00000000")[0], 2)
        self.put("a.md", "changed after the preview\n")
        self.assertEqual(self.summarise(code)[0], 2)
        self.put("a.md")
        self.put("ASUMM - a.md", "mine, changed after the preview\n")
        self.assertEqual(self.summarise(code)[0], 2)
        self.assertEqual(mine.read_text(encoding="utf-8"), "mine, changed after the preview\n")
        self.put("ASUMM - a.md", "mine\n")
        self.assertEqual(self.summarise(code)[0], 0)

    def test_an_edit_during_the_write_is_kept(self):
        self.put("a.md")
        path = self.put("ASUMM - a.md", "mine\n")
        code = self.code_in(self.summarise()[1])
        def edited(*_):
            self.put("ASUMM - a.md", "edited meanwhile\n")
        with mock.patch.object(vault_write.shutil, "copy2", edited):
            self.assertEqual(self.summarise(code)[0], 2)
        self.assertEqual(path.read_text(encoding="utf-8"), "edited meanwhile\n")
        self.assertEqual(sorted(p.name for p in self.vault.iterdir()), ["ASUMM - a.md", "a.md"])

    def test_names_that_start_with_a_dash(self):
        self.put("-Box/-a.md")
        self.assertEqual(self.summarise("--apply", name="./-Box/-ASUMM a.md", source="./-Box/-a.md")[0], 0)
        self.assertEqual(self.run_it("address", "./-Box", "--apply")[0], 0)

    def test_linked_folders_inside_the_vault_are_refused(self):
        self.put("Box/a.md")
        (self.vault / "Alias").symlink_to(self.vault / "Box")
        self.put("Box/Deep/b.md")
        for source in ("Alias/a.md", "Alias/Deep/b.md", self.vault / "Alias" / "a.md"):
            self.assertEqual(self.summarise("--apply", source=source)[0], 2, source)
        self.assertEqual(self.run_it("address", "Alias/Deep", "--apply")[0], 2)

    def test_an_approval_does_not_carry_over_to_another_vault(self):
        self.put("a.md")
        code = self.code_in(self.summarise()[1])
        self.vault = self.home / "second"
        self.put("a.md")
        self.assertEqual(self.summarise(code)[0], 2)

    def test_a_summary_is_not_made_from_another_summary(self):
        self.put("ASUMM - b.md")
        self.put("ADDRESSING - vault.md")
        for source in ("ASUMM - b.md", "ADDRESSING - vault.md"):
            self.assertEqual(self.summarise("--apply", source=source)[0], 2, source)

    def test_a_closed_note_cannot_be_reached_by_other_letters_or_detours(self):
        self.put("DiaryNO CONTEXT.md")   # the same file as the next name on macOS and Windows
        self.put("Box/a.md")
        (self.home / "shortcut").symlink_to(self.vault / "Box")
        for source in ("diaryno context.md", self.home / "shortcut" / "a.md", f"{self.vault}/Box/../Box/a.md", "Box/../Box/a.md"):
            with mock.patch.object(vault_write, "fingerprint", side_effect=AssertionError("opened")):
                self.assertEqual(self.summarise(source=source)[0], 2, source)

    def test_backups_stay_private(self):
        self.put("a.md")
        self.backups.mkdir(mode=0o755)
        self.put("ASUMM - a.md", "mine\n")
        _, out, _ = self.summarise("--apply")
        self.assertEqual(self.backups.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(str(self.home), out)

    def test_refuses_sources_that_are_not_markdown_and_hidden_folders(self):
        self.put("a.md")
        self.put("a.pdf")
        self.put(".hidden/a.md")
        for source in ("a.pdf", ".hidden/a.md"):
            self.assertEqual(self.summarise("--apply", source=source)[0], 2, source)
        self.assertEqual(self.summarise("--apply", name=".hidden/ASUMM - a.md")[0], 2)

    def test_a_note_in_other_letters_is_not_taken_for_an_asumm_file(self):
        self.put("a.md")
        note = self.put("asumm - a.md", "my own note\n")   # the same file on macOS and Windows
        self.summarise("--apply")
        self.assertEqual(note.read_text(encoding="utf-8"), "my own note\n")

    def test_refuses_links_out_of_the_vault(self):
        self.put("a.md")
        outside = self.home / "elsewhere"
        outside.mkdir()
        (self.vault / "ASUMM - link.md").symlink_to(outside / "target.md")
        (self.vault / "Linked").symlink_to(outside)
        self.assertEqual(self.summarise("--apply", name="ASUMM - link.md")[0], 2)
        self.assertEqual(self.summarise("--apply", name="Linked/ASUMM - x.md")[0], 2)
        self.assertEqual(list(outside.iterdir()), [])


class Report(Base):
    def save(self, folder="NO CONTEXT Reports", *extra, topic="Bike report", text="My report."):
        return self.run_it("report", folder, topic, *extra, stdin=text)

    def saved(self, name="bike-report"):
        return self.vault / "NO CONTEXT Reports" / f"{datetime.now():%Y%m%d} - {name}.md"

    def test_saves_a_new_report_only_with_apply(self):
        self.assertEqual(self.save()[0], 0)
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertEqual(self.save("NO CONTEXT Reports", "--apply")[0], 0)
        self.assertEqual(self.saved().read_text(encoding="utf-8"), "My report.\n")

    def test_one_topic_always_gets_one_spelling(self):
        cases = {"Bike report": "bike-report", "  Çatı & Işık: İLK/rapor  ": "cati-isik-ilk-rapor", "a_b  c--d": "a-b-c-d",
                 "../../etc/x": "etc-x", "Straße": "strasse", "x" * 80: "x" * 60, "...": ""}
        for topic, name in cases.items():
            self.assertEqual(vault_write.slug(topic), name)
        self.assertEqual(self.save("NO CONTEXT Reports", "--apply", topic="...")[0], 2)

    def test_never_shows_or_changes_an_existing_file(self):
        path = self.put(self.saved().relative_to(self.vault), "secret body\n")
        code, out, err = self.save("NO CONTEXT Reports", "--apply")
        self.assertEqual(code, 2)
        self.assertNotIn("secret body", out + err)
        self.assertEqual(path.read_text(encoding="utf-8"), "secret body\n")

    def test_text_is_never_taken_from_a_file(self):
        secret = self.put("NO CONTEXT b.md", "secret body\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), self.assertRaises(SystemExit):
            vault_write.main(["report", str(self.vault), "NO CONTEXT Reports", "a", "--from", str(secret)])
        self.assertNotIn("secret body", out.getvalue())

    def test_a_file_that_appears_meanwhile_is_kept(self):
        def slow(*_):
            self.put(self.saved().relative_to(self.vault), "the other report\n")
            return "My report."
        apply = self.code_in(self.save()[1])
        with mock.patch.object(vault_write, "new_text", slow):
            code, out, err = self.save("NO CONTEXT Reports", apply)
        self.assertEqual(code, 2)
        self.assertNotIn("other report", out + err)
        self.assertEqual(self.saved().read_text(encoding="utf-8"), "the other report\n")

    @unittest.skipUnless(os.name == "posix", "file modes")
    def test_new_files_follow_the_umask(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.save("NO CONTEXT Reports", "--apply")
        self.assertEqual(self.saved().stat().st_mode & 0o777, 0o600)

    def test_refuses_a_link_or_a_file_in_the_way_before_the_preview(self):
        self.put("NO CONTEXT a.md", "secret body\n")
        self.assertEqual(self.save("NO CONTEXT a.md")[0], 2)
        self.saved().parent.mkdir()
        self.saved().symlink_to(self.home / "nowhere.md")
        self.assertEqual(self.save()[0], 2)
        self.assertFalse((self.home / "nowhere.md").exists())

    def test_refuses_every_other_place(self):
        for folder in (".", "Work", "ASUMM Files", "NO CONTEXT Box/Open", "../NO CONTEXT Box", ".NO CONTEXT Box"):
            self.assertEqual(self.save(folder, "--apply", topic="no context")[0], 2, folder)
        self.assertEqual(self.save("NO CONTEXT Reports", "--apply", text=" ")[0], 2)
        self.assertEqual(list(self.vault.iterdir()), [])


class Demo(Base):
    def test_demo_vault_matches_the_readme(self):
        shutil.rmtree(self.vault)
        shutil.copytree(DEMO, self.vault)
        code, out, _ = self.run_it("scan")
        self.assertEqual(code, 0, out)
        self.assertNotIn("loose ideas", out)


if __name__ == "__main__":
    unittest.main()
