"""Rule-based Safe AI Health Assistant for MediFind AI."""

from typing import Any, Optional

SUPPORTED_SYMPTOMS = [
    "Fever",
    "Cough",
    "Cold",
    "Sneezing",
    "Headache",
    "Sore throat",
]

EMERGENCY_WARNING_SIGNS = [
    "Difficulty breathing or shortness of breath",
    "Chest pain, pressure, or tightness",
    "Confusion, extreme drowsiness, or difficulty waking up",
    "Bluish lips, face, or fingernails",
    "Seizures / convulsions",
    "Severe stiff neck with fever or rash",
    "Coughing up blood",
    "Unable to keep fluids down / severe dehydration",
]

HEALTH_DISCLAIMER = (
    "This AI assistant provides general health information and is not a substitute for professional medical advice."
)

INDIA_EMERGENCY_NUMBERS = [
    "112 – National Emergency Response Number",
    "108 – Ambulance Service Number (where available)",
]


def get_follow_up_questions(selected_symptoms: list[str]) -> list[dict[str, Any]]:
    """Generate relevant follow-up check questions based on selected symptoms."""
    questions: list[dict[str, Any]] = []
    if "Fever" in selected_symptoms:
        questions.append({
            "key": "fever_rash_chills",
            "prompt": "With the fever, is there a new skin rash, persistent shivering, or repeated vomiting?",
            "options": ["No", "Yes — mild chills only", "Yes — skin rash or persistent vomiting"],
        })
    if "Cough" in selected_symptoms:
        questions.append({
            "key": "cough_type",
            "prompt": "How would you describe the cough?",
            "options": ["Mild dry cough", "Wet/productive cough", "Wheezing or noisy breathing"],
        })
    if "Sore throat" in selected_symptoms:
        questions.append({
            "key": "throat_swallow",
            "prompt": "Is the sore throat making it difficult to swallow liquids or open the mouth?",
            "options": ["No, mild irritation", "Painful but able to drink", "Severe difficulty swallowing or drooling"],
        })
    if "Headache" in selected_symptoms:
        questions.append({
            "key": "headache_onset",
            "prompt": "Did the headache begin suddenly like a thunderclap, or include blurred vision?",
            "options": ["Gradual / mild ache", "Throbbing with light sensitivity", "Sudden severe onset or vision changes"],
        })
    if "Cold" in selected_symptoms or "Sneezing" in selected_symptoms:
        questions.append({
            "key": "cold_sinus",
            "prompt": "Are you experiencing facial/sinus pain or earache along with nasal symptoms?",
            "options": ["No, just runny/stuffy nose", "Mild sinus heaviness", "Severe facial pain or ear pain"],
        })
    return questions


