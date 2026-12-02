"""The trip's parcel details (what + New Trip and the edit pencil save: cities, addresses, consignor / consignee, material,
weight, invoice value, description, part load, depot code) <- RR web's edits of them (user 2026-12-02;
md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 17). Called by rr_pull_service for every trip it looks at.

RR web's parcel form sends EVERY field on every save, an emptied one as null. So:
- RR has a value and it differs from ours          -> taken;
- RR is empty, ours is filled                      -> cleared here only when RR is known to have held a value before
                                                      (older trips have fields that never reached RR - they stay);
- consignor / consignee name and GSTIN, first look  -> ours stay: create_trip filled RR's from the company record, nobody
  at a trip made before we sent them                  edited them (135 of 147 real trips); taken once RR web changes them
- + New Trip's fields not sent yet                 -> ours stay (the next Sync sends them);
- we sent an edit after RR was read for this look  -> nothing (RR's answer is older than ours);
- cities, material, weight, consignor, invoice value are never emptied (our trip and RR both need them).
What RR is known to hold is kept in trips.rr_synced_doc_urls[PARCEL_RR_KEY] (no migration)."""
import logging
from datetime import datetime, timezone
from decimal import Decimal

from app.config import settings
from app.models.trip import Trip

logger = logging.getLogger(__name__)

# {"has": [columns RR held at the last look / send], "at": when we last sent, "kept": {column: RR's value ours stands over}}
PARCEL_RR_KEY = "_parcel_rr"

# (our column, RR's parcel path, kind, may be emptied, label in the history)
FIELDS = (
    ("origin_rr_city_id", ("pickup_postal_address", "city"), "id", False, "Pickup city"),
    ("pickup_address_line1", ("pickup_postal_address", "address_line_1"), "text", True, "Pickup address line 1"),
    ("pickup_address_line2", ("pickup_postal_address", "address_line_2"), "text", True, "Pickup address line 2"),
    ("pickup_pin", ("pickup_postal_address", "pin"), "pin", True, "Pickup pin code"),
    ("pickup_no_entry_zone", ("pickup_postal_address", "no_entry_zone"), "bool", True, "Pickup no-entry zone"),
    ("destination_rr_city_id", ("unload_postal_address", "city"), "id", False, "Unload city"),
    ("unload_address_line1", ("unload_postal_address", "address_line_1"), "text", True, "Unload address line 1"),
    ("unload_address_line2", ("unload_postal_address", "address_line_2"), "text", True, "Unload address line 2"),
    ("unload_pin", ("unload_postal_address", "pin"), "pin", True, "Unload pin code"),
    ("unload_no_entry_zone", ("unload_postal_address", "no_entry_zone"), "bool", True, "Unload no-entry zone"),
    ("consignor_rr_company_id", ("sender", "sender_company"), "id", False, "Consignor company"),
    ("consignor_name", ("sender", "name"), "text", False, "Consignor name"),
    ("consignor_gstin", ("sender", "gstin"), "upper", True, "Consignor GSTIN"),
    ("consignee_rr_company_id", ("receiver", "receiver_company"), "id", True, "Consignee company"),
    ("consignee_name", ("receiver", "name"), "text", True, "Consignee name"),
    ("consignee_gstin", ("receiver", "gstin"), "upper", True, "Consignee GSTIN"),
    ("material_rr_id", ("material_type",), "id", False, "Material"),
    ("parcel_description", ("description",), "text", True, "Description"),
    ("part_load", ("part_load",), "bool", True, "Part load"),
    ("depot_code", ("depot_code",), "upper", True, "Depot code"),
)
LABELS = {c: label for c, *_x, label in FIELDS} | {"weight_value": "Weight", "invoice_value": "Trip invoice value"}
PROJECTION = {k: 1 for k in ("pickup_postal_address", "unload_postal_address", "sender", "receiver", "material_type",
                             "description", "part_load", "depot_code", "quantity", "quantity_unit", "cost")}
KEEP_AT_FIRST_LOOK = ("consignor_name", "consignor_gstin", "consignee_name", "consignee_gstin")
# our id column -> (our name column, RR resource holding the name)
NAME_OF = {"origin_rr_city_id": ("origin", "cities"), "destination_rr_city_id": ("destination", "cities"),
           "material_rr_id": ("load_item", "material_types")}
_OUR_UNITS = {"TONS": "TONNES", "KG": "KILOGRAMS", "QUINTAL": "TONNES"}      # units of older trips -> RR's names


