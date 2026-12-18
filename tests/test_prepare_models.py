import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import prepare_models
from screen_guide.models import model_state, pinned_model


@pytest.fixture
def model_root():
    with tempfile.TemporaryDirectory(prefix="screen-guide-model-test-") as directory:
        yield Path(directory)


def test_explicit_default_model_keeps_pinned_revision(model_root, monkeypatch):
    tmp_path = model_root
    config = {"model_id": "example/model", "model_revision": "pinned-commit", "model_dir": "models/vlm"}
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(prepare_models, "ROOT", tmp_path)
    requested = []

    class FakeApi:
        def model_info(self, repo, revision=None):
            requested.append((repo, revision))
            return SimpleNamespace(sha=revision or "unwanted-latest")

    def download(repo, revision, local_dir, **kwargs):
        Path(local_dir).mkdir(parents=True)
        requested.append((repo, revision))
        for name in model_state(local_dir, spec=pinned_model(config, "vlm"))["missing"]:
            if name != "model_source.json":
                (Path(local_dir) / name).write_bytes(b"{}")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=FakeApi, snapshot_download=download))
    source = prepare_models.prepare(model_id="example/model")
    assert requested == [("example/model", "pinned-commit"), ("example/model", "pinned-commit")]
    assert source["revision"] == "pinned-commit"


def test_custom_model_rejected_before_network_request(model_root, monkeypatch):
    tmp_path = model_root
    config = {"model_id": "example/model", "model_revision": "pinned", "model_dir": "models/vlm"}
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(prepare_models, "ROOT", tmp_path)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=lambda: pytest.fail("Unexpected network call"), snapshot_download=lambda **kw: None))
    with pytest.raises(ValueError, match="固定模型"):
        prepare_models.prepare(model_id="another/model")


def test_preset_download_uses_its_own_revision_and_directory(model_root, monkeypatch):
    config = json.loads((prepare_models.ROOT / "config.json").read_text(encoding="utf-8"))
    (model_root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(prepare_models, "ROOT", model_root)
    requests = []

    class FakeApi:
        def model_info(self, repo, revision):
            return SimpleNamespace(sha=revision)

    def download(repo, revision, local_dir, **kwargs):
        requests.append((repo, revision, Path(local_dir)))
        directory = Path(local_dir)
        directory.mkdir(parents=True)
        spec = pinned_model(config, "vlm", repo)
        for name in model_state(directory, spec=spec)["missing"]:
            if name != "model_source.json":
                (directory / name).write_bytes(b"test")
        (directory / "config.json").write_text(json.dumps({"model_type": spec["model_type"]}))

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=FakeApi, snapshot_download=download))
    for alias in ("qwen3.8", "qwen3.5", "qwen2.5"):
        prepare_models.prepare(model_id=alias)
    assert [r[0] for r in requests] == ["OpenVINO/Qwen3.8-27B-int4-ov", "OpenVINO/Qwen3.5-4B-int4-ov",
                                        "OpenVINO/Qwen2.5-VL-7B-Instruct-int4-ov"]
    assert len({r[2] for r in requests}) == 3
    assert requests[-1][2] == model_root / ".runtime/models/vlm"
    for repo, revision, directory in requests:
        assert len(revision) == 40
        source = json.loads((directory / "model_source.json").read_text(encoding="utf-8"))
        assert (source["repo_id"], source["revision"]) == (repo, revision)
    with pytest.raises(ValueError, match="固定模型"):
        prepare_models.prepare(kind="asr", model_id="qwen3.8")


def test_incomplete_snapshot_never_gets_an_installation_receipt(model_root, monkeypatch):
    config = json.loads((prepare_models.ROOT / "config.json").read_text(encoding="utf-8"))
    (model_root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(prepare_models, "ROOT", model_root)

    class FakeApi:
        def model_info(self, repo, revision):
            return SimpleNamespace(sha=revision)

    def interrupted_download(repo, revision, local_dir, **kwargs):
        Path(local_dir).mkdir(parents=True)
        (Path(local_dir) / "openvino_language_model.xml").touch()

    monkeypatch.setitem(sys.modules, "huggingface_hub",
                        SimpleNamespace(HfApi=FakeApi, snapshot_download=interrupted_download))
    with pytest.raises(ValueError, match="不完整"):
        prepare_models.prepare(model_id="qwen3.8")
    assert not list(model_root.rglob("model_source.json"))
