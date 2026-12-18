"""A modal can cover an unrelated inbox or table of similar data."""
from pathlib import Path
import sys
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from screen_guide.inference import analyze_frames


def screen():
    image = Image.new("RGB", (1280, 720), "#878787")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1279, 65), fill="#f2f2f2")
    draw.rectangle((420, 120, 1019, 599), fill="white")
    draw.rectangle((765, 526, 945, 578), fill="#219090")
    draw.text((451, 153), "Selected 4 of 4", fill="black")
    draw.text((124, 220), "Background account", fill="black")
    return image


@pytest.mark.parametrize("rect,color", [
    (None, 255), ((0, 90, 535, 300), 245), ((290, 150, 350, 210), 255),
    ((110, 40, 510, 320), 168), ((4, 4, 636, 356), 245),
])
def test_no_isolation_without_a_distinct_interior_foreground(rect, color):
    from screen_guide.visual_context import foreground_box
    image = Image.new("L", (640, 360), 155)
    if rect:
        ImageDraw.Draw(image).rectangle(rect, fill=color)
    assert foreground_box(image) is None


def test_foreground_coordinates_are_in_the_original_image():
    from screen_guide.visual_context import foreground_box
    box = foreground_box(screen())
    assert box is not None
    assert all(abs(n - expected) <= 6 for n, expected in zip(box, (420, 120, 1020, 600)))


def test_background_is_excluded_from_model_but_original_evidence_is_intact(tmp_path, monkeypatch):
    import openvino_genai as genai
    (tmp_path / "openvino_language_model.xml").touch()
    screen().save(tmp_path / "screen.png")
    original = (tmp_path / "screen.png").read_bytes()
    rows = [{"text": text, "confidence": .97, "box": [[x, 150], [x+90, 150], [x+90, 175], [x, 175]]}
            for x, text in ((130, "背景列表"), (470, "弹窗内文字"))]
    frames = [{"id": "screen", "timestamp_seconds": 0, "image": "screen.png", "ocr": rows.copy()}]
    calls = []

    def generate(prompt, *, images, **kwargs):
        calls.append((prompt, images[0].data.shape))
        return SimpleNamespace(texts=['{"title":"确认窗口","description":"画面显示确认窗口"}'])

    monkeypatch.setattr(genai, "VLMPipeline", lambda *args, **kwargs: SimpleNamespace(generate=generate))
    config = {"resolved_model_dir": tmp_path, "device": "CPU", "max_new_tokens": 220,
              "duration_seconds": 2, "analysis_max_edge": 960}
    steps, _ = analyze_frames(frames, tmp_path, config, lambda _: None)
    prompt, shape = calls[0]
    assert "背景列表" not in prompt and "弹窗内文字" in prompt
    assert 475 <= shape[1] <= 485 and 595 <= shape[2] <= 605
    assert len(frames[0]["analysis_region"]["box"]) == 4
    assert frames[0]["ocr"] == rows and steps[0]["observed_text"] == ["弹窗内文字"]
    assert steps[0]["image"] == "screen.png" and (tmp_path / "screen.png").read_bytes() == original
