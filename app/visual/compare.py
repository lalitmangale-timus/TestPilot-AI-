"""Deterministic image analysis: visual regression diff, SSIM, heatmaps, blank regions, annotation."""
from __future__ import annotations

import io
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw


def _load(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Unreadable image")
    return img


def _encode_png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("PNG encode failed")
    return buf.tobytes()


def ssim(a_gray: np.ndarray, b_gray: np.ndarray) -> float:
    """Structural similarity (Wang et al. 2004) with an 11x11 Gaussian window."""
    a = a_gray.astype(np.float64)
    b = b_gray.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    k = (11, 11)
    mu_a = cv2.GaussianBlur(a, k, 1.5)
    mu_b = cv2.GaussianBlur(b, k, 1.5)
    s_a = cv2.GaussianBlur(a * a, k, 1.5) - mu_a ** 2
    s_b = cv2.GaussianBlur(b * b, k, 1.5) - mu_b ** 2
    s_ab = cv2.GaussianBlur(a * b, k, 1.5) - mu_a * mu_b
    m = ((2 * mu_a * mu_b + c1) * (2 * s_ab + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (s_a + s_b + c2))
    return float(m.mean())


@dataclass
class DiffResult:
    pixel_diff_ratio: float
    ssim: float
    size_changed: bool
    baseline_size: tuple[int, int]
    current_size: tuple[int, int]
    changed_regions: list[dict]
    heatmap_png: bytes

    def changed(self, threshold: float) -> bool:
        return self.size_changed or self.pixel_diff_ratio > threshold


def compare_images(baseline: bytes, current: bytes, ignore_regions: list[dict] | None = None,
                   pixel_tolerance: int = 24) -> DiffResult:
    a = _load(baseline)
    b = _load(current)
    ha, wa = a.shape[:2]
    hb, wb = b.shape[:2]
    size_changed = abs(ha - hb) > 2 or abs(wa - wb) > 2
    h, w = min(ha, hb), min(wa, wb)
    a_c, b_c = a[:h, :w].copy(), b[:h, :w].copy()
    for r in ignore_regions or []:
        x, y, rw, rh = int(r.get("x", 0)), int(r.get("y", 0)), int(r.get("w", 0)), int(r.get("h", 0))
        a_c[max(0, y):max(0, y + rh), max(0, x):max(0, x + rw)] = 0
        b_c[max(0, y):max(0, y + rh), max(0, x):max(0, x + rw)] = 0
    ga = cv2.cvtColor(a_c, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(b_c, cv2.COLOR_BGR2GRAY)
    diff = cv2.absdiff(cv2.GaussianBlur(ga, (3, 3), 0), cv2.GaussianBlur(gb, (3, 3), 0))
    mask = (diff > pixel_tolerance).astype(np.uint8) * 255
    changed_px = int(np.count_nonzero(mask))
    # pixels outside the overlapping area count as changed when sizes differ
    total = max(ha * wa, hb * wb)
    extra = total - h * w
    ratio = (changed_px + extra) / total if total else 0.0
    scale = min(1.0, 1024 / max(w, 1))
    if scale < 1.0:
        sa = cv2.resize(ga, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        sb = cv2.resize(gb, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        sa, sb = ga, gb
    s = ssim(sa, sb) if min(sa.shape) >= 11 else 1.0
    dil = cv2.dilate(mask, np.ones((9, 9), np.uint8), iterations=2)
    contours, _ = cv2.findContours(dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:20]:
        x, y, cw, ch = cv2.boundingRect(c)
        if cw * ch < 16:
            continue
        regions.append({"x": int(x), "y": int(y), "w": int(cw), "h": int(ch)})
    heat = b[:h, :w].copy()
    overlay = heat.copy()
    overlay[mask > 0] = (0, 0, 255)
    heat = cv2.addWeighted(overlay, 0.55, heat, 0.45, 0)
    for r in regions:
        cv2.rectangle(heat, (r["x"], r["y"]), (r["x"] + r["w"], r["y"] + r["h"]), (0, 0, 255), 2)
    for r in ignore_regions or []:
        cv2.rectangle(heat, (int(r.get("x", 0)), int(r.get("y", 0))),
                      (int(r.get("x", 0) + r.get("w", 0)), int(r.get("y", 0) + r.get("h", 0))), (255, 160, 0), 2)
    return DiffResult(round(ratio, 6), round(s, 4), size_changed, (wa, ha), (wb, hb), regions, _encode_png(heat))


def blank_regions(png: bytes, viewport_height: int, min_fraction: float = 1.0) -> list[dict]:
    """Find tall uniform bands *between* content in a full-page screenshot.

    Only bands at least ``min_fraction`` x viewport height with content above and
    below are reported, to avoid flagging normal whitespace or page ends.
    """
    img = _load(png)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h = gray.shape[0]
    if h < viewport_height * 1.5:
        return []
    row_std = gray.std(axis=1)
    uniform = row_std < 1.5
    bands = []
    start = None
    for y in range(h):
        if uniform[y] and start is None:
            start = y
        elif not uniform[y] and start is not None:
            bands.append((start, y))
            start = None
    out = []
    for s, e in bands:
        if s == 0:
            continue  # leading band
        if e - s >= viewport_height * min_fraction:
            out.append({"x": 0, "y": int(s), "w": int(gray.shape[1]), "h": int(e - s)})
    return out


def annotate(image: bytes, boxes: list[dict]) -> bytes:
    """Draw labelled rectangles (x, y, w, h, label) onto a screenshot."""
    im = Image.open(io.BytesIO(image)).convert("RGB")
    d = ImageDraw.Draw(im)
    for i, b in enumerate(boxes[:40]):
        x, y, w, h = int(b.get("x", 0)), int(b.get("y", 0)), int(b.get("w", 0)), int(b.get("h", 0))
        if w <= 0 or h <= 0:
            continue
        d.rectangle([x, y, x + w, y + h], outline=(220, 30, 30), width=3)
        label = f"{i + 1}. {b.get('label', '')}"[:48]
        ty = max(0, y - 16)
        tw = int(d.textlength(label)) + 8
        d.rectangle([x, ty, x + tw, ty + 15], fill=(220, 30, 30))
        d.text((x + 4, ty + 1), label, fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def thumbnail(image: bytes, max_width: int = 1024, quality: int = 70) -> bytes:
    im = Image.open(io.BytesIO(image)).convert("RGB")
    if im.width > max_width:
        im = im.resize((max_width, int(im.height * max_width / im.width)))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()
