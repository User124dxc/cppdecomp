"""Тесты разбора текста на функции."""

from __future__ import annotations

import unittest

from cppdecomp.split import (
    dedupe,
    mask_code,
    split_asm_units,
    split_c_functions,
    split_dumpbin_addresses,
    split_dumpbin_labelled,
)

GHIDRA_SAMPLE = """/* header comment */
typedef unsigned int undefined4;

undefined4 FUN_00401000(int param_1, char *param_2)
{
  undefined4 uVar1;
  if (param_1 == 0) {
    puts("brace } and { inside string");
    return 0;
  }
  uVar1 = FUN_00402000(param_2);
  return uVar1;
}

void FUN_00401050(void)
{
  int i;
  for (i = 0; i < 10; i = i + 1) {
    printf("%d", i);
  }
}
"""


class TestMask(unittest.TestCase):
    def test_mask_preserves_length_and_hides_braces(self):
        src = 'x = "{"; // }\n/* } */ y'
        masked = mask_code(src)
        self.assertEqual(len(masked), len(src))
        self.assertNotIn("{", masked.replace('" "', ""))
        self.assertEqual(masked.count("}"), 0)

    def test_string_segment_keeps_quotes(self):
        masked = mask_code('a = "hi";')
        self.assertEqual(masked, 'a = "  ";')


class TestSplitC(unittest.TestCase):
    def test_two_functions_and_prelude(self):
        units = split_c_functions(GHIDRA_SAMPLE, origin="sample.exe")
        self.assertEqual([u.name for u in units], ["FUN_00401000", "FUN_00401050"])
        self.assertEqual(units[0].language, "c")
        self.assertIn("typedef unsigned int undefined4;", units[0].meta.get("prelude", ""))
        self.assertTrue(units[0].body.startswith("undefined4 FUN_00401000"))
        self.assertTrue(units[0].body.rstrip().endswith("}"))
        # скобка из строкового литерала не должна ломать границу функции
        self.assertIn("FUN_00401050", GHIDRA_SAMPLE[GHIDRA_SAMPLE.index(units[1].body):])

    def test_braces_are_balanced_in_each_unit(self):
        for unit in split_c_functions(GHIDRA_SAMPLE):
            masked = mask_code(unit.body)
            self.assertEqual(masked.count("{"), masked.count("}"), unit.name)

    def test_fallback_for_unparseable_text(self):
        units = split_c_functions("just some text without functions")
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].name, "chunk_000")
        self.assertTrue(units[0].meta.get("fallback"))

    def test_kr_style_and_pointers(self):
        text = "int *foo(char *a)\n{\n  return 0;\n}\n\nlong bar(void)\n{\n  return 1;\n}\n"
        units = split_c_functions(text)
        self.assertEqual([u.name for u in units], ["foo", "bar"])

    def test_control_flow_is_not_a_function(self):
        text = "void f(void)\n{\n  if (1) {\n    while (0) {\n    }\n  }\n}\n"
        units = split_c_functions(text)
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].name, "f")

    def test_empty_input(self):
        self.assertEqual(split_c_functions(""), [])


class TestAsmSplitting(unittest.TestCase):
    OBJDUMP = """\
0000000000401136 <main>:
  401136:	55                   	push   %rbp
  401137:	48 89 e5             	mov    %rsp,%rbp
  40113a:	c3                   	ret

0000000000401140 <helper(int)>:
  401140:	90                   	nop
  401141:	c3                   	ret
"""

    def test_objdump_units(self):
        units = split_asm_units(self.OBJDUMP, origin="a.out")
        self.assertEqual([u.name for u in units], ["main", "helper(int)"])
        self.assertEqual(units[0].entry, "0x401136")
        self.assertEqual(units[0].language, "asm")
        self.assertEqual(units[1].index, 1)

    DUMPBIN_OBJ = """\
Dump of file hello.obj

File Type: COFF OBJECT

?helper@@YAHH@Z (int __cdecl helper(int)):
  0000000000000000: 8b c1              mov         eax,ecx
  0000000000000002: 83 c0 01           add         eax,1
  0000000000000005: c3                 ret

main (int __cdecl main(int,char **)):
  0000000000000000: 33 c0              xor         eax,eax
  0000000000000002: c3                 ret
"""

    def test_dumpbin_labelled(self):
        units = split_dumpbin_labelled(self.DUMPBIN_OBJ, origin="hello.obj")
        self.assertEqual(len(units), 2)
        self.assertEqual(units[0].name, "?helper@@YAHH@Z")
        self.assertIn("int __cdecl helper(int)", units[0].signature)
        self.assertEqual(units[1].name, "main")

    def test_dumpbin_address_ranges(self):
        text = """\
  0000000140001000: 48 89 5c 24 08     mov         qword ptr [rsp+8],rbx
  0000000140001005: 48 83 ec 20        sub         rsp,20h
  0000000140001009: c3                 ret
  0000000140001010: 33 c0              xor         eax,eax
  0000000140001012: c3                 ret
"""
        units = split_dumpbin_addresses(text, [(0x140001000, 0x140001010),
                                               (0x140001010, 0x140001020)])
        self.assertEqual(len(units), 2)
        self.assertEqual(units[0].name, "sub_140001000")
        self.assertEqual(units[0].entry, "0x140001000")
        self.assertEqual(len(units[1].body.splitlines()), 2)


class TestDedupe(unittest.TestCase):
    def test_duplicate_names_get_suffix(self):
        units = split_c_functions("void f(void)\n{\n}\nvoid f(void)\n{\n}\n")
        units = dedupe(units)
        self.assertEqual([u.name for u in units], ["f", "f_2"])


if __name__ == "__main__":
    unittest.main()
