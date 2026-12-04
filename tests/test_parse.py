"""Тесты разбора ответов модели, эвристического режима и нарезки кода."""

from __future__ import annotations

import unittest

from cppdecomp.ai.heuristic import clean_types, heuristic_answer, heuristic_name, suggest_name
from cppdecomp.ai.parse import AIAnswer, balance_braces, parse_answer, parse_synthesis
from cppdecomp.models import FunctionUnit

GOOD = """NAME: parse_header
SIGNATURE: int32_t parse_header(const uint8_t* data, size_t size)
SUMMARY: Разбирает заголовок пакета и проверяет магию.
CONFIDENCE: 0.82
TAGS: parsing, protocol
CODE:
```cpp
#include <cstdint>

// Разбор заголовка пакета.
int32_t parse_header(const uint8_t* data, size_t size)
{
    if (data == nullptr || size < 8) {
        return -1;
    }
    return static_cast<int32_t>(data[0]);
}
```
"""


class TestParseAnswer(unittest.TestCase):
    def test_full_format(self):
        ans = parse_answer(GOOD)
        self.assertTrue(ans.ok)
        self.assertEqual(ans.name, "parse_header")
        self.assertIn("int32_t", ans.signature)
        self.assertAlmostEqual(ans.confidence, 0.82, places=2)
        self.assertEqual(ans.tags, ["parsing", "protocol"])
        self.assertIn("static_cast<int32_t>", ans.code)
        self.assertTrue(ans.code.startswith("#include"))

    def test_fence_without_markers(self):
        ans = parse_answer("Вот результат:\n```cpp\nint f(void) { return 1; }\n```\n")
        self.assertTrue(ans.ok)
        self.assertIn("int f(void)", ans.code)

    def test_unclosed_braces_are_repaired(self):
        text = "NAME: f\nCODE:\n```cpp\nint f(void)\n{\n  if (1) {\n    return 1;\n```\n"
        ans = parse_answer(text)
        self.assertTrue(ans.ok)
        self.assertEqual(ans.code.count("{"), ans.code.count("}"))
        self.assertIn("скоб", ans.notes)

    def test_refusal_is_not_ok(self):
        ans = parse_answer("Извините, я не могу декомпилировать этот код.")
        self.assertFalse(ans.ok)

    def test_empty_answer(self):
        ans = parse_answer("")
        self.assertFalse(ans.ok)
        self.assertEqual(ans.notes, "пустой ответ")

    def test_think_block_is_stripped(self):
        ans = parse_answer("<think>долго думал</think>\n" + GOOD)
        self.assertTrue(ans.ok)
        self.assertNotIn("долго думал", ans.summary)

    def test_confidence_percent_is_normalized(self):
        ans = parse_answer("NAME: x\nCONFIDENCE: 75%\nCODE:\n```c\n"
                           "int32_t x(const uint8_t *data, size_t n)\n{\n"
                           "    return (int32_t)(data[0] + n);\n}\n```")
        self.assertAlmostEqual(ans.confidence, 0.75, places=2)

    def test_cleaned_name(self):
        self.assertEqual(AIAnswer(name="my func!").cleaned_name("fb"), "my_func")
        self.assertEqual(AIAnswer(name="").cleaned_name("fb"), "fb")
        self.assertEqual(AIAnswer(name="1abc").cleaned_name("fb"), "fb")

    def test_code_marker_without_fence(self):
        ans = parse_answer("NAME: g\nCODE:\nint g(void) { return 2; }\n")
        self.assertTrue(ans.ok)
        self.assertIn("return 2", ans.code)


class TestBalance(unittest.TestCase):
    def test_extra_closing_braces_removed(self):
        code, changed, over = balance_braces("int f(void) { return 1; } }")
        self.assertTrue(changed)
        self.assertTrue(over)
        self.assertEqual(code.count("{"), code.count("}"))

    def test_balanced_code_untouched(self):
        code, changed, over = balance_braces("int f(void) { return 1; }")
        self.assertFalse(changed)
        self.assertFalse(over)


class TestSynthesis(unittest.TestCase):
    def test_overview_and_header(self):
        text = ("OVERVIEW:\nМодуль читает конфиг.\n\nHEADER:\n```cpp\n#pragma once\n"
                "int load(void);\n```\n")
        overview, header = parse_synthesis(text)
        self.assertIn("конфиг", overview)
        self.assertIn("load", header)


class TestHeuristic(unittest.TestCase):
    def test_types_are_cleaned(self):
        code = "undefined4 a; undefined8 b; uint c; __int64 d; byte *e;"
        cleaned = clean_types(code)
        self.assertIn("uint32_t a", cleaned)
        self.assertIn("uint64_t b", cleaned)
        self.assertIn("unsigned int c", cleaned)
        self.assertIn("int64_t d", cleaned)
        self.assertIn("uint8_t *e", cleaned)

    def test_meaningful_names_are_kept(self):
        unit = FunctionUnit(name="config_load", body="x = 1;")
        self.assertEqual(heuristic_name(unit), "config_load")
        self.assertEqual(suggest_name(unit), "config_load")

    def test_fun_names_are_renamed(self):
        unit = FunctionUnit(name="FUN_00401000", body='printf("hi");')
        self.assertEqual(heuristic_name(unit), "print_00401000")

    def test_includes_are_added(self):
        unit = FunctionUnit(name="f", body='size_t n = strlen(p); printf("%d", n);')
        ans = heuristic_answer(unit)
        self.assertIn("#include <cstring>", ans.code)
        self.assertIn("#include <cstdio>", ans.code)
        self.assertTrue(ans.ok)
        self.assertLess(ans.confidence, 0.5)

    def test_signature_types_are_cleaned(self):
        unit = FunctionUnit(name="f", signature="undefined4 f(undefined8 a)", body="return 0;")
        ans = heuristic_answer(unit)
        self.assertEqual(ans.signature, "uint32_t f(uint64_t a)")

    def test_asm_body_is_commented_out(self):
        unit = FunctionUnit(name="sub_401000", body="401000: push rbp\n401001: ret",
                            language="asm")
        ans = heuristic_answer(unit)
        self.assertTrue(ans.ok)
        self.assertIn("нужна модель ИИ", ans.code)
        # ассемблер остаётся только внутри комментария, C++-тела нет
        self.assertIn("/*\n401000: push rbp", ans.code)
        self.assertNotIn("{", ans.code)


if __name__ == "__main__":
    unittest.main()
