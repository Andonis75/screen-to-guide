"""Public entry point behavior with short, explicitly synthetic video fixtures."""
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("screen_guide_cli", SCRIPTS / "run.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def invoke(arguments):
    output, errors = io.StringIO(), io.StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        code = cli.main(arguments + ["--format", "json"])
    return code, json.loads(output.getvalue()), errors.getvalue()


class CLIUnitTests(unittest.TestCase):
    def test_low_memory_priority_only_changes_current_worker_and_restores_on_failure(self):
        class Kernel:
            def __init__(self):
                self.level, self.priority, self.handles = 5, 0x20, []

            def GetProcessInformation(self, handle, kind, data, size):
                self.handles.append(handle.value)
                data._obj.value = self.level
                return True

            def SetProcessInformation(self, handle, kind, data, size):
                self.handles.append(handle.value)
                self.level = data._obj.value
                return True

            def GetPriorityClass(self, handle):
                self.handles.append(handle.value)
                return self.priority

            def SetPriorityClass(self, handle, priority):
                self.handles.append(handle.value)
                self.priority = priority
                return True

        import ctypes
        api = Kernel()
        with mock.patch("screen_guide.memory._windows_kernel", return_value=api):
            with cli.inference_priority(False):
                self.assertEqual(api.handles, [])
            with self.assertRaisesRegex(RuntimeError, "inference"):
                with cli.inference_priority(True):
                    self.assertEqual((api.level, api.priority), (3, 0x4000))
                    raise RuntimeError("inference failed")
            self.assertEqual((api.level, api.priority), (5, 0x20))
            self.assertEqual(set(api.handles), {ctypes.c_void_p(-1).value})
            api.level, api.priority = 1, 0x40
            with cli.inference_priority(True):
                self.assertEqual((api.level, api.priority), (1, 0x40))

    def test_low_memory_priority_is_optional(self):
        for kernel in (None, object()):
            with mock.patch("screen_guide.memory._windows_kernel", return_value=kernel):
                with cli.inference_priority(True):
                    pass

    def test_new_installs_use_the_smaller_visual_model_by_default(self):
        default = cli.pinned_model(cli.configuration(), "vlm")
        self.assertEqual(default["model_id"], "OpenVINO/Qwen3.5-4B-int4-ov")
        self.assertEqual(default["alias"], "qwen3.5")

    def test_windows_memory_advice_is_specific_to_large_cpu_model(self):
        with mock.patch.object(cli, "windows_memory", return_value={
                "available_physical_mib": 12000, "available_commit_mib": 15000}):
            result = cli.memory_advice({"alias": "qwen3.8"}, "CPU")
            self.assertEqual(result["available_commit_mib"], 15000)
            self.assertIn("qwen3.5", result["warning"])
            self.assertIsNone(cli.memory_advice({"alias": "qwen3.5"}, "CPU"))
            self.assertIsNone(cli.memory_advice({"alias": "qwen3.8"}, "GPU"))
        with mock.patch.object(cli, "windows_memory", return_value=None):
            self.assertIsNone(cli.memory_advice({"alias": "qwen3.8"}, "CPU"))
        with mock.patch.object(cli, "windows_memory", return_value={
                "available_physical_mib": 25000, "available_commit_mib": 24000}):
            self.assertNotIn("warning", cli.memory_advice({"alias": "qwen3.8"}, "CPU"))

    def test_low_memory_is_cpu_only_and_preserves_user_thread_setting(self):
        import os
        with mock.patch.dict(os.environ, {"OPENBLAS_NUM_THREADS": "2"}):
            for flags in (["--device", "GPU"], ["--mode", "evidence"]):
                code, result, _ = invoke(["missing.mp4", "--low-memory", *flags])
                self.assertEqual(code, 1)
                self.assertIn("--low-memory", result["error"])
            self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], "2")

    def test_model_id_selects_the_same_snapshot_for_check_and_analysis(self):
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict("os.environ"), \
                mock.patch.object(tempfile, "tempdir", tempfile.gettempdir()), mock.patch.object(cli, "ROOT", Path(temporary)), \
                mock.patch.object(cli, "configuration", return_value=json.loads(
                    (SCRIPTS.parent / "config.json").read_text(encoding="utf-8"))):
            (cli.ROOT / "requirements.txt").write_text("", encoding="utf-8")
            code, result, _ = invoke(["--doctor", "--model-id", "qwen3.8"])
            self.assertEqual(code, 0)
            vlm = result["models"]["vlm"]
            self.assertEqual(vlm["model_id"], "OpenVINO/Qwen3.8-27B-int4-ov")
            self.assertFalse(vlm["assets_present"])
            self.assertIn("openvino_vision_embeddings_pos_model.bin", vlm["missing"])
            self.assertIn("openvino_vision_embeddings_merger_model.xml", vlm["missing"])
            code, result, _ = invoke(["missing.mp4", "--model-id", vlm["model_id"]])
            self.assertEqual(code, 1)
            self.assertIn("--prepare-model --model-id qwen3.8", result["error"])
            code, result, _ = invoke(["--doctor", "--model-id", "not-a-preset"])
            self.assertEqual(code, 1)
            self.assertIn("固定模型", result["error"])

    def test_only_an_implicit_selection_can_reuse_a_complete_older_install(self):
        config = cli.configuration()
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(cli, "ROOT", Path(temporary)):
            options = cli.parser().parse_args(["--doctor", "--model-id", "qwen2.5"])
            legacy = cli.visual_model_state(options, config)
            directory = Path(legacy["path"])
            directory.mkdir(parents=True)
            for name in legacy["missing"]:
                (directory / name).write_bytes(b"test")
            (directory / "config.json").write_text('{"model_type": "qwen2_5_vl"}')
            source = {"repo_id": legacy["model_id"], "revision": legacy["revision"]}
            (directory / "model_source.json").write_text(json.dumps(source))
            default = cli.visual_model_state(cli.parser().parse_args([]), config)
            self.assertTrue(default["assets_present"])
            self.assertEqual(default["model_id"], legacy["model_id"])
            self.assertTrue(default["fallback"])
            explicit = cli.visual_model_state(cli.parser().parse_args(["--model-id", "qwen3.8"]), config)
            self.assertFalse(explicit["assets_present"])
            self.assertNotEqual(explicit["path"], legacy["path"])
            source["revision"] = "different-snapshot"
            (directory / "model_source.json").write_text(json.dumps(source))
            self.assertFalse(cli.visual_model_state(options, config)["assets_present"])

    def test_large_model_requires_an_explicit_request_even_if_installed(self):
        config = cli.configuration()
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(cli, "ROOT", Path(temporary)):
            explicit = cli.parser().parse_args(["--model-id", "qwen3.8"])
            state = cli.visual_model_state(explicit, config)
            directory = Path(state["path"])
            directory.mkdir(parents=True)
            for name in state["missing"]:
                (directory / name).write_bytes(b"test")
            (directory / "config.json").write_text('{"model_type": "qwen3_5"}')
            (directory / "model_source.json").write_text(json.dumps(
                {"repo_id": state["model_id"], "revision": state["revision"]}))
            self.assertTrue(cli.visual_model_state(explicit, config)["assets_present"])
            default = cli.visual_model_state(cli.parser().parse_args([]), config)
            self.assertEqual(default["alias"], "qwen3.5")
            self.assertFalse(default["assets_present"])

    def test_missing_model_fails_before_extracting_or_creating_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "must-not-exist"
            with mock.patch("screen_guide.media.extract_frames") as extract:
                code, result, _ = invoke(["missing.mp4", "--model-dir", str(Path(temporary) / "no-model"),
                                         "--output-dir", str(destination)])
                self.assertEqual(code, 1)
                self.assertFalse(result["ok"])
                self.assertIn("--prepare-model", result["error"])
                extract.assert_not_called()
            self.assertFalse(destination.exists())

    def test_prepare_model_keeps_progress_off_json_stdout(self):
        def prepare(kind, model_id):
            print("download progress")
            return {"repo_id": "synthetic/test", "revision": "fixture"}
        with mock.patch("prepare_models.prepare", side_effect=prepare):
            code, result, errors = invoke(["--prepare-model", "--kind", "asr"])
        self.assertEqual(code, 0)
        self.assertEqual(result["kind"], "asr")
        self.assertIn("download progress", errors)

    def test_malformed_review_json_reports_structured_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "reviewed.json"
            malformed = [[], None, "text", {"schema_version": 1, "frames": "text"},
                         {"schema_version": 1, "frames": [None]}, {"schema_version": 1, "steps": {}},
                         {"schema_version": 1, "video": []}, {"schema_version": 1, "source": []},
                         {"schema_version": 1, "transcript": ["text"]}]
            for value in malformed:
                with self.subTest(value=value):
                    source.write_text(json.dumps(value), encoding="utf-8")
                    code, result, _ = invoke(["--render-manifest", str(source)])
                    self.assertEqual(code, 1)
                    self.assertFalse(result["ok"])
                    self.assertFalse((Path(temporary) / "guide.html").exists())
            source.write_text("[" * 2000 + "0" + "]" * 2000, encoding="utf-8")
            code, result, _ = invoke(["--render-manifest", str(source)])
            self.assertEqual(code, 1)
            self.assertIn("嵌套过深", result["error"])

    def test_render_does_not_mask_internal_type_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "reviewed.json"
            source.write_text('{"schema_version":1}', encoding="utf-8")
            with mock.patch("screen_guide.render._validate", side_effect=TypeError("internal bug")):
                with self.assertRaisesRegex(TypeError, "internal bug"):
                    invoke(["--render-manifest", str(source)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Local FFmpeg is required")
class CLIIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="screen-guide-cli-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "synthetic-fixture.mp4"
        subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "lavfi",
                        "-i", "testsrc2=size=320x180:rate=5:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(cls.source)], check=True, capture_output=True, timeout=30)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_evidence_export_review_and_overwrite_guard(self):
        destination = self.root / "guide"
        code, result, errors = invoke([str(self.source), "--mode", "evidence", "--no-ocr", "--max-frames", "3",
                                       "--sample-interval", ".5", "--output-dir", str(destination)])
        self.assertEqual(code, 0, errors)
        self.assertEqual(result["frame_count"], 3)
        manifest = json.loads((destination / "steps.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["processing"]["local_only"])
        self.assertEqual(manifest["processing"]["mode"], "evidence")
        self.assertEqual(manifest["video"], "source.mp4")
        self.assertEqual(manifest["processing"]["playback"]["status"], "source_copy")
        self.assertFalse(manifest["processing"]["playback"]["derived_copy"])
        self.assertTrue(all(step["review_status"] == "pending" for step in manifest["steps"]))
        self.assertEqual(cli.sha256(self.source), cli.sha256(destination / "source.mp4"))
        self.assertIn("原始时间戳", errors)
        manifest["steps"][0]["review_status"] = "confirmed"
        manifest["steps"][0]["title"] = "人工复核后的标题"
        reviewed = destination / "steps-reviewed.json"
        reviewed.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        code, result, _ = invoke(["--render-manifest", str(reviewed)])
        self.assertEqual(code, 1)
        self.assertIn("--overwrite-guide", result["error"])
        code, result, errors = invoke(["--render-manifest", str(reviewed), "--overwrite-guide"])
        self.assertEqual(code, 0, errors)
        rebuilt = json.loads((destination / "steps.json").read_text(encoding="utf-8"))
        self.assertEqual(rebuilt["steps"][0]["review_status"], "confirmed")
        self.assertEqual(rebuilt["steps"][0]["title"], "人工复核后的标题")
        code, result, _ = invoke([str(self.source), "--mode", "evidence", "--no-ocr", "--output-dir", str(destination)])
        self.assertEqual(code, 1)
        self.assertIn("空目录", result["error"])

    def test_no_copy_no_audio_and_portable_json_stdout(self):
        from screen_guide import media
        destination = self.root / "no-copy"
        with mock.patch("screen_guide.media.extract_audio", wraps=media.extract_audio) as audio:
            code, result, errors = invoke([str(self.source), "--mode", "evidence", "--no-ocr", "--transcribe", "--no-copy-video",
                                           "--max-frames", "1", "--output-dir", str(destination), "--ffprobe", shutil.which("ffprobe")])
        self.assertEqual(audio.call_args.kwargs["ffprobe"], str(Path(shutil.which("ffprobe")).resolve()))
        self.assertEqual(code, 0, errors)
        manifest = json.loads((destination / "steps.json").read_text(encoding="utf-8"))
        self.assertIsNone(manifest["video"])
        self.assertIsNone(manifest["processing"]["playback"])
        self.assertEqual(manifest["transcript"], [])
        self.assertTrue(any("没有音轨" in warning for warning in result["warnings"]))
        self.assertFalse((destination / "source.mp4").exists())

    def test_selected_frame_preserves_source_id_time_and_end(self):
        args = [str(self.source), "--mode", "evidence", "--no-ocr", "--no-copy-video",
                "--max-frames", "3", "--sample-interval", ".5"]
        full, focus = self.root / "full", self.root / "focus"
        code, _, errors = invoke(args + ["--output-dir", str(full)])
        self.assertEqual(code, 0, errors)
        baseline = json.loads((full / "steps.json").read_text(encoding="utf-8"))
        code, result, errors = invoke(args + ["--only-frame", "2", "--output-dir", str(focus)])
        self.assertEqual(code, 0, errors)
        self.assertEqual(result["frame_count"], 1)
        self.assertIsNone(result["model"])
        actual = json.loads((focus / "steps.json").read_text(encoding="utf-8"))
        self.assertEqual(actual["frames"], baseline["frames"][1:2])
        self.assertEqual(actual["steps"][0]["end_seconds"], baseline["frames"][2]["timestamp_seconds"])
        self.assertEqual(actual["processing"]["selected_frame_ids"], ["frame-0002"])
        self.assertEqual(actual["processing"]["skill_version"], cli.configuration()["version"])
        name = actual["frames"][0]["image"]
        self.assertEqual(cli.sha256(focus / name), cli.sha256(full / name))
        self.assertEqual(list((focus / "frames").iterdir()), [focus / name])
        code, result, _ = invoke(args + ["--only-frame", "4", "--output-dir", str(self.root / "outside")])
        self.assertEqual(code, 1)
        self.assertIn("--only-frame", result["error"])

    def test_frame_filter_keeps_order_without_extending_steps_across_gaps(self):
        out = self.root / "two-frames"
        args = [str(self.source), "--mode", "evidence", "--no-ocr", "--no-copy-video",
                "--max-frames", "3", "--sample-interval", ".5", "--output-dir", str(out)]
        code, _, errors = invoke(args + ["--only-frame", "3", "--only-frame", "1", "--only-frame", "3"])
        self.assertEqual(code, 0, errors)
        data = json.loads((out / "steps.json").read_text(encoding="utf-8"))
        self.assertEqual([f["id"] for f in data["frames"]], ["frame-0001", "frame-0003"])
        first, last = data["steps"]
        self.assertLess(first["end_seconds"], last["timestamp_seconds"])
        self.assertEqual(last["end_seconds"], data["source"]["duration_seconds"])


if __name__ == "__main__":
    unittest.main()