def evaluate_health_guidance(
    symptoms: list[str],
    duration: str,
    temperature_band: str,
    severity: str,
    age_group: str,
    warning_signs: list[str],
    allergies_or_meds: str = "",
    follow_up_answers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Deterministic safety-first rule engine returning one of 4 triage outcomes.

    Never diagnoses, never prescribes, never suggests antibiotics, and never gives dosages.
    """
    follow_ups = follow_up_answers or {}

    # 1. IMMEDIATE EMERGENCY SHORT-CIRCUIT (do not delay for non-urgent questions)
    emergency_triggers: list[str] = []
    if warning_signs:
        emergency_triggers.extend(warning_signs)
    if temperature_band == "Very High (>= 104°F / 40°C)":
        emergency_triggers.append("Very high temperature (>= 104°F / 40°C)")
    if follow_ups.get("throat_swallow") == "Severe difficulty swallowing or drooling":
        emergency_triggers.append("Severe swallowing difficulty / airway concern")
    if follow_ups.get("headache_onset") == "Sudden severe onset or vision changes":
        emergency_triggers.append("Sudden severe headache or vision changes")

    if emergency_triggers:
        return {
            "outcome": "Emergency Assistance",
            "urgency_level": "critical",
            "headline": "Seek Immediate Emergency Medical Care Now",
            "reasons": emergency_triggers,
            "guidance_points": [
                "Do not wait or attempt self-treatment when emergency warning signs are present.",
                "Call 112 (National Emergency Response Number) or 108 (Ambulance) immediately, or go to the nearest hospital emergency department.",
                "Have someone stay with the affected person and keep any list of allergies or regular medications ready for emergency clinicians.",
            ],
            "emergency_numbers": INDIA_EMERGENCY_NUMBERS,
            "show_contact_doctor": True,
            "disclaimer": HEALTH_DISCLAIMER,
        }

    if not symptoms:
        return {
            "outcome": "Contact a Doctor",
            "urgency_level": "info",
            "headline": "Please select at least one symptom or consult a clinician directly",
            "reasons": ["No symptoms were selected for rule-based screening."],
            "guidance_points": [
                "Select from the supported symptoms (Fever, Cough, Cold, Sneezing, Headache, Sore throat) or speak with a healthcare professional if you feel unwell."
            ],
            "emergency_numbers": INDIA_EMERGENCY_NUMBERS,
            "show_contact_doctor": True,
            "disclaimer": HEALTH_DISCLAIMER,
        }

    # 2. URGENT MEDICAL ATTENTION CHECK
    urgent_reasons: list[str] = []
    if severity == "Severe":
        urgent_reasons.append("Symptoms rated as Severe")
    if temperature_band == "High (102°F – 103.9°F)":
        urgent_reasons.append("High fever (102°F – 103.9°F)")
    if age_group == "Infant / Child (< 12 yrs)" and ("Fever" in symptoms and temperature_band != "Normal / Not Measured"):
        urgent_reasons.append("Fever reported in a child under 12 requires prompt clinical evaluation")
    if duration == "> 5 days":
        urgent_reasons.append("Symptoms lasting more than 5 days")
    if follow_ups.get("fever_rash_chills") == "Yes — skin rash or persistent vomiting":
        urgent_reasons.append("Fever accompanied by skin rash or persistent vomiting")
    if follow_ups.get("cough_type") == "Wheezing or noisy breathing":
        urgent_reasons.append("Cough with wheezing or noisy breathing")

    if urgent_reasons:
        return {
            "outcome": "Seek Urgent Medical Attention",
            "urgency_level": "high",
            "headline": "Seek Prompt In-Person Medical Evaluation Today",
            "reasons": urgent_reasons,
            "guidance_points": [
                "Visit an urgent-care clinic, primary health centre, or physician today for an in-person clinical examination.",
                "Stay hydrated with safe fluids if tolerated and rest until a qualified doctor evaluates the symptoms.",
                "If breathing difficulty, chest pain, confusion, or worsening symptoms appear at any point, call 112 or 108 immediately.",
                "Inform the doctor about any allergies or ongoing medications before taking any treatment.",
            ],
            "emergency_numbers": INDIA_EMERGENCY_NUMBERS,
            "show_contact_doctor": True,
            "disclaimer": HEALTH_DISCLAIMER,
        }

    # 3. CONTACT A DOCTOR CHECK
    doctor_reasons: list[str] = []
    if duration == "3-5 days":
        doctor_reasons.append("Symptoms persisting for 3–5 days")
    if severity == "Moderate":
        doctor_reasons.append("Moderate symptom severity")
    if age_group == "Older Adult (60+ yrs)":
        doctor_reasons.append("Older adult (60+ yrs) should verify symptoms early with a physician")
    if age_group == "Infant / Child (< 12 yrs)":
        doctor_reasons.append("Pediatric age group benefits from clinician advice")
    if temperature_band == "Moderate (100.5°F – 101.9°F)":
        doctor_reasons.append("Moderate fever (100.5°F – 101.9°F)")
    if (allergies_or_meds or "").strip():
        doctor_reasons.append("Reported allergies or concurrent medication considerations require pharmacist/doctor verification")
    if follow_ups.get("cold_sinus") == "Severe facial pain or ear pain":
        doctor_reasons.append("Severe sinus or ear pain")

    if doctor_reasons:
        return {
            "outcome": "Contact a Doctor",
            "urgency_level": "medium",
            "headline": "Schedule a Doctor Consultation or Teleconsultation",
            "reasons": doctor_reasons,
            "guidance_points": [
                "Book a clinic appointment or doctor teleconsultation to receive an individualized clinical assessment.",
                "Support recovery with adequate rest, clean drinking water, and light nutritious meals.",
                "Share your symptom timeline, temperature readings, and allergy/medication notes with the doctor.",
                "Do not self-medicate with antibiotics or leftover prescription medicines.",
            ],
            "emergency_numbers": INDIA_EMERGENCY_NUMBERS,
            "show_contact_doctor": True,
            "disclaimer": HEALTH_DISCLAIMER,
        }

    # 4. GENERAL SELF-CARE GUIDANCE (mild, short-duration, no warning signs)
    self_care_tips = [
        "Get adequate rest and sleep to support natural recovery.",
        "Drink plenty of clean fluids such as water, clear broths, or oral rehydration fluids.",
        "Monitor your temperature and symptoms every 6–8 hours; seek medical care if symptoms worsen or continue beyond 48–72 hours.",
        "Do not take antibiotics or someone else's prescription medicine without a doctor's evaluation.",
    ]
    if "Sore throat" in symptoms:
        self_care_tips.append("Warm salt-water gargles and warm soothing fluids may help ease mild throat irritation.")
    if "Cold" in symptoms or "Sneezing" in symptoms or "Cough" in symptoms:
        self_care_tips.append("Warm steam inhalation, clean humidified air, and avoiding smoke or dust triggers may improve comfort.")
    if "Headache" in symptoms:
        self_care_tips.append("Rest in a quiet, dimly lit room, stay hydrated, and reduce screen strain.")
    if (allergies_or_meds or "").strip():
        self_care_tips.append("Because you noted allergies or other medications, confirm with a doctor or pharmacist before using any store-bought relief product.")

    return {
        "outcome": "General Self-Care Guidance",
        "urgency_level": "low",
        "headline": "General Supportive Self-Care for Mild Symptoms",
        "reasons": ["Mild short-term symptoms without emergency warning signs."],
        "guidance_points": self_care_tips,
        "emergency_numbers": INDIA_EMERGENCY_NUMBERS,
        "show_contact_doctor": True,
        "disclaimer": HEALTH_DISCLAIMER,
    }
