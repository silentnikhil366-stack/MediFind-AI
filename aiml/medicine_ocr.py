"""Medicine Package Photo OCR using Pillow preprocessing, EasyOCR, and RapidFuzz matching."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from rapidfuzz import fuzz

from database.db import fetch_all

DOSAGE_KEYWORDS = ("500", "650", "250", "400", "10", "40", "100", "mg", "mcg", "ml", "iu", "tablet", "syrup", "capsule", "inhaler")


@lru_cache(maxsize=1)
def _get_easyocr_reader():
    """Load EasyOCR reader lazily with bounded model download timeout."""
    import zipfile
    import easyocr
    import easyocr.config as cfg
    import requests

    model_dir = Path.home() / ".EasyOCR" / "model"
    model_dir.mkdir(parents=True, exist_ok=True)
    required = [
        (cfg.detection_models["craft"]["filename"], cfg.detection_models["craft"]["url"]),
        (cfg.recognition_models["gen2"]["english_g2"]["filename"], cfg.recognition_models["gen2"]["english_g2"]["url"]),
    ]
    for fname, url in required:
        target = model_dir / fname
        if target.exists() and target.stat().st_size > 1_000_000:
            continue
        tmp_zip = model_dir / f"{fname}.tmp.zip"
        try:
            with requests.get(url, stream=True, timeout=(10, 45)) as resp:
                resp.raise_for_status()
                with open(tmp_zip, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            fh.write(chunk)
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                zf.extractall(model_dir)
        finally:
            tmp_zip.unlink(missing_ok=True)

    return easyocr.Reader(["en"], gpu=False, verbose=False, download_enabled=False)


def preprocess_medicine_image(image_bytes: bytes) -> Image.Image:
    """Preprocess uploaded medicine package photo using Pillow for clearer OCR text."""
    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    w, h = img.size
    if max(w, h) < 900:
        scale = 900.0 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    gray = ImageOps.grayscale(img)
    gray = ImageOps.autocontrast(gray)
    gray = ImageEnhance.Contrast(gray).enhance(1.6)
    gray = gray.filter(ImageFilter.SHARPEN)
    return gray


def match_ocr_text_to_medicines(
    extracted_lines: list[str],
    db_path: Optional[str | Path] = None,
    top_n: int = 5,
) -> list[dict[str, Any]]:
    """Match extracted OCR text lines against Medicines table using RapidFuzz."""
    catalog = fetch_all(
        "SELECT medicine_id, name, kannada_name, aliases, strength, dosage_form, manufacturer, category FROM Medicines",
        db_path=db_path,
    )
    if not catalog or not extracted_lines:
        return []

    full_text = " ".join(extracted_lines).lower()
    norm_full = re.sub(r"\s+", "", full_text)
    ocr_numbers = set(re.findall(r"\d+(?:\.\d+)?", full_text))
    tokens = [t.strip() for t in re.split(r"[\s,;/|()]+", full_text) if len(t.strip()) >= 3]
    candidates_pool = [line.strip().lower() for line in extracted_lines if len(line.strip()) >= 3] + tokens

    scored_matches: list[dict[str, Any]] = []
    for med in catalog:
        names_to_check = [med["name"].lower()]
        if med.get("aliases"):
            names_to_check.extend([a.strip().lower() for a in med["aliases"].split(",") if a.strip()])

        best_name_score = 0.0
        matched_fragment = ""
        for cand in candidates_pool:
            for target in names_to_check:
                score = float(fuzz.WRatio(cand, target))
                if target in full_text:
                    score = max(score, 95.0)
                if score > best_name_score:
                    best_name_score = score
                    matched_fragment = cand

        # Reserve points above 85 for exact strength and dosage-form alignment
        final_score = best_name_score * 0.85
        norm_strength = re.sub(r"\s+", "", med["strength"].lower())
        med_nums = set(re.findall(r"\d+(?:\.\d+)?", med["strength"].lower()))

        if norm_strength and norm_strength in norm_full:
            final_score += 10.0
        elif med_nums and ocr_numbers and not (med_nums & ocr_numbers):
            final_score -= 10.0

        if med["dosage_form"].lower() in full_text:
            final_score += 5.0

        final_score = max(0.0, min(100.0, final_score))
        if final_score >= 52.0:
            item = dict(med)
            item["match_score"] = round(final_score, 1)
            item["matched_text"] = matched_fragment
            scored_matches.append(item)

    scored_matches.sort(key=lambda m: (-m["match_score"], m["name"], m["strength"]))
    return scored_matches[:top_n]


def scan_medicine_package(
    image_bytes: bytes,
    filename: str = "",
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Run Pillow preprocessing + EasyOCR extraction + RapidFuzz catalog matching."""
    processed_img = preprocess_medicine_image(image_bytes)
    extracted_lines: list[str] = []
    ocr_engine = "EasyOCR (Local English)"
    warning_message = ""

    try:
        reader = _get_easyocr_reader()
        np_img = np.array(processed_img)
        raw_results = reader.readtext(np_img, detail=0)
        extracted_lines = [str(line).strip() for line in raw_results if str(line).strip()]
    except Exception as exc:
        ocr_engine = "Fallback Mode (EasyOCR unavailable)"
        warning_message = (
            f"EasyOCR engine could not run ({exc}). Please type the printed package name manually "
            "or confirm a suggested medicine below. Visual tablet appearance alone is never used."
        )
        # Sensible local fallback: extract alphanumeric text tokens from filename if helpful
        stem_tokens = [tok for tok in re.split(r"[_\-\s.]+", Path(filename).stem) if len(tok) >= 3]
        if stem_tokens:
            extracted_lines = stem_tokens

    matches = match_ocr_text_to_medicines(extracted_lines, db_path=db_path)

    return {
        "ocr_engine": ocr_engine,
        "processed_image": processed_img,
        "extracted_lines": extracted_lines,
        "matches": matches,
        "warning": warning_message,
        "safety_note": (
            "MediFind AI matches only printed package text and NEVER identifies loose tablets by shape or color. "
            "Always confirm the medicine name, strength, and dosage form before searching or reserving."
        ),
    }
