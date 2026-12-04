"""Сквозные тесты конвейера: дамп -> mock-ИИ -> файлы результата."""

from __future__ import annotations

import json
import threading
import unittest
from pathlib import Path

from cppdecomp import util
from cppdecomp.ai.mock import MockServer
from cppdecomp.config import Settings
from cppdecomp.pipeline import run

from .helpers import cleanup, new_dir

DUMP = """undefined4 FUN_00401000(int param_1)
{
  printf("value=%d", param_1);
  return 0;
}

void FUN_00401050(void)
{
  int i;
  for (i = 0; i < 3; i = i + 1) {
    FUN_00401000(i);
  }
}
"""


class TestPipelineE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = MockServer(("127.0.0.1", 0), model="mock-coder:test")
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]
        util.set_verbosity(0)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = new_dir("pipe")
        self.addCleanup(cleanup, self.tmp)
        self.addCleanup(util.set_verbosity, 1)
        self.src = self.tmp / "dump.c"
        self.src.write_text(DUMP, encoding="utf-8")
        self.out = self.tmp / "out"

    def _settings(self, **kwargs) -> Settings:
        base = dict(
            target=str(self.src),
            out_dir=str(self.out),
            backend="import",
            ai_url=self.url,
            ai_model="mock-coder:test",
            concurrency=1,
            verbose=0,
            comment_lang="ru",
        )
        base.update(kwargs)
        return Settings(**base)

    def test_full_run(self):
        outcome = run(self._settings(), [str(self.src)])
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(outcome.report.total_units, 2)
        self.assertEqual(outcome.report.total_ai, 2)
        self.assertEqual(outcome.report.backend, "import")

        module_dir = Path(outcome.module_dirs[str(self.src)])
        # именно исходники проекта, а не один файл
        self.assertTrue((module_dir / "src").is_dir())
        self.assertTrue((module_dir / "include" / "dump.h").is_file())
        self.assertTrue((module_dir / "include" / "recovered_types.h").is_file())
        self.assertTrue((module_dir / "include" / "unresolved.h").is_file())
        self.assertTrue((module_dir / "CMakeLists.txt").is_file())
        self.assertTrue((module_dir / "README.md").is_file())
        self.assertTrue((module_dir / "build.bat").is_file())
        self.assertTrue((module_dir / "build.sh").is_file())
        self.assertTrue((module_dir / "original_pseudo.c").is_file())
        self.assertTrue((module_dir / "symbols.csv").is_file())
        self.assertFalse((module_dir / "restored.cpp").exists())

        sources = sorted((module_dir / "src").glob("*.cpp"))
        self.assertGreaterEqual(len(sources), 2)
        cpp = "\n".join(p.read_text(encoding="utf-8") for p in sources)
        self.assertIn("uint32_t", cpp)
        self.assertIn("print_00401000", cpp)
        self.assertIn("#include <cstdio>", cpp)

        header = (module_dir / "include" / "dump.h").read_text(encoding="utf-8")
        self.assertIn("#pragma once", header)
        self.assertIn("recovered_types.h", header)
        self.assertIn("uint32_t print_00401000(", header)

        readme = (module_dir / "README.md").read_text(encoding="utf-8")
        self.assertIn("Восстановленные исходники", readme)
        self.assertIn("build.bat", readme)

        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("Отчёт AI-декомпиляции", report)
        self.assertIn("print_00401000", report)
        self.assertIn("src/", report)

        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["stats"]["units"], 2)
        self.assertEqual(manifest["backend"], "import")
        self.assertEqual(len(manifest["binaries"][0]["units"]), 2)

    def test_generated_project_passes_syntax_check(self):
        from cppdecomp import detect

        if not detect.find_compiler():
            self.skipTest("нет компилятора")
        outcome = run(self._settings(), [str(self.src)])
        module_dir = Path(outcome.module_dirs[str(self.src)])
        from cppdecomp.verify import check_syntax

        status, log = check_syntax(sorted((module_dir / "src").glob("*.cpp")),
                                   module_dir / "include")
        self.assertEqual(status, "ok", log)

    def test_no_ai_mode_uses_heuristics(self):
        outcome = run(self._settings(no_ai=True), [str(self.src)])
        self.assertEqual(outcome.report.ai_mode, "heuristic")
        self.assertEqual(outcome.report.total_ai, 0)
        self.assertEqual(outcome.report.total_fallback, 2)
        module_dir = Path(outcome.module_dirs[str(self.src)])
        cpp = "\n".join(p.read_text(encoding="utf-8") for p in (module_dir / "src").glob("*.cpp"))
        self.assertIn("эвристика без ИИ", cpp)

    def test_second_run_hits_cache(self):
        run(self._settings(), [str(self.src)])
        outcome = run(self._settings(), [str(self.src)])
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(manifest["run"]["cache"]["hits"], 2)
        self.assertEqual(outcome.report.total_ai, 2)

    def test_max_functions_limit(self):
        outcome = run(self._settings(max_functions=1), [str(self.src)])
        self.assertEqual(outcome.report.total_units, 1)

    def test_dry_run_skips_ai_and_modules(self):
        outcome = run(self._settings(dry_run=True), [str(self.src)])
        self.assertEqual(outcome.report.total_units, 2)
        self.assertEqual(outcome.module_dirs, {})
        self.assertFalse((self.out / "dump").exists())

    def test_bad_target_raises(self):
        from cppdecomp.pipeline import PipelineError

        with self.assertRaises(PipelineError):
            run(self._settings(target=str(self.tmp / "missing.bin")),
                [str(self.tmp / "missing.bin")])


class TestPipelineWithoutAI(unittest.TestCase):
    def setUp(self):
        self.tmp = new_dir("noai")
        self.addCleanup(cleanup, self.tmp)
        self.addCleanup(util.set_verbosity, 1)
        self.src = self.tmp / "dump.c"
        self.src.write_text(DUMP, encoding="utf-8")

    def test_unavailable_ai_falls_back(self):
        util.set_verbosity(0)
        settings = Settings(target=str(self.src), out_dir=str(self.tmp / "out"),
                            backend="import", ai_url="http://127.0.0.1:9",
                            ai_retries=0, ai_timeout=1.0, concurrency=1, verbose=0)
        outcome = run(settings, [str(self.src)])
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(outcome.report.ai_mode, "heuristic")
        self.assertEqual(outcome.report.total_fallback, 2)


if __name__ == "__main__":
    unittest.main()
