"""Command evidence must bind readable original pixels to real source times."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import extract_command_evidence as command_evidence
from screen_guide import media


class EvidenceBoundsTests(unittest.TestCase):
    def test_bad_intervals_density_and_crop_rejected_before_media_access(self):
        cases = [dict(start=-1, end=2), dict(start=1, end=1), dict(start=0, end=31),
                 dict(start=0, end=float("nan")), dict(start=True, end=2),
                 dict(start=0, end=30, fps=8), dict(start=0, end=2, fps=.1),
                 dict(start=0, end=2, crop=(-1, 0, 20, 20)),
                 dict(start=0, end=2, crop=(0, 0, 20, False)),
                 dict(start=0, end=2, select_best=0)]
        for values in cases:
            with self.subTest(values=values), self.assertRaises(media.MediaError):
                command_evidence.extract_evidence(Path("missing.mp4"), Path("unused"), **values)

    def test_sharpness_ranks_blur_but_never_returns_verification(self):
        from PIL import Image, ImageDraw, ImageFilter
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        for x in range(10, 300, 8):
            draw.line((x, 20, x, 160), fill="black", width=2)
        self.assertGreater(command_evidence._sharpness(image),
                           command_evidence._sharpness(image.filter(ImageFilter.GaussianBlur(3))))

    def test_review_shortlist_keeps_later_command_states_when_early_frames_are_sharper(self):
        frames = [dict(id=str(i), timestamp_seconds=i, sharpness_score=100 if i < 3 else 50)
                  for i in range(9)]
        result = command_evidence._review_candidates(frames, 3)
        self.assertEqual([f['id'] for f in result], ['2', '5', '8'])
        self.assertTrue(any(f['timestamp_seconds'] >= 6 for f in result))

    def test_review_shortlist_handles_fewer_frames_than_requested_without_duplicates(self):
        frames = [dict(id=str(i), timestamp_seconds=i, sharpness_score=i) for i in range(2)]
        self.assertEqual(command_evidence._review_candidates(frames, 8), frames)
        self.assertEqual(command_evidence._review_candidates([], 3), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class EvidenceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime = Path(__file__).resolve().parents[1] / ".runtime" / "tests"
        runtime.mkdir(parents=True, exist_ok=True)
        cls.temporary = tempfile.TemporaryDirectory(prefix="command-evidence-", dir=runtime)
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "原视频 带偏移.mkv"
        cls.ffmpeg, cls.ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        subprocess.run([cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30000/1001:duration=3",
                        "-vf", "select='not(mod(n,3))',setpts=PTS+5/TB", "-fps_mode", "vfr",
                        "-c:v", "ffv1", str(cls.source)], check=True, capture_output=True, timeout=30)
        result = subprocess.run([cls.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_frames",
                                 "-show_entries", "frame=pts:stream=time_base:format=start_time", "-of", "json",
                                 str(cls.source)], check=True, capture_output=True, timeout=30)
        cls.native = json.loads(result.stdout)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def extract(self, directory, **options):
        return command_evidence.extract_evidence(self.source, self.root / directory,
                  ffmpeg=self.ffmpeg, ffprobe=self.ffprobe, **options)

    def test_original_frames_crops_times_hashes_and_pending_status(self):
        from PIL import Image, ImageChops
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        result = self.extract("原图与裁切", start=.3, end=2.5, fps=3,
                              crop=(24, 35, 170, 80), select_best=2)
        output = self.root / "原图与裁切"
        native_pts = {item["pts"] for item in self.native["frames"]}
        origin = float(self.native["format"]["start_time"])
        self.assertGreater(len(result["frames"]), 2)
        for frame in result["frames"]:
            self.assertIn(frame["source_pts"], native_pts)
            self.assertEqual(frame["source_time_base"], self.native["streams"][0]["time_base"])
            num, den = map(int, frame["source_time_base"].split("/"))
            self.assertAlmostEqual(frame["timestamp_seconds"], frame["source_pts"] * num / den - origin)
            self.assertTrue(.3 <= frame["timestamp_seconds"] <= 2.5)
            self.assertEqual(frame["sha256"], hashlib.sha256((output / frame["image"]).read_bytes()).hexdigest())
            crop = frame["crop"]
            self.assertEqual(crop["sha256"], hashlib.sha256((output / crop["image"]).read_bytes()).hexdigest())
            with Image.open(output / frame["image"]) as original, Image.open(output / crop["image"]) as cropped:
                self.assertEqual(original.size, (320, 180))
                self.assertEqual(cropped.size, (170, 80))
                self.assertIsNone(ImageChops.difference(original.crop((24, 35, 194, 115)), cropped).getbbox())
        chosen = [next(f for f in result['frames'] if f['id'] == identity)
                  for identity in result['selected_frame_ids']]
        midpoint = len(result['frames']) // 2
        self.assertIn(chosen[0], result['frames'][:midpoint])
        self.assertIn(chosen[1], result['frames'][midpoint:])
        self.assertEqual(len(result['sharpest_frame_ids']), 2)
        self.assertEqual(result["review"]["status"], "pending")
        self.assertEqual(result["source"]["sha256"], before)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)
        self.assertEqual(json.loads((output / "command-evidence.json").read_text(encoding="utf-8")), result)

    def test_late_interval_uses_seek_and_keeps_original_pts(self):
        late = self.root / "long timeline.mkv"
        subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                        "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=2:duration=120",
                        "-vf", "setpts=PTS+5/TB", "-c:v", "ffv1", str(late)],
                       check=True, capture_output=True, timeout=30)
        with patch.object(media, "_run", wraps=media._run) as recorded:
            result = command_evidence.extract_evidence(late, self.root / "late", start=115, end=119,
                       fps=1, ffmpeg=self.ffmpeg, ffprobe=self.ffprobe)
        command = next(call.args[0] for call in recorded.call_args_list if "-copyts" in call.args[0])
        self.assertEqual(command[command.index("-ss") + 1], "114")
        self.assertLess(command.index("-ss"), command.index("-i"))
        self.assertTrue(all(115 <= frame["timestamp_seconds"] <= 119 for frame in result["frames"]))
        self.assertGreaterEqual(result["frames"][0]["source_pts"], 120000)
        self.assertEqual(result["frames"][-1]["timestamp_seconds"], 119)

    def test_nonempty_output_and_out_of_frame_crop_are_not_overwritten(self):
        output = self.root / "keep"
        output.mkdir()
        sentinel = output / "preserve.txt"
        sentinel.write_text("original")
        with self.assertRaisesRegex(media.MediaError, "new or empty"):
            self.extract("keep", start=0, end=1)
        self.assertEqual(sentinel.read_text(), "original")
        for name, values in (("bad-crop", dict(crop=(300, 20, 30, 20))),
                             ("too-long", dict(end=5))):
            arguments = dict(start=0, end=1)
            arguments.update(values)
            with self.assertRaises(media.MediaError):
                self.extract(name, **arguments)
            self.assertFalse((self.root / name).exists())

    def test_symlinked_output_parent_rejected(self):
        target = self.root / "outside"
        target.mkdir()
        alias = self.root / "alias"
        try:
            alias.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("OS does not grant symbolic-link creation")
        with self.assertRaisesRegex(media.MediaError, "links or junctions"):
            self.extract("alias/escape", start=0, end=1)
        self.assertFalse((target / "escape").exists())

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_windows_junction_output_parent_rejected(self):
        target = self.root / "junction-target"
        target.mkdir()
        marker = target / "keep.txt"
        marker.write_text("preserve")
        alias = self.root / "junction-alias"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(alias), str(target)],
                                capture_output=True, timeout=10)
        if result.returncode:
            self.skipTest("OS does not grant junction creation")
        try:
            with self.assertRaisesRegex(media.MediaError, "links or junctions"):
                self.extract("junction-alias/escape", start=0, end=1)
            self.assertFalse((target / "escape").exists())
            self.assertEqual(marker.read_text(), "preserve")
        finally:
            # rmdir removes only this created junction, never its target.
            alias.rmdir()

    def test_pixel_budget_is_checked_before_decode(self):
        metadata = media.probe_media(self.source, self.ffprobe)
        metadata.update(width=8000, height=4000)
        with patch.object(media, "probe_media", return_value=metadata), self.assertRaisesRegex(media.MediaError, "pixel budget"):
            self.extract("too-large", start=0, end=2, fps=8)
        self.assertFalse((self.root / "too-large").exists())

    def test_cli_supports_chinese_paths_and_returns_pending_evidence(self):
        output = self.root / "命令行结果"
        result = subprocess.run([sys.executable, str(Path(command_evidence.__file__)), str(self.source),
                                 "--start", ".3", "--end", "1.5", "--fps", "2", "--crop", "20,20,120,60",
                                 "--output-dir", str(output), "--ffmpeg", self.ffmpeg, "--ffprobe", self.ffprobe],
                                capture_output=True, timeout=30, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["review_status"], "pending")
        self.assertTrue(Path(report["manifest"]).is_file())


if __name__ == "__main__":
    unittest.main()
