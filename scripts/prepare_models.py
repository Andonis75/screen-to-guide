"""Download model assets only; never upload user media or execute remote code."""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from screen_guide.lesson_cache import atomic_json
from screen_guide.models import model_state, pinned_model

ROOT = Path(__file__).resolve().parents[1]


def prepare(kind="vlm", model_id=None):
    cache = ROOT / ".runtime" / "cache"
    locations = {"HF_HOME": cache / "huggingface", "HF_HUB_CACHE": cache / "huggingface" / "hub",
                 "HF_XET_CACHE": cache / "huggingface" / "xet", "TMP": cache / "tmp", "TEMP": cache / "tmp"}
    for name, path in locations.items():
        path.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(path)
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "90")
    from huggingface_hub import HfApi, snapshot_download
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    spec = pinned_model(config, kind, model_id)
    repo, revision = spec["model_id"], spec["model_revision"]
    destination = ROOT / spec["model_dir"]
    provenance = destination / "model_source.json"
    if provenance.exists():
        previous = json.loads(provenance.read_text(encoding="utf-8"))
        if not isinstance(previous, dict) or previous.get("repo_id") != repo or previous.get("revision") != revision:
            raise ValueError("模型目录已记录其他版本，请使用独立目录，保留原权重。")
    info = HfApi().model_info(repo, revision=revision)
    if info.sha != revision:
        raise ValueError("模型仓库返回的快照不是指定版本，已停止下载。")
    print(f"Downloading {repo}@{info.sha} to {destination}", flush=True)
    snapshot_download(repo, revision=info.sha, local_dir=str(destination),
                      allow_patterns=["*.json", "*.xml", "*.bin", "*.txt", "*.jinja", "README.md"], max_workers=4)
    state = model_state(destination, kind, spec)
    missing = [name for name in state["missing"] if name != "model_source.json"]
    if missing or state["problems"]:
        details = "、".join(state["problems"] + missing[:3])
        raise ValueError(f"下载的模型不完整（{details}），请重新运行准备命令。")
    source = {"repo_id": repo, "revision": info.sha, "url": "https://huggingface.co/" + repo,
              "downloaded_at": datetime.now(timezone.utc).isoformat(), "kind": kind,
              "remote_code_executed": False}
    atomic_json(provenance, source)
    print(json.dumps({"ok": True, "kind": kind, "model_dir": str(destination), "source": source}, ensure_ascii=False), flush=True)
    return source


if __name__ == "__main__":
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", choices=["vlm", "asr"], default="vlm")
    parser.add_argument("--model-id")
    options = parser.parse_args()
    prepare(options.kind, options.model_id)
