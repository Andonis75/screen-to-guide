import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from screen_guide.inference import analyze_frames, evidence_steps, parse_observation


def test_observation_cannot_choose_evidence_paths_timestamps_or_approval():
    result = parse_observation('```json\n{"title":"导出结果", "description":"显示完成提示", "timestamp_seconds":999,"image":"https://x/a.png","review_status":"confirmed"}\n```')
    assert set(result) == {"title", "description", "uncertainty"}
    assert result["title"] == "导出结果"


@pytest.mark.parametrize("raw", ['{"title": "", "description":"x"}', "not json", "[1,2]", '{"title":3,"description":"x"}', "x" * 20001])
def test_invalid_model_output_is_not_a_step(raw):
    with pytest.raises(ValueError):
        parse_observation(raw)


def test_reasoning_is_never_used_as_an_observation():
    draft = '{"title":"猜测","description":"假设已经成功"}'
    answer = '{"title":"确认窗口","description":"画面显示确认窗口"}'
    assert parse_observation(f"<think>{draft}</think>\n{answer}")["title"] == "确认窗口"
    assert parse_observation(f"{draft}</think>{answer}")["title"] == "确认窗口"
    with pytest.raises(ValueError):
        parse_observation("<think>" + draft)
    with pytest.raises(ValueError):
        parse_observation("<think>" + draft + "</think>")


@pytest.mark.parametrize("architecture,focused", [("qwen3_5", False), ("qwen3_5", True), ("qwen2_5_vl", False)])
def test_image_requests_are_independent_and_bound_to_one_frame(tmp_path, monkeypatch, architecture, focused):
    import openvino_genai as genai
    from PIL import Image
    from types import SimpleNamespace

    model = tmp_path / "model"
    model.mkdir()
    (model / "openvino_language_model.xml").touch()
    (model / "config.json").write_text(json.dumps({"model_type": architecture}))
    frames = []
    for index, color in enumerate(("red", "blue")):
        filename = f"{color}.png"
        Image.new("RGB", (32, 32), color).save(tmp_path / filename)
        frames.append({"id": color, "timestamp_seconds": index, "image": filename,
                       "ocr": [{"text": f"only-{color}", "confidence": 0.99}]})
    requests = []

    def generate(prompt, *, images, max_new_tokens, do_sample):
        requests.append((prompt, images[0].data[0, 0, 0].tolist()))
        assert len(images) == 1 and not do_sample and max_new_tokens == 220
        return SimpleNamespace(texts=['{"title":"控件","description":"画面显示按钮"}'])

    monkeypatch.setattr(genai, "VLMPipeline", lambda *args, **kwargs: SimpleNamespace(generate=generate))
    config = {"resolved_model_dir": model, "device": "CPU", "max_new_tokens": 220,
              "duration_seconds": 2, "analysis_max_edge": 960}
    if focused:
        config["selected_frame_ids"] = [f["id"] for f in frames]
    steps, info = analyze_frames(frames, tmp_path, config, lambda _: None)
    assert info["analyzed_frames"] == 2
    assert [step["frame_ids"] for step in steps] == [["red"], ["blue"]]
    assert [pixel for _, pixel in requests] == [[255, 0, 0], [0, 0, 255]]
    for (request, _), frame in zip(requests, frames):
        if architecture == "qwen3_5":
            assert request.get_extra_context()["enable_thinking"] is False
            assert len(request.get_messages()) == 1
            prompt = request.get_messages()[0]["content"]
        else:
            prompt = request
        assert prompt.count("only-") == 1 and f"only-{frame['id']}" in prompt
        assert ("勾选标记" in prompt) is focused
        if not focused:
            assert "不猜测按钮是否可点击" in prompt


def test_evidence_keeps_source_time_and_requires_review():
    frames = [{"id":"f1", "timestamp_seconds":1.2, "image":"frames/f1.jpg", "ocr":[{"text":"候选", "confidence":0.9}, {"text":"低分", "confidence":0.2}]},
              {"id":"f2", "timestamp_seconds":3.4, "image":"frames/f2.jpg"}]
    steps = evidence_steps(frames, 9)
    assert [s["timestamp_seconds"] for s in steps] == [1.2,3.4]
    assert [s["end_seconds"] for s in steps] == [3.4,9]
    assert all(s["review_status"] == "pending" for s in steps)
    assert steps[0]["observed_text"] == ["候选"]


@pytest.mark.parametrize("where", ["load", "generate"])
def test_memory_exhaustion_stops_without_repeating_the_heavy_request(tmp_path, monkeypatch, where):
    from types import SimpleNamespace
    import openvino_genai as genai
    from PIL import Image

    (tmp_path / "openvino_language_model.xml").touch()
    Image.new("RGB", (32, 32)).save(tmp_path / "screen.png")
    calls = []

    def pipeline(*args, **kwargs):
        calls.append("load")
        if where == "load":
            raise MemoryError()

        def generate(*args, **kwargs):
            calls.append("generate")
            raise RuntimeError("std::bad_alloc")

        return SimpleNamespace(generate=generate)

    monkeypatch.setattr(genai, "VLMPipeline", pipeline)
    frames = [{"id": str(i), "image": "screen.png", "timestamp_seconds": i} for i in range(2)]
    config = {"resolved_model_dir": tmp_path, "device": "CPU", "duration_seconds": 2,
              "max_new_tokens": 220, "analysis_max_edge": 960, "selected_model": "qwen3.8"}
    with pytest.raises(RuntimeError, match="--model-id qwen3.5"):
        analyze_frames(frames, tmp_path, config, lambda _: None)
    assert calls == (["load"] if where == "load" else ["load", "generate"])


def test_cpu_low_memory_keeps_original_and_limits_model_input(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PIL import Image
    import openvino_genai as genai

    (tmp_path / "openvino_language_model.xml").touch()
    Image.new("RGB", (1280, 720), "blue").save(tmp_path / "screen.png")
    seen = {}

    def pipeline(path, device, **properties):
        seen["properties"] = properties

        def generate(prompt, *, images, **kwargs):
            seen["shape"] = images[0].data.shape
            return SimpleNamespace(texts=['{"title":"状态","description":"画面显示蓝色背景"}'])

        return SimpleNamespace(generate=generate)

    monkeypatch.setattr(genai, "VLMPipeline", pipeline)
    config = {"resolved_model_dir": tmp_path, "device": "CPU", "duration_seconds": 2,
              "max_new_tokens": 220, "analysis_max_edge": 960, "low_memory": True}
    frames = [{"id": "test", "image": "screen.png", "timestamp_seconds": 0}]
    _, metadata = analyze_frames(frames, tmp_path, config, lambda _: None)
    assert seen["properties"]["NUM_STREAMS"] == 1
    assert 1 <= seen["properties"]["INFERENCE_NUM_THREADS"] <= 4
    assert seen["shape"] == (1, 288, 512, 3)
    assert metadata["analysis_max_edge"] == 512
    with Image.open(tmp_path / "screen.png") as original:
        assert original.size == (1280, 720)