def _norm(column, value, kind):
    if value is None or value == "":
        return None
    if kind == "bool":
        return True if value is True else None                                 # no = empty
    if kind == "pin":
        try:
            return str(int(float(value)))
        except (TypeError, ValueError):
            return None
    text = str(value).strip()
    if kind == "upper":
        text = text.upper()
    return text[:getattr(Trip.__table__.c[column].type, "length", None) or None] or None


def _known(trip) -> dict:
    return dict((trip.rr_synced_doc_urls or {}).get(PARCEL_RR_KEY) or {})


def _remember(trip, has, at, kept) -> None:
    known = {"has": sorted(has), **({"at": at} if at else {}), **({"kept": kept} if kept else {})}
    if known != _known(trip):
        trip.rr_synced_doc_urls = {**(trip.rr_synced_doc_urls or {}), PARCEL_RR_KEY: known}


def mark_sent(trip, updates: dict) -> None:
    """RR accepted these fields from us just now (+ New Trip / the edit pencil). The caller commits."""
    columns = {c for c, *_x in FIELDS}
    has = set(_known(trip).get("has") or [])
    for column, value in updates.items():
        if column in columns:
            has = has | {column} if value else has - {column}
    kept = {c: v for c, v in (_known(trip).get("kept") or {}).items() if c not in updates}
    _remember(trip, has, datetime.now(timezone.utc).isoformat(), kept)


def to_pull(trip, parcel: dict, read_at=None):
    """({our column: new value}, columns RR holds now, RR values ours stands over) - Nones when this look may not be
    used. Pure."""
    from_us = _known(trip).get("at")
    if from_us and read_at is not None and read_at <= datetime.fromisoformat(from_us):
        return None, None, None
    had, has, changes = set(_known(trip).get("has") or []), set(), {}
    kept_before, kept = _known(trip).get("kept") or {}, {}
    for column, path, kind, may_empty, _label in FIELDS:
        raw = parcel
        for key in path:
            raw = raw.get(key) if isinstance(raw, dict) else None
        theirs, ours = _norm(column, raw, kind), _norm(column, getattr(trip, column, None), kind)
        if theirs is not None:
            has.add(column)
            if theirs != ours:
                first_look = column in KEEP_AT_FIRST_LOOK and column not in had
                if ours is not None and (first_look or kept_before.get(column) == theirs):
                    kept[column] = theirs
                else:
                    changes[column] = theirs
        elif ours is not None and may_empty and column in had:
            changes[column] = False if kind == "bool" else None
    quantity, unit = parcel.get("quantity"), parcel.get("quantity_unit")
    if quantity and unit:
        our_unit = (trip.weight_unit or "").strip().upper()
        ours = round(float(trip.weight_value), 3) if trip.weight_value is not None else None
        if (round(float(quantity), 3), unit) != (ours, _OUR_UNITS.get(our_unit, our_unit)):
            changes["weight_value"], changes["weight_unit"] = Decimal(str(round(float(quantity), 3))), unit
    # RR keeps ONE value: the trip's invoice value until Stage 3, then the actual one (s3_actual_invoice_value).
    cost = parcel.get("cost")
    if cost and trip.s3_actual_invoice_value is None:
        if trip.invoice_value is None or round(float(trip.invoice_value), 2) != round(float(cost), 2):
            changes["invoice_value"] = Decimal(str(round(float(cost), 2)))
    return changes, has, kept


async def pull(trip, parcel: dict | None, read_at, client, token) -> list[str]:
    """Copy RR web's edits of the parcel details into the trip. Returns the columns changed; the caller commits."""
    if not parcel or "pickup_postal_address" not in parcel:
        return []
    changes, has, kept = to_pull(trip, parcel, read_at)
    if changes is None:
        return []
    for column, (name_column, resource) in NAME_OF.items():
        if column in changes:
            resp = await client.get(f"{settings.RR_API_BASE}/{resource}/{changes[column]}",
                                    headers={"Authorization": f"Bearer {token}"})
            name = (resp.json() or {}).get("name") if resp.status_code == 200 else None
            if name:
                changes[name_column] = str(name)[:200]
            else:
                logger.info(f"[RR Pull] {trip.trip_number}: {resource} name not readable - tried again at the next look")
                del changes[column]                                            # an id never without its name
    for column, value in changes.items():
        setattr(trip, column, value)
    if "weight_value" in changes:
        trip.weight = f"{changes['weight_value']:.3f}".rstrip("0").rstrip(".") + f" {changes['weight_unit']}"
    _remember(trip, has, _known(trip).get("at"), kept)
    return [c for c in changes if c in LABELS]
