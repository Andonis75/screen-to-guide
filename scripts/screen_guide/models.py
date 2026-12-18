"""Resolve the same pinned model for setup, diagnostics and offline analysis."""
from __future__ import annotations

import json
from pathlib import Path


def pinned_model(config: dict, kind: str, model_id: str | None = None) -> dict:
    if kind == "asr":
        if model_id is None or model_id == config["asr_model_id"]:
            return {key: config["asr_" + key] for key in ("model_id", "model_revision", "model_dir")}
    elif kind == "vlm":
        default = config.get("model_alias", config["model_id"])
        presets = {default: config, **config.get("vlm_alternatives", {})}
        for alias, spec in presets.items():
            if model_id is None or model_id in (alias, spec["model_id"]):
                return {"alias": alias, "model_id": spec["model_id"], "model_revision": spec["model_revision"],
                        "model_dir": spec["model_dir"], "model_type": spec.get("model_type")}
    raise ValueError("请选择 config.json 中的固定模型。其他本地视觉模型请用 --model-dir 指定独立目录。")


def model_state(directory: Path, kind: str = "vlm", spec: dict | None = None) -> dict:
    directory = Path(directory).expanduser().resolve()
    required = []
    problems = []
    state = {"path": str(directory)}
    if kind == "asr":
        stems = ["openvino_encoder_model", "openvino_decoder_model"]
    else:
        stems = ["openvino_language_model", "openvino_vision_embeddings_model",
                 "openvino_text_embeddings_model", "openvino_tokenizer", "openvino_detokenizer"]
        model_type = None
        config_path = directory / "config.json"
        if config_path.is_file():
            try:
                model_type = json.loads(config_path.read_text(encoding="utf-8")).get("model_type")
            except (OSError, ValueError, AttributeError):
                problems.append("config.json 格式无效")
        if spec:
            state.update(alias=spec["alias"], model_id=spec["model_id"], revision=spec["model_revision"])
            required.extend(["config.json", "preprocessor_config.json", "model_source.json"])
            source_path = directory / "model_source.json"
            if source_path.is_file():
                try:
                    source = json.loads(source_path.read_text(encoding="utf-8"))
                    if source.get("repo_id") != spec["model_id"] or source.get("revision") != spec["model_revision"]:
                        problems.append("模型来源或版本与预置配置不符")
                except (OSError, ValueError, AttributeError):
                    problems.append("model_source.json 格式无效")
            if spec["model_type"] and config_path.is_file() and model_type != spec["model_type"]:
                problems.append("模型架构与预置配置不符")
            model_type = spec["model_type"] or model_type
        if model_type in ("qwen2_5_vl", "qwen3_5") or (directory / "openvino_vision_embeddings_merger_model.xml").exists():
            stems.append("openvino_vision_embeddings_merger_model")
        if model_type == "qwen3_5" or (directory / "openvino_vision_embeddings_pos_model.xml").exists():
            stems.append("openvino_vision_embeddings_pos_model")
        if model_type == "qwen3_5":
            required.append("chat_template.jinja")
    required.extend(stem + suffix for stem in stems for suffix in (".xml", ".bin"))
    missing = [name for name in required if not (directory / name).is_file() or not (directory / name).stat().st_size]
    return {**state, "assets_present": not missing and not problems, "missing": missing, "problems": problems}
