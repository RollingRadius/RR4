"""Helpers for a trip's papers and RR web (user, 2026-12-05; md/RR_PULL_AND_SAVE_RULES.md).

RR web's values and papers that differ from the trip's are SAVED on the trip by the pull (rr_pull_service), except what was
changed here and not synced yet (rr_change_marks). Every answer shows the trip's own database values: nothing is overlaid.
"""

import re
from datetime import datetime, timezone

PERSON = "person:"           # an owner who is a person is named "person:<RR user id>", a company by its RR id


def owner_key(trip) -> str | None:
    """The truck owner of the trip: his company, else the person himself (he may also be the driver)."""
    if trip.transporter_rr_company_id:
        return trip.transporter_rr_company_id
    return PERSON + trip.transporter_rr_user_id if trip.transporter_rr_user_id else None


def same_value(a, b, column: str = "") -> bool:
    """The same number (spaces and case do not count; nor dashes in a licence, Aadhaar or RC number) or the same moment."""
    def norm(v):
        if isinstance(v, datetime):
            return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
        drop = r"[\s\-]" if column in ("s1_driving_license", "s1_aadhaar", "s1_rc_number") else r"\s"
        return re.sub(drop, "", str(v or "")).upper() or None
    return norm(a) == norm(b)


def trip_dict(db, trip) -> dict:
    """The trip as the app gets it: its own database values."""
    return trip.to_dict()
