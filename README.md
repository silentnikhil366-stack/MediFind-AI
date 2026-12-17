# MediFind AI — Find • Check • Care
### Intelligent Medicine Availability & Pharmacy Inventory Prediction System

MediFind AI is a three-sided healthcare marketplace built with **Streamlit**, **SQLite**, **Scikit-learn**, **RapidFuzz**, **EasyOCR**, **OpenStreetMap/Geopy**, and **Plotly**.

## Dedicated Portals & Routes
- **Main Landing Page:** `http://localhost:8501/`
- **Customer Portal:** `http://localhost:8501/customer`
- **Pharmacy Owner Portal:** `http://localhost:8501/pharmacy`
- **Admin Portal:** `http://localhost:8501/admin`

Each portal enforces strict role-based access control: customers cannot access pharmacy owner or admin pages, and pharmacy owners cannot access admin pages.

## Setup & Run (Windows PowerShell)

```powershell
# Install dependencies into .venv (if setting up fresh)
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 1. Copy .env.example to .env and configure SMTP + SMS (Twilio / Fast2SMS / MSG91) & JWT secrets
Copy-Item .env.example .env

# 2. Start Admin Auth REST Backend (port 8000)
.\.venv\Scripts\python.exe -m uvicorn backend.admin_api:app --host 127.0.0.1 --port 8000

# 3. Start MediFind AI Frontend (port 8501, in a second terminal)
.\.venv\Scripts\python.exe -m streamlit run app.py
```

## Credentials (`DEMO DATA` / Authorized Seed)
- **Customer (`/customer`):** Mobile `9876543210` | Password `Customer@123`
- **Pharmacy Owner (`/pharmacy`):** Mobile `9123456780` | Password `Owner@123`
- **Admin (`/admin`):** Phone `+91 9000000001` | Email `admin@medifind.ai` | Password `Admin@123` (requires real Email & SMS OTP verification via `.env` credentials)

## Automated Verification
```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```
