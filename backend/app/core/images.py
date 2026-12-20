"""Shared image decoding: EXIF-aware orientation + size limit (doc §8.4)."""
from __future__ import annotations

import io

import cv2
import numpy as np
from PIL import Image, ImageOps


def decode_image_bytes(data: bytes, max_side: int | None = None) -> np.ndarray:
    """bytes -> BGR ndarray. Uses PIL first for EXIF orientation, cv2 fallback."""
    if not data:
        raise ValueError("empty upload")
    img = None
    try:
        pil = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        img = np.asarray(pil.convert("RGB"))[:, :, ::-1].copy()  # RGB -> BGR
    except Exception:
        img = None
    if img is None:
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("unsupported or corrupt image data")
    if max_side is not None and max(img.shape[:2]) > max_side:
        h, w = img.shape[:2]
        s = max_side / max(h, w)
        img = cv2.resize(img, (int(round(w * s)), int(round(h * s))), interpolation=cv2.INTER_AREA)
    return img
