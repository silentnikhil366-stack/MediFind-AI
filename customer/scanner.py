"""Customer Medicine Package Photo Scanner (Pillow + EasyOCR + RapidFuzz)."""

from typing import Any

import streamlit as st

from aiml.medicine_ocr import match_ocr_text_to_medicines, scan_medicine_package
from utils.ui_components import render_callout, render_section_header


def render_medicine_scanner(user: dict[str, Any]) -> None:
    """Upload a medicine package photo, extract text via OCR, and confirm medicine match."""
    render_section_header(
        "📷 Medicine Package Photo Scanner",
        "Upload a medicine strip or carton photograph to extract printed text via EasyOCR and confirm matching medicines.",
    )
    render_callout(
        "MediFind AI matches only printed package text using Pillow + EasyOCR + RapidFuzz. It NEVER identifies loose tablets by color or shape alone. "
        "Always confirm the medicine name, strength, and dosage form before searching.",
        kind="warning",
        title="Safety Rule",
    )

    uploaded = st.file_uploader(
        "Upload a clear photo of the medicine strip, box, or bottle label",
        type=["png", "jpg", "jpeg", "webp"],
    )

    if uploaded is not None:
        image_bytes = uploaded.getvalue()
        col_img1, col_img2 = st.columns(2)
        with col_img1:
            st.image(image_bytes, caption="Uploaded Package Image", width="stretch")

        if st.button("Extract Package Text & Match Medicine", type="primary", width="stretch"):
            with st.spinner("Preprocessing with Pillow & extracting printed text with EasyOCR..."):
                scan_result = scan_medicine_package(image_bytes, filename=uploaded.name)
                st.session_state["last_ocr_result"] = scan_result

        scan_result = st.session_state.get("last_ocr_result")
        if scan_result:
            with col_img2:
                st.image(scan_result["processed_image"], caption="Preprocessed Image (Contrast & Sharpened)", width="stretch")

            st.caption(f"OCR Engine: `{scan_result['ocr_engine']}`")
            if scan_result["warning"]:
                st.warning(scan_result["warning"])

            if scan_result["extracted_lines"]:
                st.markdown("**Extracted Printed Text:**")
                st.code("\n".join(scan_result["extracted_lines"]))
            else:
                st.info("No readable printed text was extracted from this image.")

            manual_override = st.text_input(
                "Edit or refine extracted medicine text (optional):",
                value=" ".join(scan_result["extracted_lines"][:3]) if scan_result["extracted_lines"] else "",
            )
            matches = (
                match_ocr_text_to_medicines([manual_override])
                if manual_override.strip()
                else scan_result["matches"]
            )

            if matches:
                st.markdown("#### Confirm Identified Medicine")
                option_map = {
                    f"{m['name']} — {m['strength']} ({m['dosage_form']}) [Match: {m['match_score']}%]": m
                    for m in matches
                }
                chosen_label = st.radio(
                    "Select the exact medicine printed on your package:",
                    options=list(option_map.keys()),
                )
                chosen_med = option_map[chosen_label]
                st.info(
                    f"Confirmed selection: **{chosen_med['name']} {chosen_med['strength']} {chosen_med['dosage_form']}** "
                    f"(Manufacturer: {chosen_med.get('manufacturer') or 'N/A'})"
                )
                if st.button("Search Nearby Medicals (Within 5 km) for Confirmed Medicine", type="primary", width="stretch"):
                    st.session_state["prefill_search_query"] = f"{chosen_med['name']} {chosen_med['strength']}"
                    st.session_state["home_selected_med_id"] = int(chosen_med["medicine_id"])
                    st.session_state["cust_nav"] = "Home"
                    st.rerun()
            else:
                st.warning(
                    "Could not confidently match extracted text to a catalog medicine. "
                    "Type the printed medicine name in the box above or search manually."
                )
    else:
        render_callout(
            "Upload a PNG, JPG, or WEBP photograph of a medicine strip or carton label to start OCR recognition.",
            kind="info",
            title="Ready to Scan",
        )
