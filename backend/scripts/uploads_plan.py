"""Shared planning for moving uploads into the document tables (dev only).

`build_plan` decides, without touching anything, which file becomes which row: every file of a trip becomes that trip's
own row in trip_documents (its number and valid-till date stay in the trip's `trips` columns). Nothing is merged and no trip is pointed at another trip's
file (user, 2026-12-04; rules at the top of md/TRIP_PAPERS_AND_SERVER_TO_DB_PLAN.md). The dry run reports the plan; the
copy script applies it.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import psycopg2
import psycopg2.extras

from app.core.document_map import TRIP, UPLOAD_COLUMNS

# Uploads kept outside the trip columns: name -> (query, id column) read as (id, url).
OTHER_SOURCES = {
    "profile_pictures": "SELECT id, profile_picture_url AS url FROM users WHERE profile_picture_url IS NOT NULL",
    "receiving_documents": "SELECT id, file_url AS url FROM receiving_documents WHERE file_url IS NOT NULL",
    "logos": "SELECT id, logo_url AS url FROM organization_branding WHERE logo_url IS NOT NULL",
}


@dataclass
class PlannedDoc:
    table: str
    doc_type: str
    url: str
    trip_id: str
    stage: int
    column: str
    slot: int = 0
    number: str = ""
    expiry: Optional[datetime] = None
    stamp: datetime = datetime.min
    submitted_by: Optional[str] = None
    attributed_username: Optional[str] = None


@dataclass
class Plan:
    docs: list
    same_file_in_two_columns: int


def urls_in(value, is_list):
    """The upload URLs held by one trip column (a JSON list for material docs)."""
    if not value:
        return []
    if is_list:
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except ValueError:
            parsed = [value]
        return [u for u in parsed if u] if isinstance(parsed, list) else [value]
    return [value]


def _planned(col, trip, url, slot):
    attributions = trip.get("field_attributions") or {}
    return PlannedDoc(
        table=TRIP, doc_type=f"{col.doc_type}_{col.side}" if col.side else col.doc_type, url=url, trip_id=str(trip["id"]),
        stage=col.stage, column=col.column, slot=slot,
        number=(trip.get(col.number_column) or "").strip().upper() if col.number_column else "",
        expiry=trip.get(col.expiry_column) if col.expiry_column else None,
        stamp=trip.get("s1_submitted_at") or trip.get("created_at") or datetime.min,
        submitted_by=str(trip[f"s{col.stage}_submitted_by"]) if trip.get(f"s{col.stage}_submitted_by") else None,
        attributed_username=attributions.get(col.attr_key) if col.attr_key else None,
    )


def build_plan(trips):
    """Every file link of every trip -> that trip's own row."""
    docs, seen, same_file = [], set(), 0
    for col in UPLOAD_COLUMNS:
        for trip in trips:
            for slot, url in enumerate(urls_in(trip.get(col.column), col.is_list)):
                if url in seen:          # the same file can sit in two columns (RR sync copies the loading slip into both)
                    same_file += 1
                    continue
                seen.add(url)
                docs.append(_planned(col, trip, url, slot))
    return Plan(docs, same_file)


TRIP_COLUMNS = sorted(
    {"id", "created_at", "s1_submitted_at", "field_attributions",
     "s1_submitted_by", "s2_submitted_by", "s3_submitted_by", "s4_submitted_by", "s5_submitted_by"}
    | {c.column for c in UPLOAD_COLUMNS} | {c.number_column for c in UPLOAD_COLUMNS if c.number_column}
    | {c.expiry_column for c in UPLOAD_COLUMNS if c.expiry_column}
)


def load_sources(url, read_only=True):
    """Everything the plan needs, read from the (dev) database."""
    conn = psycopg2.connect(url)
    try:
        conn.set_session(readonly=read_only, autocommit=True)
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(f"SELECT {', '.join(TRIP_COLUMNS)} FROM trips")
        trips = cur.fetchall()
        cur.execute("SELECT id, username FROM users")
        users = {str(r["id"]): r["username"] for r in cur.fetchall()}
        others = {}
        for name, query in OTHER_SOURCES.items():
            cur.execute(query)
            others[name] = [(str(r["id"]), r["url"]) for r in cur.fetchall()]
    finally:
        conn.close()
    return trips, users, others
