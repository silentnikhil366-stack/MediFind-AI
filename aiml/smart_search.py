"""Smart Medicine Search with RapidFuzz spelling correction and English/Kannada support."""

from pathlib import Path
import re
from typing import Any, Optional

from rapidfuzz import fuzz

from database.db import execute_query, fetch_all
from utils.maps import DEFAULT_LOCATION, compute_distance_km

KANNADA_CHAR_PATTERN = re.compile(r"[\u0C80-\u0CFF]")

# Common Kannada / romanized Kannada health & medicine search phrases mapped to canonical terms
KANNADA_SYNONYM_MAP = {
    "ಜ್ವರ": "Paracetamol",
    "jwara": "Paracetamol",
    "ತಲೆನೋವು": "Paracetamol",
    "tala novu": "Paracetamol",
    "ತಲೆ ನೋವು": "Paracetamol",
    "ಕೆಮ್ಮು": "Dextromethorphan",
    "kemmu": "Dextromethorphan",
    "ನೆಗಡಿ": "Cetirizine",
    "negadi": "Cetirizine",
    "ಅಲರ್ಜಿ": "Cetirizine",
    "ಗ್ಯಾಸ್ಟ್ರಿಕ್": "Pantoprazole",
    "ಹೊಟ್ಟೆ ಉರಿ": "Pantoprazole",
    "ನಿರ್ಜಲೀಕರಣ": "ORS",
    "ಮಧುಮೇಹ": "Metformin",
    "ಸಕ್ಕರೆ ಕಾಯಿಲೆ": "Metformin",
    "ಉಸಿರಾಟ": "Salbutamol",
    "ನೋವು": "Ibuprofen",
}


def detect_query_language(query: str) -> str:
    """Detect whether the query uses Kannada script or English/Latin."""
    if KANNADA_CHAR_PATTERN.search(query or ""):
        return "kn"
    cleaned = (query or "").strip().lower()
    if cleaned in KANNADA_SYNONYM_MAP:
        return "kn"
    return "en"


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _extract_strength_hint(query: str) -> Optional[str]:
    match = re.search(r"(\d+(?:\.\d+)?)\s*(mg|mcg|g|ml|iu)?", (query or "").lower())
    if not match:
        return None
    num = match.group(1)
    unit = match.group(2) or ""
    return f"{num}{unit}".strip()


def suggest_medicine_spelling(
    query: str,
    medicines: Optional[list[dict[str, Any]]] = None,
    db_path: Optional[str | Path] = None,
) -> tuple[Optional[str], float]:
    """Return the best spelling correction suggestion for a user medicine query."""
    clean_q = _normalize_text(query)
    if not clean_q:
        return None, 0.0

    for kn_term, mapped_name in KANNADA_SYNONYM_MAP.items():
        if kn_term.lower() in clean_q:
            return mapped_name, 95.0

    catalog = medicines if medicines is not None else fetch_all("SELECT * FROM Medicines", db_path=db_path)
    if not catalog:
        return None, 0.0

    best_name: Optional[str] = None
    best_score = 0.0
    for med in catalog:
        candidates = [med["name"]]
        if med.get("kannada_name"):
            candidates.append(med["kannada_name"])
        if med.get("aliases"):
            candidates.extend([a.strip() for a in med["aliases"].split(",") if a.strip()])
        for cand in candidates:
            score = float(fuzz.WRatio(clean_q, cand.lower()))
            if score > best_score:
                best_score = score
                best_name = med["name"]

    if best_score >= 60.0 and best_name and best_name.lower() != clean_q:
        return best_name, round(best_score, 1)
    return best_name if best_score >= 60.0 else None, round(best_score, 1)


