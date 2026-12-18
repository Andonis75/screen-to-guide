"""Copyable text stays bound to its reviewed source and exact bytes."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from screen_guide.commands import command_markdown, command_review_sha256, validate_commands


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "frames").mkdir()
        self.picture = self.root / "frames" / "terminal.png"
        self.picture.write_bytes(b"fixed source image fixture")
        self.source = {"sha256": "a" * 64, "duration_seconds": 7200}
        code = 'python "D:\\教程\\run.py" --name "a b"\n  # 原样保留缩进和中文\n'
        self.command = {"id": "start-service", "title": "启动服务", "language": "powershell",
                        "code": code, "step_number": 1,
                        "execution_context": "在项目文件夹打开 PowerShell。", "expected_result": "终端显示服务地址。",
                        "evidence": [{"image": "frames/terminal.png", "timestamp_seconds": 7190,
                                      "source_sha256": self.source["sha256"],
                                      "sha256": hashlib.sha256(self.picture.read_bytes()).hexdigest()}],
                        "verification": {"status": "reviewed", "code_sha256": hashlib.sha256(code.encode()).hexdigest(),
                                         "reviewer": "independent-reviewer", "notes": "逐字符对照终端原画面。"}}
        self.command["verification"]["content_sha256"] = command_review_sha256(self.command)

    def validate(self, command=None):
        return validate_commands([self.command if command is None else command], self.root, self.source,
                                 step_count=2, start_seconds=7100, end_seconds=7200)[0]

    def test_preserves_exact_text_and_does_not_mutate_input(self):
        before = copy.deepcopy(self.command)
        checked = self.validate()
        self.assertEqual(self.command, before)
        self.assertEqual(checked["code"], before["code"])
        self.assertEqual(checked["replacements"], [])
        markdown = "\n".join(command_markdown(checked))
        self.assertIn(before["code"], markdown)
        self.assertIn("01:59:50", markdown)
        self.assertNotIn("independent-reviewer", markdown)
        self.assertNotIn("reviewed", markdown)

    def test_mutated_code_and_image_invalidate_review(self):
        changed = copy.deepcopy(self.command)
        changed["code"] = changed["code"].replace("a b", "a-b")
        with self.assertRaisesRegex(ValueError, "changed after review"):
            self.validate(changed)
        self.picture.write_bytes(b"different image bytes")
        with self.assertRaisesRegex(ValueError, "image changed"):
            self.validate()

    def test_evidence_at_chapter_end_is_rejected_even_with_matching_review(self):
        command = copy.deepcopy(self.command)
        command["evidence"][0]["timestamp_seconds"] = 7200
        command["verification"]["content_sha256"] = command_review_sha256(command)
        with self.assertRaisesRegex(ValueError, "outside the relevant chapter/step"):
            self.validate(command)

    def test_missing_review_source_or_context_is_rejected(self):
        changes = [lambda c: c.pop("verification"),
                   lambda c: c["verification"].update(status="pending"),
                   lambda c: c["verification"].update(reviewer=""),
                   lambda c: c["verification"].update(notes=""),
                   lambda c: c.update(execution_context=""),
                   lambda c: c.update(expected_result=""),
                   lambda c: c.update(evidence=[]),
                   lambda c: c["evidence"][0].update(source_sha256="b" * 64),
                   lambda c: c["evidence"][0].update(timestamp_seconds=7099),
                   lambda c: c["evidence"][0].update(timestamp_seconds=7201),
                   lambda c: c.update(step_number=0),
                   lambda c: c.update(step_number=True),
                   lambda c: c.update(step_number=3),
                   lambda c: c.update(language="bash\n<script>"),
                   lambda c: c.update(id="wrong id")]
        for mutate in changes:
            command = copy.deepcopy(self.command)
            mutate(command)
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.validate(command)
        with self.assertRaises(ValueError):
            validate_commands([self.command], self.root, {}, step_count=1)
        with self.assertRaises(ValueError):
            validate_commands([self.command, self.command], self.root, self.source, step_count=1)

    def test_invisible_text_is_rejected_not_silently_rewritten(self):
        for char in ("\u200b", "\u202e", "\x00", "\u00a0", "\u034f", "\u2060", "\ufeff", "\ufe0f", "\r"):
            command = copy.deepcopy(self.command)
            command["code"] = "echo a" + char + "b"
            command["verification"]["code_sha256"] = hashlib.sha256(command["code"].encode()).hexdigest()
            with self.subTest(char=repr(char)), self.assertRaises(ValueError):
                self.validate(command)
        command = copy.deepcopy(self.command)
        command["code"] = "first\r\n\tsecond\r\n"
        command["verification"]["code_sha256"] = hashlib.sha256(command["code"].encode()).hexdigest()
        command["verification"]["content_sha256"] = command_review_sha256(command)
        self.assertEqual(self.validate(command)["code"], command["code"])

    def test_evidence_path_escape_missing_and_symlink_are_rejected(self):
        for path in ("../secret.png", "frames/../secret.png", "https://example.org/a.png", "C:/a.png",
                     "frames\\terminal.png", "frames/missing.png", "frames/terminal.png?x", "frames/x.svg"):
            command = copy.deepcopy(self.command)
            command["evidence"][0]["image"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.validate(command)
        link = self.root / "frames" / "linked.png"
        try:
            link.symlink_to(self.picture)
        except OSError:
            return  # Other path checks above still run on Windows without symlink privileges.
        command = copy.deepcopy(self.command)
        command["evidence"][0]["image"] = "frames/linked.png"
        with self.assertRaisesRegex(ValueError, "symlinks"):
            self.validate(command)

    def test_placeholder_explanation_must_match_the_exact_code(self):
        self.command["replacements"] = [{"placeholder": "D:\\教程\\run.py", "description": "替换为自己的脚本路径。"}]
        self.command["verification"]["content_sha256"] = command_review_sha256(self.command)
        checked = self.validate()
        self.assertEqual(checked["replacements"], self.command["replacements"])
        self.command["replacements"][0]["placeholder"] = "NONEXISTENT"
        with self.assertRaisesRegex(ValueError, "occur in the code"):
            self.validate()

    def test_long_backticks_and_markup_remain_inert_code(self):
        code = '````\n<script>alert("code only")</script>\n'
        self.command["code"] = code
        self.command["verification"]["code_sha256"] = hashlib.sha256(code.encode()).hexdigest()
        self.command["verification"]["content_sha256"] = command_review_sha256(self.command)
        checked = self.validate()
        markdown = "\n".join(command_markdown(checked))
        self.assertIn("`````powershell\n" + code + "\n`````", markdown)

    def test_context_step_and_evidence_changes_invalidate_existing_review(self):
        changes = [lambda c: c.update(step_number=2), lambda c: c.update(title="另一个用途"),
                   lambda c: c.update(execution_context="在另一个系统中运行"),
                   lambda c: c.update(expected_result="不同结果"), lambda c: c.update(language="bash"),
                   lambda c: c["evidence"][0].update(timestamp_seconds=7191),
                   lambda c: c.update(replacements=[{"placeholder": "a b", "description": "改变参数"}])]
        for mutate in changes:
            command = copy.deepcopy(self.command)
            mutate(command)
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "changed after review"):
                self.validate(command)

    def test_json_syntax_is_checked_without_running_any_code(self):
        for code, valid in [('{"servers":{"local":{"port":8010}}}', True), ('{"a":}', False),
                            ('{"value":NaN}', False), ('{"value":Infinity}', False),
                            ('{"value":1e9999}', False), ('{"a":1,"a":2}', False)]:
            command = copy.deepcopy(self.command)
            command.update(language="json", code=code)
            command["verification"]["code_sha256"] = hashlib.sha256(code.encode()).hexdigest()
            command["verification"]["content_sha256"] = command_review_sha256(command)
            with self.subTest(code=code):
                if valid:
                    self.assertEqual(self.validate(command)["code"], code)
                else:
                    with self.assertRaisesRegex(ValueError, "valid JSON"):
                        self.validate(command)

    def test_empty_commands_do_not_add_requirements_to_legacy_guides(self):
        self.assertEqual(validate_commands([], self.root, {}, step_count=0), [])

    def test_command_array_order_agrees_with_operation_order(self):
        first = copy.deepcopy(self.command)
        second = copy.deepcopy(self.command)
        second.update(id="later-command", step_number=2)
        second["verification"]["content_sha256"] = command_review_sha256(second)
        checked = validate_commands([first, second], self.root, self.source, step_count=2)
        self.assertEqual([command["step_number"] for command in checked], [1, 2])
        with self.assertRaisesRegex(ValueError, "must not decrease"):
            validate_commands([second, first], self.root, self.source, step_count=2)


if __name__ == "__main__":
    unittest.main()
