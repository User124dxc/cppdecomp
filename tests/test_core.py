"""Тесты утилит, определения форматов и CLI."""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path

from cppdecomp import binaries, cli, util
from cppdecomp.config import Settings

from .helpers import cleanup, new_dir


class TestUtil(unittest.TestCase):
    def test_decode_utf8_and_cp866(self):
        self.assertEqual(util.decode_bytes("привет".encode("utf-8")), "привет")
        self.assertEqual(util.decode_bytes("привет".encode("cp866")), "привет")

    def test_glob_matching(self):
        self.assertTrue(util.matches_any("src/main.cpp", ["src/**"]))
        self.assertTrue(util.matches_any("a/b/c.exe", ["*.exe"]))
        self.assertTrue(util.matches_any("node_modules/x/y.js", ["node_modules/**"]))
        self.assertFalse(util.matches_any("src/main.cpp", ["*.exe"]))

    def test_safe_name(self):
        self.assertEqual(util.safe_name('a<b>c:d"e/f\\g|h?i*j'), "a_b_c_d_e_f_g_h_i_j")
        self.assertEqual(util.safe_name("   "), "item")

    def test_human_time_and_size(self):
        self.assertIn("с", util.human_time(3.2))
        self.assertIn("КБ", util.human_size(2048))

    def test_run_echo(self):
        import sys
        res = util.run([sys.executable, "-c", "print('ok')"])
        self.assertTrue(res.ok)
        self.assertIn("ok", res.out)

    def test_run_missing_command(self):
        res = util.run(["definitely-not-a-command-xyz"])
        self.assertFalse(res.ok)
        self.assertEqual(res.code, 127)

    def test_table(self):
        text = util.table([["a", "1"], ["bbbb", "2"]], headers=("col", "n"))
        self.assertIn("col", text)
        self.assertIn("bbbb", text)


class TestBinaries(unittest.TestCase):
    def setUp(self):
        self.tmp = new_dir("bin")
        self.addCleanup(cleanup, self.tmp)

    def _write(self, name: str, data: bytes) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    @staticmethod
    def _pe_stub() -> bytes:
        data = bytearray(b"MZ" + b"\x00" * 0x3E)
        data[0x3C:0x40] = (0x40).to_bytes(4, "little")
        data += b"PE\x00\x00" + b"\x00" * 64
        data += b"\x00" * 1024
        return bytes(data)

    def test_sniff_elf(self):
        path = self._write("a.so", b"\x7fELF" + b"\x02\x01\x01" + b"\x00" * 64)
        self.assertEqual(binaries.sniff(path), "elf")

    def test_sniff_pe(self):
        data = bytearray(b"MZ" + b"\x00" * 0x3E)
        data[0x3C:0x40] = (0x40).to_bytes(4, "little")
        data += b"PE\x00\x00" + b"\x00" * 64
        path = self._write("a.exe", bytes(data))
        self.assertEqual(binaries.sniff(path), "pe")

    def test_sniff_text(self):
        path = self._write("a.c", b"int main(void) { return 0; }\n")
        self.assertIsNone(binaries.sniff(path))

    def test_iter_inputs_excludes_and_includes(self):
        self._write("x.exe", self._pe_stub())
        self._write("sub/y.dll", self._pe_stub())
        (self.tmp / "sub" / "notes.txt").write_text("hello", encoding="utf-8")

        settings = Settings()
        found = binaries.iter_inputs(self.tmp, settings)
        names = sorted(f.path.name for f in found)
        self.assertEqual(names, ["x.exe", "y.dll"])

        settings.exclude = ["sub/**"]
        found = binaries.iter_inputs(self.tmp, settings)
        self.assertEqual([f.path.name for f in found], ["x.exe"])

        settings.exclude = []
        text_files = binaries.iter_inputs(self.tmp, settings, text_mode=True)
        self.assertEqual([f.path.name for f in text_files], ["notes.txt"])

    def test_iter_inputs_missing_path(self):
        with self.assertRaises(FileNotFoundError):
            binaries.iter_inputs(self.tmp / "nope", Settings())


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = new_dir("cli")
        self.addCleanup(cleanup, self.tmp)
        self.addCleanup(util.set_verbosity, 1)

    def _run(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_version_exits(self):
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)

    def test_help_exits(self):
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_scan_json(self):
        (self.tmp / "a.exe").write_bytes(TestBinaries._pe_stub())
        code, out, _ = self._run(["scan", str(self.tmp), "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["path"].split("\\")[-1].split("/")[-1], "a.exe")

    def test_scan_empty_dir(self):
        code, _, err = self._run(["scan", str(self.tmp)])
        self.assertEqual(code, 0)
        self.assertIn("ничего не найдено", err)

    def test_implicit_run_command(self):
        # "cppdecomp <путь>" без подкоманды -> run; путь не существует -> код 2
        code, _, err = self._run([str(self.tmp / "missing.exe"), "--no-ai"])
        self.assertEqual(code, 2)
        self.assertIn("не найден", err)

    def test_run_quiet_dry(self):
        dump = self.tmp / "d.c"
        dump.write_text("void f(void)\n{\n  return;\n}\n", encoding="utf-8")
        code, out, _ = self._run(["run", str(dump), "--backend", "import",
                                  "--dry-run", "-o", str(self.tmp / "o")])
        self.assertEqual(code, 0)
        self.assertTrue((self.tmp / "o" / "report.md").is_file())


if __name__ == "__main__":
    unittest.main()
