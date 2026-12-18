"""Validate reviewed copyable text and its local evidence, without executing it.

Hashes bind a review to the exact text and image bytes. They do not establish
semantic correctness, prove a reviewer actually read a frame, or test a command.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
from pathlib import Path
import re
import stat
import unicodedata
from urllib.parse import quote


def command_review_sha256(command):
    """Fingerprint the entire copy instruction and evidence for an independent review.

    Call only after checking the source. Computing a digest is not itself a
    review. Exclude verification to avoid circular hashing and unknown metadata.
    """
    payload = {key: command.get(key) for key in ("id", "title", "language", "code", "step_number",
                                                "execution_context", "expected_result")}
    payload["replacements"] = [{key: item.get(key) for key in ("placeholder", "description")}
                               for item in command.get("replacements", [])]
    payload["evidence"] = [{"image": item.get("image"), "timestamp_seconds": item.get("timestamp_seconds"),
                            "sha256": str(item.get("sha256", "")).lower(),
                            "source_sha256": str(item.get("source_sha256", "")).lower()}
                           for item in command.get("evidence", [])]
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _text(value, name, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{name} must be nonempty text of at most {limit} characters")
    return value


def _hash(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
        raise ValueError(f"{name} must be a SHA256 hexadecimal digest")
    return value.lower()


def _seconds(value, name):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or value < 0 or value > 2**40 or not math.isfinite(value)):
        raise ValueError(f"{name} must be finite nonnegative seconds")
    return value


def _image(value, root, hashes):
    value = _text(value, "command evidence image", 1000)
    parts = value.split("/")
    if (any(part in {"", ".", ".."} or part.endswith((" ", ".")) for part in parts)
            or re.search(r'[\\:%?#<>"|*\x00-\x1f\x7f]', value)
            or any(re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", p, re.I)
                   for p in parts)
            or Path(value).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}):
        raise ValueError("Command evidence must use a safe relative image path")
    path = root
    for part in parts:
        path = path / part
        try:
            attributes = getattr(path.lstat(), "st_file_attributes", 0)
        except OSError as exc:
            raise ValueError(f"Command evidence image is missing: {value}") from exc
        if path.is_symlink() or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise ValueError("Command evidence must not use symlinks or reparse points")
    if not path.resolve().is_relative_to(root) or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Command evidence image must be a local file of at most 32 MiB")
    if value not in hashes:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        hashes[value] = digest.hexdigest()
    return value, hashes[value]


def validate_commands(commands, root, source, *, step_count, start_seconds=0, end_seconds=None):
    """Normalize a bounded command list, validating evidence and review identity."""
    if not isinstance(commands, list) or len(commands) > 200:
        raise ValueError("commands must be an array of at most 200 items")
    if not commands:
        return []
    if type(step_count) is not int or step_count < 1:
        raise ValueError("Copyable commands must be attached to an existing operation step")
    if not isinstance(source, dict):
        raise ValueError("Command source must be an object")
    source_hash = _hash(source.get("sha256"), "source.sha256")
    duration = _seconds(source.get("duration_seconds"), "source.duration_seconds")
    start = _seconds(start_seconds, "command interval start")
    end = duration if end_seconds is None else _seconds(end_seconds, "command interval end")
    if not start <= end <= duration:
        raise ValueError("Command evidence interval must be inside the source video")
    root, ids, hashes, result = Path(root).resolve(), set(), {}, []
    previous_step = 0
    for original in commands:
        if not isinstance(original, dict):
            raise ValueError("Each command must be an object")
        item = {key: _text(original.get(key), f"command.{key}", 65536 if key == "code" else 4000)
                for key in ("id", "title", "language", "code", "execution_context", "expected_result")}
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", item["id"]) or len(item["id"]) > 80 or item["id"] in ids:
            raise ValueError("Command ids must be unique lowercase words separated by hyphens")
        ids.add(item["id"])
        if not re.fullmatch(r"[a-zA-Z0-9_+#.\-]{1,40}", item["language"]):
            raise ValueError("Command language must be a safe language token")
        # Preserve every copyable character; reject invisible controls instead of
        # silently cleaning the review-bound text into a different command.
        for char in item["code"]:
            if char in "\t\n\r":
                continue
            if (unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                    or char in "\u034f\u115f\u1160\u17b4\u17b5\u2800\u3164\uffa0"
                    or '\ufe00' <= char <= '\ufe0f' or '\U000e0100' <= char <= '\U000e01ef'
                    or (char.isspace() and char != " ")):
                raise ValueError("Command text contains invisible/control characters; review the source text")
        if "\r" in item["code"].replace("\r\n", ""):
            raise ValueError("Command text contains a lone carriage return")
        if item["language"].lower() == "json":
            try:
                def invalid_constant(value):
                    raise ValueError(f"Non-JSON numeric constant: {value}")
                def finite_float(value):
                    number = float(value)
                    if not math.isfinite(number):
                        raise ValueError("JSON number exceeds finite range")
                    return number
                def unique_object(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError("JSON object contains a duplicate key")
                        result[key] = value
                    return result
                json.loads(item["code"], parse_constant=invalid_constant, parse_float=finite_float,
                           object_pairs_hook=unique_object)
            except (ValueError, RecursionError) as exc:
                raise ValueError("Copyable JSON must be complete valid JSON; recheck quotes, commas and brackets") from exc
        step = original.get("step_number")
        if type(step) is not int or not 1 <= step <= step_count:
            raise ValueError("Command step_number must refer to an existing operation step")
        if step < previous_step:
            raise ValueError("Commands must follow operation step order; step_number must not decrease")
        previous_step = step
        item["step_number"] = step
        review = original.get("verification")
        if not isinstance(review, dict) or review.get("status") != "reviewed":
            raise ValueError("Command text requires a completed source-frame review")
        text_hash = hashlib.sha256(item["code"].encode("utf-8")).hexdigest()
        if _hash(review.get("code_sha256"), "verification.code_sha256") != text_hash:
            raise ValueError("Command text changed after review; recheck it against the source frames")
        item["verification"] = {"status": "reviewed", "code_sha256": text_hash,
                                "reviewer": _text(review.get("reviewer"), "verification.reviewer", 200),
                                "notes": _text(review.get("notes"), "verification.notes")}
        replacements = original.get("replacements", [])
        if not isinstance(replacements, list) or len(replacements) > 100:
            raise ValueError("Command replacements must be a bounded array")
        item["replacements"], seen_placeholders = [], set()
        for replacement in replacements:
            if not isinstance(replacement, dict):
                raise ValueError("Command replacement must be an object")
            placeholder = _text(replacement.get("placeholder"), "replacement.placeholder", 200)
            if placeholder not in item["code"] or placeholder in seen_placeholders:
                raise ValueError("Each replacement placeholder must occur in the code and be unique")
            seen_placeholders.add(placeholder)
            item["replacements"].append({"placeholder": placeholder,
                                         "description": _text(replacement.get("description"), "replacement.description")})
        evidence = original.get("evidence")
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 32:
            raise ValueError("Command requires 1–32 local source-frame evidence images")
        item["evidence"] = []
        for entry in evidence:
            if not isinstance(entry, dict):
                raise ValueError("Command evidence must be an object")
            if _hash(entry.get("source_sha256"), "evidence.source_sha256") != source_hash:
                raise ValueError("Command evidence belongs to a different source video")
            seconds = _seconds(entry.get("timestamp_seconds"), "evidence.timestamp_seconds")
            if not start <= seconds < end:
                raise ValueError("Command evidence time is outside the relevant chapter/step")
            image, image_hash = _image(entry.get("image"), root, hashes)
            if _hash(entry.get("sha256"), "evidence.sha256") != image_hash:
                raise ValueError("Command evidence image changed; repeat its source-frame review")
            item["evidence"].append({"image": image, "timestamp_seconds": seconds,
                                     "sha256": image_hash, "source_sha256": source_hash})
        content_hash = command_review_sha256(item)
        if _hash(review.get("content_sha256"), "verification.content_sha256") != content_hash:
            raise ValueError("Command context, step, replacements or evidence changed after review; repeat the review")
        item["verification"]["content_sha256"] = content_hash
        result.append(item)
    return result


def _md(value):
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~\-])", r"\\\1", html.escape(value, quote=False))


def command_markdown(command):
    """Reading-facing command text; keep audit details in source JSON only."""
    runs = re.findall(r"`+", command["code"])
    fence = "`" * max(3, max(map(len, runs), default=0) + 1)
    lines = [f"#### 步骤 {command['step_number']} · {_md(command['title'])}", "",
             "使用位置：" + _md(command["execution_context"]), ""]
    if command["replacements"]:
        lines += ["这是命令模板，请按下方说明替换参数再使用。", ""]
    lines += [fence + command["language"], command["code"], fence, ""]
    for replacement in command["replacements"]:
        lines += ["- 替换 " + _md(replacement["placeholder"]) + "：" + _md(replacement["description"])]
    if command["replacements"]:
        lines.append("")
    lines += ["完成后：" + _md(command["expected_result"]), ""]
    for entry in command["evidence"]:
        ticks = int(entry["timestamp_seconds"])
        timestamp = f"{ticks // 3600:02d}:{ticks // 60 % 60:02d}:{ticks % 60:02d}"
        lines += [f"[查看 {timestamp} 原画面](<{quote(entry['image'], safe='/')}>)", ""]
    return lines
