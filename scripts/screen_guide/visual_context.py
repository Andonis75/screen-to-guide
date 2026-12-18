"""Isolate a prominent light dialog on a dimmed screen without changing the saved image."""
from __future__ import annotations

from statistics import median


def foreground_box(image) -> tuple[int, int, int, int] | None:
    """Find a stable inset rectangle with an intensity drop on all four sides."""
    if min(image.size) < 180:
        return None
    import cv2
    import numpy as np
    from PIL import Image

    gray = image.convert("L")
    gray.thumbnail((640, 640), Image.Resampling.BOX)
    pixels = np.asarray(gray)
    h, w = pixels.shape
    if min(w, h) < 140:
        return None
    candidates = []
    for level in range(70, 251, 5):
        _, mask = cv2.threshold(pixels, level, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            right, bottom = x + width, y + height
            # Ignore page edges, small controls, sidebars and irregular illustrations.
            if (min(x, y, w-right, h-bottom) < 8 or min(width, height) < 40
                    or not .11 <= width * height / (w * h) <= .81
                    or not (x < w / 2 < right and y < h / 2 < bottom)
                    or cv2.contourArea(contour) < .88 * width * height):
                continue
            horizontal, vertical = slice(x+9, right-9), slice(y+9, bottom-9)
            edges = (
                (pixels[y+4:y+10, horizontal], pixels[y-7:y-1, horizontal]),
                (pixels[bottom-10:bottom-4, horizontal], pixels[bottom+1:bottom+7, horizontal]),
                (pixels[vertical, x+4:x+10], pixels[vertical, x-7:x-1]),
                (pixels[vertical, right-10:right-4], pixels[vertical, right+1:right+7]),
            )
            if all(float(np.median(inside)) - float(np.median(outside)) >= 20 for inside, outside in edges):
                candidates.append((x, y, right, bottom))
    # One threshold can isolate an arbitrary piece of the page. Require agreement.
    if len(candidates) < 2:
        return None
    box = tuple(median(axis) for axis in zip(*candidates))
    stable = [c for c in candidates if max(abs(a - b) for a, b in zip(c, box)) <= 5]
    if len(stable) < max(2, len(candidates) * .7):
        return None
    return tuple(round(v * scale) for v, scale in zip(box, (image.width/w, image.height/h) * 2))


def visual_input(image, frame):
    """Keep original-pixel coordinates and raw OCR as evidence, even for a focused observation."""
    rows = [r for r in frame.get("ocr", []) if r.get("confidence", 0) >= .65]
    box = foreground_box(image)
    if not box:
        return image, rows
    x0, y0, x1, y1 = box
    inside = []
    for row in rows:
        points = row.get("box", [])
        if not points:
            continue
        x, y = (sum(axis) / len(points) for axis in zip(*points))
        if x0 <= x < x1 and y0 <= y < y1:
            inside.append(row)
    if rows and not inside:
        return image, rows
    frame["analysis_region"] = {"type": "foreground_candidate", "box": list(box)}
    return image.crop(box), inside
