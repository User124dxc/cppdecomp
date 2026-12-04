"""Тесты локального ИИ: mock-сервер, клиент, кэш, чанкинг."""

from __future__ import annotations

import threading
import unittest

from cppdecomp.ai.cache import Cache
from cppdecomp.ai.client import LocalAIClient, normalize_base
from cppdecomp.ai.mock import MockServer, build_reply
from cppdecomp.ai.refiner import merge_answers, split_body
from cppdecomp.ai.parse import AIAnswer

from .helpers import cleanup, new_dir


class TestMockReply(unittest.TestCase):
    def test_reply_parses(self):
        from cppdecomp.ai.parse import parse_answer

        prompt = (
            "Файл: demo.c (text, бэкенд: import)\n\n"
            "Функция: FUN_00401000\n\n"
            "Оригинальная сигнатура: undefined4 FUN_00401000(void)\n\n"
            "Исходный код (c):\n```c\nundefined4 FUN_00401000(void)\n{\n  printf(\"hi\");\n  return 0;\n}\n```\n"
        )
        reply = build_reply(prompt)
        ans = parse_answer(reply)
        self.assertTrue(ans.ok)
        self.assertEqual(ans.name, "print_00401000")
        self.assertIn("printf", ans.code)

    def test_synthesis_reply_has_header(self):
        prompt = ("Модуль: x.exe (pe, бэкенд ghidra).\nВосстановленные функции (2):\n"
                  "- int32_t load(const char* path) :: читает файл\n"
                  "- void dump(void) :: печатает\n"
                  "\nСоставь описание модуля и заголовочный файл.\n"
                  "OVERVIEW:\n<текст>\nHEADER:\n```cpp\n<код>\n```\n")
        reply = build_reply(prompt)
        self.assertIn("OVERVIEW:", reply)
        self.assertIn("HEADER:", reply)
        self.assertIn("load", reply)


class TestClientAgainstMock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = MockServer(("127.0.0.1", 0), model="mock-coder:test", verbose=False)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_detect_ollama(self):
        client = LocalAIClient(self.url, api="auto")
        self.assertTrue(client.probe())
        self.assertEqual(client.api, "ollama")
        self.assertEqual(client.model, "mock-coder:test")

    def test_detect_openai(self):
        client = LocalAIClient(self.url + "/v1", api="openai")
        self.assertTrue(client.probe())
        self.assertEqual(client.api, "openai")
        self.assertEqual(client.model, "mock-coder:test")

    def test_chat_both_apis_return_code(self):
        for api in ("ollama", "openai"):
            client = LocalAIClient(self.url, api=api, model="mock-coder:test", retries=0)
            text = client.chat("system", "Функция: f\n```c\nint f(void){return 1;}\n```")
            self.assertIn("NAME:", text)
            self.assertIn("CODE:", text)

    def test_wrong_port_raises(self):
        from cppdecomp.ai.client import AIError

        client = LocalAIClient("http://127.0.0.1:9", api="ollama", model="x", retries=0,
                               timeout=1.0)
        with self.assertRaises(AIError):
            client.chat("s", "u")

    def test_normalize_base(self):
        self.assertEqual(normalize_base("127.0.0.1:11434/"), "http://127.0.0.1:11434")
        self.assertEqual(normalize_base("http://h:1234/v1/"), "http://h:1234")
        self.assertEqual(normalize_base("http://h:1234/api"), "http://h:1234")


class TestCacheAndChunks(unittest.TestCase):
    def setUp(self):
        self.dir = new_dir("cache")
        self.addCleanup(cleanup, self.dir)

    def test_cache_roundtrip(self):
        cache = Cache(self.dir, enabled=True)
        key = Cache.key({"a": 1, "b": "текст"})
        self.assertIsNone(cache.get(key))
        cache.put(key, {"code": "int f(void){return 0;}", "name": "f"})
        hit = cache.get(key)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["name"], "f")
        self.assertEqual(cache.hits, 1)

    def test_disabled_cache(self):
        cache = Cache(self.dir, enabled=False)
        key = Cache.key({"a": 2})
        cache.put(key, {"code": "x"})
        self.assertIsNone(cache.get(key))

    def test_split_body_respects_limit(self):
        body = "\n".join("line %d" % i for i in range(100))
        parts = split_body(body, 100)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(parts), body)
        self.assertEqual(split_body(body, 0)[0], body)

    def test_merge_answers(self):
        a = AIAnswer(name="f", code="int f(){}", confidence=0.8, tags=["x"])
        b = AIAnswer(name="f", code="// part2", confidence=0.4, tags=["y"])
        merged = merge_answers([a, b])
        self.assertEqual(merged.name, "f")
        self.assertAlmostEqual(merged.confidence, 0.4)
        self.assertIn("x", merged.tags)
        self.assertIn("часть 2/2", merged.code)


if __name__ == "__main__":
    unittest.main()