def get_autocomplete_suggestions(
    query: str,
    limit: int = 8,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """Return distinct medicine + strength + dosage form suggestions without merging strengths."""
    catalog = fetch_all(
        "SELECT medicine_id, name, kannada_name, aliases, strength, dosage_form, category FROM Medicines ORDER BY name, strength",
        db_path=db_path,
    )
    clean_q = _normalize_text(query)
    if not clean_q:
        return catalog[:limit]

    mapped_hint = KANNADA_SYNONYM_MAP.get(clean_q, "")
    scored: list[tuple[float, dict[str, Any]]] = []
    for med in catalog:
        fields = [
            med["name"],
            f"{med['name']} {med['strength']} {med['dosage_form']}",
            med.get("kannada_name", ""),
            med.get("aliases", ""),
        ]
        max_score = max(float(fuzz.WRatio(clean_q, f.lower())) for f in fields if f)
        if mapped_hint:
            max_score = max(max_score, float(fuzz.WRatio(mapped_hint.lower(), med["name"].lower())))
        if max_score >= 52.0:
            item = dict(med)
            item["match_score"] = round(max_score, 1)
            scored.append((max_score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"], pair[1]["strength"]))
    return [pair[1] for pair in scored[:limit]]


def search_medicines(
    query: str,
    user_lat: float = DEFAULT_LOCATION[0],
    user_lon: float = DEFAULT_LOCATION[1],
    strength_filter: str = "All",
    dosage_form_filter: str = "All",
    user_id: Optional[int] = None,
    log_search: bool = True,
    db_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Search approved active pharmacies for matching medicines while keeping strengths/forms distinct."""
    raw_query = (query or "").strip()
    clean_q = _normalize_text(raw_query)
    lang = detect_query_language(raw_query)

    rows = fetch_all(
        """
        SELECT
            i.inventory_id,
            i.pharmacy_id,
            i.medicine_id,
            i.batch_number,
            i.expiry_date,
            i.quantity,
            i.price,
            i.min_stock_level,
            i.updated_at AS last_inventory_update,
            i.is_demo_data AS inventory_is_demo,
            m.name AS medicine_name,
            m.kannada_name,
            m.aliases,
            m.strength,
            m.dosage_form,
            m.manufacturer,
            m.category,
            m.requires_prescription,
            p.name AS pharmacy_name,
            p.address AS pharmacy_address,
            p.contact_number,
            p.latitude,
            p.longitude,
            p.status AS pharmacy_status,
            p.is_demo_data AS pharmacy_is_demo
        FROM Inventory i
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Users u ON u.user_id = p.owner_id
        WHERE p.status = 'Approved'
          AND u.is_active = 1
          AND i.quantity > 0
        ORDER BY m.name ASC, m.strength ASC, i.price ASC
        """,
        db_path=db_path,
    )

    if not clean_q:
        results = []
        for row in rows:
            if strength_filter != "All" and row["strength"] != strength_filter:
                continue
            if dosage_form_filter != "All" and row["dosage_form"] != dosage_form_filter:
                continue
            enriched = dict(row)
            enriched["distance_km"] = compute_distance_km(user_lat, user_lon, row["latitude"], row["longitude"])
            enriched["match_score"] = 100.0
            results.append(enriched)
        results.sort(key=lambda r: (r["distance_km"], r["price"]))
        return {
            "query": raw_query,
            "suggested_correction": None,
            "suggestion_score": 0.0,
            "language": lang,
            "results": results,
        }

    # Check Kannada/romanized synonym hint
    effective_queries = [clean_q]
    for kn_term, en_term in KANNADA_SYNONYM_MAP.items():
        if kn_term.lower() in clean_q:
            effective_queries.append(en_term.lower())

    strength_hint = _extract_strength_hint(clean_q)
    catalog = fetch_all("SELECT * FROM Medicines", db_path=db_path)
    suggested_name, suggestion_score = suggest_medicine_spelling(raw_query, catalog, db_path=db_path)
    if suggested_name and suggested_name.lower() not in effective_queries:
        effective_queries.append(suggested_name.lower())

    matched_results: list[dict[str, Any]] = []
    top_matched_medicine_id: Optional[int] = None
    top_med_score = 0.0

    for row in rows:
        if strength_filter != "All" and row["strength"] != strength_filter:
            continue
        if dosage_form_filter != "All" and row["dosage_form"] != dosage_form_filter:
            continue

        med_name_l = row["medicine_name"].lower()
        strength_l = row["strength"].lower()
        form_l = row["dosage_form"].lower()
        kn_l = (row.get("kannada_name") or "").lower()
        aliases_list = [a.strip().lower() for a in (row.get("aliases") or "").split(",") if a.strip()]

        search_targets = [
            med_name_l,
            f"{med_name_l} {strength_l}",
            f"{med_name_l} {strength_l} {form_l}",
            kn_l,
            *aliases_list,
        ]

        best_score = 0.0
        for eq in effective_queries:
            for target in search_targets:
                if not target:
                    continue
                if eq == target or eq in target:
                    s = max(float(fuzz.WRatio(eq, target)), 92.0 if eq in target else 100.0)
                else:
                    s = float(fuzz.WRatio(eq, target))
                if s > best_score:
                    best_score = s

        # Boost exact strength match when user typed a numeric strength (e.g. "paracetamol 650")
        if strength_hint:
            normalized_strength = re.sub(r"\s+", "", strength_l)
            if strength_hint in normalized_strength:
                best_score = min(100.0, best_score + 6.0)
            else:
                best_score = max(0.0, best_score - 12.0)

        if best_score >= 62.0:
            enriched = dict(row)
            enriched["match_score"] = round(best_score, 1)
            enriched["distance_km"] = compute_distance_km(user_lat, user_lon, row["latitude"], row["longitude"])
            matched_results.append(enriched)
            if best_score > top_med_score:
                top_med_score = best_score
                top_matched_medicine_id = row["medicine_id"]

    # Sort primarily by match relevance bucket, then distance, then price
    matched_results.sort(key=lambda r: (-round(r["match_score"] / 5.0), r["distance_km"], r["price"]))

    normalized_q = suggested_name or raw_query
    if log_search and raw_query:
        execute_query(
            """
            INSERT INTO Medicine_Search_Logs (user_id, query_text, normalized_query, matched_medicine_id, search_language, result_count, is_demo_data)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (user_id, raw_query, normalized_q, top_matched_medicine_id, lang, len(matched_results)),
            db_path=db_path,
        )

    show_correction = (
        suggested_name is not None
        and suggested_name.lower() != clean_q
        and suggestion_score >= 65.0
    )

    return {
        "query": raw_query,
        "suggested_correction": suggested_name if show_correction else None,
        "suggestion_score": suggestion_score,
        "language": lang,
        "results": matched_results,
    }
