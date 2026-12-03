"""Sample data for local development and tests. Pay bands and people are made up."""

from __future__ import annotations

from datetime import date

STORES = [
    {"id": "blr-indiranagar", "name": "Saffron Street Indiranagar", "brand": "Saffron Street", "city": "Bengaluru", "area": "Indiranagar", "lat": 12.9719, "lon": 77.6412},
    {"id": "blr-koramangala", "name": "Saffron Street Koramangala", "brand": "Saffron Street", "city": "Bengaluru", "area": "Koramangala", "lat": 12.9352, "lon": 77.6245},
    {"id": "blr-hsr", "name": "Saffron Basics HSR Layout", "brand": "Saffron Basics", "city": "Bengaluru", "area": "HSR Layout", "lat": 12.9116, "lon": 77.6474},
    {"id": "blr-jayanagar", "name": "Saffron Street Jayanagar", "brand": "Saffron Street", "city": "Bengaluru", "area": "Jayanagar", "lat": 12.9250, "lon": 77.5938},
    {"id": "blr-whitefield", "name": "Saffron Street Whitefield", "brand": "Saffron Street", "city": "Bengaluru", "area": "Whitefield", "lat": 12.9975, "lon": 77.6960},
]

AREAS = {s["area"].lower(): (s["lat"], s["lon"]) for s in STORES} | {
    "btm layout": (12.9166, 77.6101),
    "electronic city": (12.8452, 77.6602),
    "marathahalli": (12.9591, 77.6974),
}

ROLE_TEMPLATES = {
    "fashion_consultant": {
        "title": "Fashion Consultant",
        "role_family": "store",
        "summary": "Help customers find the right fit and style, keep the floor looking sharp, and hit store sales goals.",
        "responsibilities": ["Greet and assist customers on the floor", "Suggest outfits and handle trial-room requests", "Keep displays and stock tidy", "Process exchanges with the cashier"],
        "requirements": ["Comfortable speaking with customers", "Retail or hospitality experience is a plus, not required", "Able to work rotating shifts including weekends"],
        "employment_type": "full_time",
        "default_pay_band": "Sample: ₹18,000-22,000 per month",
    },
    "cashier": {
        "title": "Cashier",
        "role_family": "store",
        "summary": "Run billing, payments and returns accurately and quickly.",
        "responsibilities": ["Billing and payments", "Returns and exchanges", "Daily cash reconciliation"],
        "requirements": ["Basic computer skills", "Comfort with numbers"],
        "employment_type": "full_time",
        "default_pay_band": "Sample: ₹17,000-20,000 per month",
    },
    "visual_merchandiser": {
        "title": "Visual Merchandiser",
        "role_family": "store",
        "summary": "Set up windows and displays to brand guidelines.",
        "responsibilities": ["Window and in-store displays", "Floor plan changes for new collections"],
        "requirements": ["A portfolio of display or styling work"],
        "employment_type": "full_time",
        "default_pay_band": "Sample: ₹22,000-28,000 per month",
    },
    "picker_packer": {
        "title": "Picker / Packer",
        "role_family": "warehouse",
        "summary": "Pick, pack and dispatch online orders accurately.",
        "responsibilities": ["Pick orders using a handheld scanner", "Pack to quality standards", "Hand over to courier"],
        "requirements": ["Able to work shifts during peak season"],
        "employment_type": "full_time",
        "default_pay_band": "Sample: ₹15,000-18,000 per month",
    },
}

# Board-required fields now live with each board in app/boards/registry.py.

CANDIDATES = [
    {"id": "cand_001", "name": "Ananya R.", "email": "ananya.001@example.com", "phone": "+91 98450 00001", "area": "Koramangala", "languages": ["English", "Kannada", "Hindi"], "role_families": ["store"], "experience_years": 2.0, "experience": "fashion retail floor sales at a mall store, styling customers", "shifts": ["morning", "evening", "weekend"], "contact_consent": True, "last_active": date(2026, 11, 20), "source": "chat_assistant"},
    {"id": "cand_002", "name": "Imran K.", "email": "imran.002@example.com", "phone": "+91 98450 00002", "area": "BTM Layout", "languages": ["Hindi", "English", "Kannada"], "role_families": ["store"], "experience_years": 1.0, "experience": "cashier and billing at a supermarket", "shifts": ["evening", "weekend"], "contact_consent": True, "last_active": date(2026, 11, 2), "source": "keka_past_applicant"},
    {"id": "cand_003", "name": "Divya S.", "email": "divya.003@example.com", "phone": "+91 98450 00003", "area": "HSR Layout", "languages": ["Kannada", "English"], "role_families": ["store"], "experience_years": 3.5, "experience": "visual merchandising and window displays for an apparel brand", "shifts": ["morning"], "contact_consent": True, "last_active": date(2026, 10, 15), "source": "keka_past_applicant"},
    {"id": "cand_004", "name": "Rahul M.", "email": "rahul.004@example.com", "phone": "+91 98450 00004", "area": "Indiranagar", "languages": ["English", "Hindi"], "role_families": ["store"], "experience_years": 0.5, "experience": "cafe service and customer handling", "shifts": ["evening", "weekend"], "contact_consent": False, "last_active": date(2026, 11, 25), "source": "chat_assistant"},
    {"id": "cand_005", "name": "Lakshmi P.", "email": "lakshmi.005@example.com", "phone": "+91 98450 00005", "area": "Electronic City", "languages": ["Kannada", "Tamil", "English"], "role_families": ["warehouse"], "experience_years": 2.0, "experience": "picking and packing at an e-commerce warehouse", "shifts": ["morning", "night"], "contact_consent": True, "last_active": date(2026, 11, 10), "source": "keka_past_applicant"},
    {"id": "cand_006", "name": "Karthik N.", "email": "karthik.006@example.com", "phone": "+91 98450 00006", "area": "Jayanagar", "languages": ["Kannada", "English"], "role_families": ["store"], "experience_years": 4.0, "experience": "apparel retail sales, team lead for floor staff", "shifts": ["evening", "weekend"], "contact_consent": True, "last_active": date(2026, 11, 28), "source": "chat_assistant"},
]
