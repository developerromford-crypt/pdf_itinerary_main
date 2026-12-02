"""Destination -> region and PDF template mapping, plus safe PDF filenames."""
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models import DestinationMapping

DEFAULT_DESTINATION_MAPPINGS: List[Tuple[str, str, str]] = [
    # (country_or_keyword, region_name, pdf_template)
    ("austria", "EUROPE", "europe"),
    ("switzerland", "EUROPE", "europe"),
    ("germany", "EUROPE", "europe"),
    ("italy", "EUROPE", "europe"),
    ("croatia", "EUROPE", "europe"),
    ("bosnia", "EUROPE", "europe"),
    ("bosnia and herzegovina", "EUROPE", "europe"),
    ("france", "EUROPE", "europe"),
    ("spain", "EUROPE", "europe"),
    ("portugal", "EUROPE", "europe"),
    ("greece", "EUROPE", "europe"),
    ("norway", "EUROPE", "europe"),
    ("hungary", "EUROPE", "europe"),
    ("romania", "EUROPE", "europe"),
    ("slovakia", "EUROPE", "europe"),
    ("czechia", "EUROPE", "europe"),
    ("czech republic", "EUROPE", "europe"),
    ("bulgaria", "EUROPE", "europe"),
    ("montenegro", "EUROPE", "europe"),
    ("albania", "EUROPE", "europe"),
    ("serbia", "EUROPE", "europe"),
    ("slovenia", "EUROPE", "europe"),
    ("north macedonia", "EUROPE", "europe"),
    ("kosovo", "EUROPE", "europe"),
    ("poland", "EUROPE", "europe"),
    ("netherlands", "EUROPE", "europe"),
    ("belgium", "EUROPE", "europe"),
    ("luxembourg", "EUROPE", "europe"),
    ("denmark", "EUROPE", "europe"),
    ("sweden", "EUROPE", "europe"),
    ("finland", "EUROPE", "europe"),
    ("iceland", "EUROPE", "europe"),
    ("ireland", "EUROPE", "europe"),
    ("united kingdom", "EUROPE", "europe"),
    ("estonia", "EUROPE", "europe"),
    ("latvia", "EUROPE", "europe"),
    ("lithuania", "EUROPE", "europe"),
    ("malta", "EUROPE", "europe"),
    ("cyprus", "EUROPE", "europe"),
    ("europe", "EUROPE", "europe"),
    ("thailand", "FAR EAST", "thailand_malaysia"),
    ("malaysia", "FAR EAST", "thailand_malaysia"),
    ("japan", "FAR EAST", "other"),
    ("vietnam", "FAR EAST", "other"),
    ("indonesia", "FAR EAST", "other"),
    ("singapore", "FAR EAST", "other"),
    ("kenya", "AFRICA", "africa"),
    ("south africa", "AFRICA", "africa"),
    ("tanzania", "AFRICA", "africa"),
    ("morocco", "AFRICA", "africa"),
    ("egypt", "AFRICA", "africa"),
    ("kazakhstan", "CENTRAL ASIA", "central_asia"),
    ("uzbekistan", "CENTRAL ASIA", "central_asia"),
    ("kyrgyzstan", "CENTRAL ASIA", "central_asia"),
    ("india", "ASIA", "other"),
    ("sri lanka", "ASIA", "other"),
    ("maldives", "ASIA", "other"),
    ("nepal", "ASIA", "other"),
]


def seed_destination_mappings(db: Session) -> None:
    """Add any default destination mappings that are missing (existing rows are left as they are)."""
    existing = {m.country_or_keyword.lower() for m in db.query(DestinationMapping).all()}
    added = False
    for keyword, region, template in DEFAULT_DESTINATION_MAPPINGS:
        if keyword not in existing:
            db.add(DestinationMapping(country_or_keyword=keyword, region_name=region, pdf_template=template))
            added = True
    if added:
        db.commit()


def resolve_destination_mapping(db: Session, destination_country: str) -> Dict[str, Any]:
    """Resolve a destination country to its region and PDF template."""
    seed_destination_mappings(db)
    key = (destination_country or "").strip().lower()
    mapping = db.query(DestinationMapping).filter(DestinationMapping.country_or_keyword == key).first()
    if not mapping and key:
        # Partial match fallback, e.g. "Thailand & Malaysia" or "Montenegro, Albania"
        for row in db.query(DestinationMapping).all():
            if row.country_or_keyword in key or key in row.country_or_keyword:
                mapping = row
                break
    if mapping:
        return {"region_name": mapping.region_name, "pdf_template": mapping.pdf_template}
    return {"region_name": "OTHER", "pdf_template": "other"}


def build_itinerary_filename(
    destination_country: str,
    num_days: int,
    travel_date: Optional[str],
    version_number: int,
) -> str:
    """
    Generate consistent filename: Destination_Duration_TravelDate_Version.pdf
    Never includes customer names or phone numbers.
    """
    dest_clean = re.sub(r"[^A-Za-z0-9]+", "", (destination_country or "Trip").title()) or "Trip"
    duration_str = f"{max(1, int(num_days or 1))}Days"

    date_clean = "FlexibleDate"
    if travel_date:
        # Try to format YYYY-MM-DD into MonthYYYY (e.g. June2027), or sanitize
        m = re.match(r"^(\d{4})-(\d{2})(?:-\d{2})?$", travel_date.strip())
        if m:
            months = [
                "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
            ]
            month_idx = int(m.group(2))
            month_name = months[month_idx - 1] if 1 <= month_idx <= 12 else m.group(2)
            date_clean = f"{month_name}{m.group(1)}"
        else:
            date_clean = re.sub(r"[^A-Za-z0-9]+", "", travel_date) or "FlexibleDate"

    return f"{dest_clean}_{duration_str}_{date_clean}_v{version_number}.pdf"
