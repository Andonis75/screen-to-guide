"""Collect bounded, original-resolution frame evidence for command review.

Sharpness ranks candidates; it does not recognize, correct, or verify commands.
Times use the guide's zero-origin timeline. Raw source PTS and hashes remain
available so an author can inspect the actual frame before approving text.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from fractions import Fraction
import json
import math
from pathlib import Path
import stat
import sys
import tempfile

from sample_sequence import _source_points, _contact_sheets
from screen_guide import media

MAX_INTERVAL_SECONDS = 30
MAX_CANDIDATE_FRAMES = 64
MAX_CANDIDATE_PIXELS = 300_000_000


def _bounds(start, end, fps, crop, keep):
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
           for x in (start, end, fps)):
        raise media.MediaError("start, end and fps must be finite numbers.")
    if not 0 <= start < end or end - start > MAX_INTERVAL_SECONDS:
        raise media.MediaError("Use 0 <= start < end with an interval of at most 30 seconds.")
    if not .5 <= fps <= 8:
        raise media.MediaError("fps must be between 0.5 and 8.")
    count = math.floor((end - start) * fps + 1e-9) + 1
    if count > MAX_CANDIDATE_FRAMES:
        raise media.MediaError("At most 64 candidates are allowed; shorten the interval or lower fps.")
    if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 8:
        raise media.MediaError("select_best must be an integer between 1 and 8.")
    if crop is not None and (not isinstance(crop, (list, tuple)) or len(crop) != 4
            or any(isinstance(x, bool) or not isinstance(x, int) for x in crop)
            or crop[0] < 0 or crop[1] < 0 or crop[2] <= 0 or crop[3] <= 0):
        raise media.MediaError("crop must contain integer x,y,width,height; width and height must be positive.")
    return count


def _safe_output(value: Path) -> Path:
    output = Path(value).expanduser().absolute()
    # resolve() alone would hide Windows junctions and symlinked ancestors.
    for item in (output, *output.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0)
                                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise media.MediaError("Evidence output and its parents must not be links or junctions.")
    output = output.resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise media.MediaError("Evidence output must be new or empty; existing files are never overwritten.")
    return output


def _sharpness(picture) -> float:
    """Bound scoring memory independently of the retained original image."""
    import cv2
    import numpy as np
    sample = picture.convert("L")
    sample.thumbnail((1280, 1280))
    pixels = np.asarray(sample)
    return round(float(cv2.Laplacian(pixels, cv2.CV_32F).var()), 6)


def _review_candidates(frames, keep):
    """Keep temporal coverage instead of several adjacent high-contrast frames.

    A sharp frame can still show half a command. Select the sharpest member of
    each consecutive bucket; use the later frame for ties. This is a review
    shortlist, never a claim that a command is complete or executable.
    """
    ordered = sorted(frames, key=lambda f: f["timestamp_seconds"])
    count = min(keep, len(ordered))
    return [max(ordered[i * len(ordered) // count:(i + 1) * len(ordered) // count],
                key=lambda f: (f["sharpness_score"], f["timestamp_seconds"]))
            for i in range(count)]


def extract_evidence(source: Path, output_dir: Path, *, start: float, end: float,
                     fps: float = 1, crop: tuple[int, int, int, int] | None = None,
                     select_best: int = 3, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> dict:
    """Export real frames and optional exact pixel crops; never execute their contents."""
    from PIL import Image

    candidate_bound = _bounds(start, end, fps, crop, select_best)
    source = media._source_path(source)
    output = _safe_output(output_dir)
    metadata = media.probe_media(source, ffprobe)
    duration = media._timeline_duration(metadata)
    if end > duration + 1e-6:
        raise media.MediaError(f"end exceeds the zero-origin source duration ({duration:.6f} seconds).")
    width, height = metadata["width"], metadata["height"]
    if candidate_bound * width * height > MAX_CANDIDATE_PIXELS:
        raise media.MediaError("Candidate pixel budget exceeded; shorten the interval or lower fps.")
    if crop and (crop[0] + crop[2] > width or crop[1] + crop[3] > height):
        raise media.MediaError("crop must be inside the original encoded frame dimensions.")
    origin = Fraction(str(metadata["start_time_seconds"]))
    absolute_start, absolute_end = float(origin) + start, float(origin) + end
    source_hash = media._digest(source)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".command-frames-", dir=output) as name:
        temporary = Path(name)
        # Input seeking decodes only this neighborhood, including late chapters
        # of a long recording. copyts preserves the original stream timestamps.
        seek_start = max(0, start - 1)
        interval = max(0, 1 / fps - 1e-9)
        select = (f"select='between(t,{absolute_start:.12g},{absolute_end:.12g})*"
                  f"if(isnan(prev_selected_t),1,gte(t-prev_selected_t,{interval:.12g}))',showinfo")
        command = [str(ffmpeg), "-hide_banner", "-nostdin", "-y", "-nostats", "-copyts",
                   "-protocol_whitelist", "file,pipe", "-ss", f"{seek_start:.12g}",
                   "-t", f"{end - seek_start + .5:.12g}", "-threads", "4", "-filter_threads", "2",
                   "-noautorotate", "-i", str(source), "-map", "0:V:0", "-an", "-sn", "-dn",
                   "-vf", select, "-frames:v", str(candidate_bound), "-fps_mode", "passthrough",
                   "-c:v", "png", "-compression_level", "3", str(temporary / "command-frame-%04d.png")]
        result = media._run(command, timeout=180)
        points, time_base = _source_points(result.stderr)
        images = sorted(temporary.glob("command-frame-*.png"))
        if len(points) != len(images) or not images or len(images) > candidate_bound:
            raise media.MediaError("Source PTS and exported command frames do not match.")
        frames = []
        for ordinal, ((pts, absolute_time), path) in enumerate(zip(points, images), 1):
            timestamp = float(absolute_time - origin)
            if not start - 1e-6 <= timestamp <= end + 1e-6:
                raise media.MediaError("Exported frame lies outside the requested interval.")
            frame = {"id": f"command-frame-{ordinal:04d}", "image": path.name,
                     "sha256": media._digest(path), "timestamp_seconds": timestamp,
                     "source_pts": pts, "source_time_base": time_base, "width": width, "height": height}
            with Image.open(path) as original:
                if original.size != (width, height):
                    raise media.MediaError("Decoded frame dimensions differ from the source metadata.")
                if crop:
                    x, y, w, h = crop
                    region = original.crop((x, y, x + w, y + h))
                    cropped = temporary / f"command-frame-{ordinal:04d}-crop.png"
                    region.save(cropped, compress_level=3)
                    frame["crop"] = {"image": cropped.name, "sha256": media._digest(cropped),
                                     "x": x, "y": y, "width": w, "height": h}
                    frame["sharpness_score"] = _sharpness(region)
                else:
                    frame["sharpness_score"] = _sharpness(original)
            frames.append(frame)
        if media._digest(source) != source_hash:
            raise media.MediaError("Source changed during command evidence extraction.")
        best = _review_candidates(frames, select_best)
        sharpest = sorted(frames, key=lambda f: (-f["sharpness_score"], -f["timestamp_seconds"]))[:select_best]
        sheets = _contact_sheets(frames, temporary)
        manifest = {
            "schema_version": 1, "kind": "command_frame_evidence",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": {"name": source.name, "sha256": source_hash, "width": width, "height": height,
                       "duration_seconds": duration, "source_start_time_seconds": float(origin)},
            "sampling": {"requested_start_seconds": start, "requested_end_seconds": end,
                         "requested_fps": fps, "frame_count": len(frames),
                         "timestamp_origin": "source start_time shifted to zero",
                         "method": "seek bounded interval; select source frames; PNG without resize or autorotation",
                         "sharpness_method": "Laplacian variance on grayscale preview, maximum 1280 pixels per edge",
                         "selection_method": "chronological buckets; sharpest per bucket; later frame wins ties",
                         "score_region": "crop" if crop else "full_frame"},
            "frames": frames, "selected_frame_ids": [frame["id"] for frame in best],
            "sharpest_frame_ids": [frame["id"] for frame in sharpest],
            "contact_sheets": sheets,
            "review": {"status": "pending", "note": "Candidates cover earlier and later frames but do not prove input completion. Inspect the last token, submission and result. If a command changes between sparse frames, resample that 1-4 second interval at 4-8 fps before publishing copyable text."},
        }
        (temporary / "extraction.log").write_bytes(result.stderr)
        (temporary / "command-evidence.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if any((output / item.name).exists() or (output / item.name).is_symlink() for item in temporary.iterdir()):
            raise media.MediaError("Evidence output changed during extraction; refusing overwrite.")
        for item in temporary.iterdir():
            item.replace(output / item.name)
    return manifest


def _parse_crop(value: str):
    try:
        values = tuple(int(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use x,y,width,height as four integer pixels.") from exc
    if len(values) != 4:
        raise argparse.ArgumentTypeError("Use x,y,width,height as four integer pixels.")
    return values


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--start", type=float, required=True)
    parser.add_argument("--end", type=float, required=True)
    parser.add_argument("--fps", type=float, default=1)
    parser.add_argument("--crop", type=_parse_crop, help="Original encoded pixels: x,y,width,height")
    parser.add_argument("--select-best", type=int, default=3)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--ffmpeg", default=media.find_tool("ffmpeg") or "ffmpeg")
    parser.add_argument("--ffprobe", default=media.find_tool("ffprobe") or "ffprobe")
    args = parser.parse_args(argv)
    try:
        result = extract_evidence(args.video, args.output_dir, start=args.start, end=args.end,
                                  fps=args.fps, crop=args.crop, select_best=args.select_best,
                                  ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    except (media.MediaError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "manifest": str(args.output_dir.resolve() / "command-evidence.json"),
                      "frame_count": len(result["frames"]), "selected_frame_ids": result["selected_frame_ids"],
                      "review_status": result["review"]["status"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
