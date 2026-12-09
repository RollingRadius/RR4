"""Which trip fields and files changed since they were last sent to RR (user rule, 2026-11-20):

- changed and saved      -> sent on the next sync;
- saved but not changed  -> kept in our database only, not sent.

Every stage save snapshots the synced columns before it writes (snapshot) and, just before its commit, records the
columns whose value changed (record_changes). The sync then sends a stage's column only when that stage never synced
successfully before (new trips, failed stages, saves made before this rule existed) or the column is on the trip's
"changed" list (should_send); after RR accepted it the column is taken off the list (clear). Values pulled from RR,
files copied from the disk and links repointed by scripts are never recorded as changed, so they are not sent back.

The list lives in the trip's existing JSON column trips.rr_synced_doc_urls under CHANGED_KEY (no migration)."""

from datetime import date, datetime, timezone
from decimal import Decimal

CHANGED_KEY = "_changed"
# Columns whose value was taken from RR and not changed here since: RR web's next change of them is taken too, also before
# their stage was ever synced (a filled field of a never-synced stage is otherwise a user's own, not sent yet).
PULLED_KEY = "_pulled"
# RR web's value of each field as this trip last knew it: read by a pull, or just sent by our sync and accepted. RR web's value
# differing from it means RR web staff changed it since, and the pull takes it - also over a value saved here and not synced yet:
# the latest change wins, and the Sync button pulls it before sending (user, 2026-12-07, main case C). Not known yet -> RR web's
# value is only remembered (an older trip's first look must not undo a user's unsynced change).
RR_KNOWN_KEY = "_rr_known"
# + New Trip's parcel fields RR's create_trip has no input for could not be sent yet; the next Sync sends them.
PARCEL_PENDING_KEY = "_parcel_pending"

# The columns each stage's sync sends to RR.
STAGE_COLUMNS = {
    1: ("s1_driving_license_url", "s1_driving_license_back_url", "s1_aadhaar_url", "s1_aadhaar_back_url",
        "s1_driving_license", "s1_aadhaar",
        "s1_rc", "s1_rc_back", "s1_rc_number", "s1_pollution", "s1_puc_number", "s1_fitness", "s1_fitness_number",
        "s1_permit", "s1_permit_number", "s1_insurance", "s1_insurance_number",
        "s1_pan", "s1_pan_number", "s1_tax_declaration", "s1_tax_declaration_expiry", "s1_cancelled_cheque",
        "s1_helper_rr_user_id"),
    2: ("s2_loading_slip_url",),
    3: ("s3_eway_bill_number", "s3_eway_bill_url", "s3_eway_bill_issue_date", "s3_eway_bill_expiry_date",
        "s3_loaded_truck_weight_kg", "s3_loaded_truck_weight_unit", "s3_loaded_weight_slip_url", "s3_material_doc_urls",
        "s3_invoice_number", "s3_vehicle_reach_datetime", "s3_loading_start_datetime", "s3_actual_invoice_value"),
    4: ("s4_diesel_receipt_url", "s4_vehicle_exit_datetime", "s4_bilty_url"),
    5: ("s5_pod_url", "s5_halting_charge", "s5_vehicle_reach_datetime", "s5_unloading_start_datetime",
        "s5_unloading_end_datetime"),
}
ALL_COLUMNS = tuple(c for cols in STAGE_COLUMNS.values() for c in cols)


def snapshot(trip) -> dict:
    """The synced columns' values before a save writes."""
    return {c: getattr(trip, c, None) for c in ALL_COLUMNS}


def record_changes(trip, before: dict) -> list[str]:
    """Put every synced column whose value differs from `before` on the trip's changed list. Returns them."""
    changed = [c for c, old in before.items() if getattr(trip, c, None) != old]
    if changed:
        marks = dict(trip.rr_synced_doc_urls or {})
        marks[CHANGED_KEY] = sorted(set(marks.get(CHANGED_KEY) or []) | set(changed))
        if marks.get(PULLED_KEY):
            marks[PULLED_KEY] = sorted(set(marks[PULLED_KEY]) - set(changed))
        trip.rr_synced_doc_urls = marks
    return changed


def mark_changed(trip, columns) -> None:
    """The user chose these over what RR web has, although the trip itself already held them: they are sent again."""
    if columns:
        marks = dict(trip.rr_synced_doc_urls or {})
        marks[CHANGED_KEY] = sorted(set(marks.get(CHANGED_KEY) or []) | set(columns))
        trip.rr_synced_doc_urls = marks


def mark_pulled(trip, columns) -> None:
    """These values were just taken from RR."""
    marks = dict(trip.rr_synced_doc_urls or {})
    marks[PULLED_KEY] = sorted(set(marks.get(PULLED_KEY) or []) | (set(columns) & set(ALL_COLUMNS)))
    trip.rr_synced_doc_urls = marks


def came_from_rr(trip, column: str) -> bool:
    return column in ((getattr(trip, "rr_synced_doc_urls", None) or {}).get(PULLED_KEY) or [])


def parcel_pending(trip) -> bool:
    return bool((getattr(trip, "rr_synced_doc_urls", None) or {}).get(PARCEL_PENDING_KEY))


def set_parcel_pending(trip, pending: bool) -> None:
    marks = {k: v for k, v in (trip.rr_synced_doc_urls or {}).items() if k != PARCEL_PENDING_KEY}
    if pending:
        marks[PARCEL_PENDING_KEY] = True
    trip.rr_synced_doc_urls = marks


def booking_facts(trip) -> tuple:
    """Whose papers a read of RR was for. Changed since the read -> it is about the OLD driver / truck / owner / booking (a reassign
    during a background check put the old driver's licence on the new driver's trip, fc11 2026-12-02, RR-04574)."""
    return tuple(str(getattr(trip, c, None) or "") for c in ("rr_driver_id", "rr_vehicle_id", "transporter_rr_company_id",
                                                            "transporter_rr_user_id", "booking_status", "status"))


def touched_since(trip, read_at, facts=None) -> bool:
    """Saved, synced or pulled here after `read_at`: what was read from RR then is older than our trip and must not be applied.
    The background check reads all trips first and applies them one by one; a trip opened (or synced) in between got its new
    values replaced by the old ones until the next look (fc11 2026-12-02, RR-69869)."""
    if facts is not None and facts != booking_facts(trip):      # exact; updated_at is when the saving request began
        return True
    for name in ("updated_at", "rr_web_changed_at", "rr_synced_at", *(f"rr_s{s}_synced_at" for s in range(1, 6))):
        at = getattr(trip, name, None)
        if at is not None and (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) > read_at:
            return True
    return False


def changed_columns(trip) -> set:
    return set((getattr(trip, "rr_synced_doc_urls", None) or {}).get(CHANGED_KEY) or [])


def should_send(trip, column: str, stage_synced_before: bool) -> bool:
    """Send this column now? Yes when its stage never synced successfully before, else only when it changed."""
    return (not stage_synced_before) or column in changed_columns(trip)


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def remember_rr_values(trip, values: dict) -> None:
    """RR web holds these values now ({column: value}, None = nothing in RR web)."""
    if values:
        marks = dict(getattr(trip, "rr_synced_doc_urls", None) or {})
        marks[RR_KNOWN_KEY] = {**(marks.get(RR_KNOWN_KEY) or {}), **{c: _plain(v) for c, v in values.items()}}
        trip.rr_synced_doc_urls = marks


def forget_rr_values(trip, columns) -> None:
    marks = dict(getattr(trip, "rr_synced_doc_urls", None) or {})
    known = {c: v for c, v in (marks.get(RR_KNOWN_KEY) or {}).items() if c not in set(columns)}
    if known:
        marks[RR_KNOWN_KEY] = known
    else:
        marks.pop(RR_KNOWN_KEY, None)
    trip.rr_synced_doc_urls = marks


def rr_known(trip, column: str) -> tuple[bool, object]:
    """(known?, RR web's value as the trip last knew it)."""
    known = (getattr(trip, "rr_synced_doc_urls", None) or {}).get(RR_KNOWN_KEY) or {}
    return column in known, known.get(column)


def sent(trip, columns) -> None:
    """RR accepted these columns: off the changed list, and RR web now holds the trip's values of them."""
    clear(trip, columns)
    remember_rr_values(trip, {c: getattr(trip, c, None) for c in columns})


def clear(trip, columns) -> None:
    """Take columns RR has accepted off the changed list."""
    marks = dict(getattr(trip, "rr_synced_doc_urls", None) or {})
    left = set(marks.get(CHANGED_KEY) or []) - set(columns)
    if left:
        marks[CHANGED_KEY] = sorted(left)
    else:
        marks.pop(CHANGED_KEY, None)
    trip.rr_synced_doc_urls = marks


# ── Stage 1 is sent in parts (driver / truck / insurance / owner papers / cheque / helper) ─────────────────────────────────────
# One failed part (e.g. the cheque: the owner has no bank account in RR) used to keep the WHOLE stage "never synced":
# every Stage 1 mark stayed, RR web's later changes to papers RR had accepted were never pulled, and the next sync sent
# our older values back over them (fc11, 2026-11-25). Each part RR accepted is now recorded and its marks cleared; a
# failed part stays pending on its own. Kept in rr_synced_doc_urls under S1_PARTS_OK_KEY (no migration).
S1_PARTS = {
    "driver": ("s1_driving_license_url", "s1_driving_license_back_url", "s1_aadhaar_url", "s1_aadhaar_back_url",
               "s1_driving_license", "s1_aadhaar"),
    "vehicle": ("s1_rc", "s1_rc_back", "s1_rc_number", "s1_pollution", "s1_puc_number", "s1_fitness",
                "s1_fitness_number", "s1_permit", "s1_permit_number"),
    "insurance": ("s1_insurance", "s1_insurance_number"),
    "owner": ("s1_pan", "s1_pan_number", "s1_tax_declaration", "s1_tax_declaration_expiry"),
    "cheque": ("s1_cancelled_cheque",),
    "helper": ("s1_helper_rr_user_id",),
}
S1_PARTS_OK_KEY = "_s1_parts_ok"
assert set(c for cols in S1_PARTS.values() for c in cols) == set(STAGE_COLUMNS[1])


def s1_part_of(column: str):
    return next((p for p, cols in S1_PARTS.items() if column in cols), None)


def s1_parts_ok(trip) -> set:
    return set((getattr(trip, "rr_synced_doc_urls", None) or {}).get(S1_PARTS_OK_KEY) or [])


def s1_part_synced(trip, part) -> bool:
    """This Stage 1 part reached RR at least once (the whole stage synced, or this part did)."""
    return getattr(trip, "rr_s1_sync_status", None) == "synced" or (part is not None and part in s1_parts_ok(trip))


def mark_s1_parts_ok(trip, parts) -> None:
    """RR accepted these parts: recorded, and their columns taken off the changed list."""
    parts = set(parts)
    if not parts:
        return
    sent(trip, [c for p in parts for c in S1_PARTS[p]])
    marks = dict(getattr(trip, "rr_synced_doc_urls", None) or {})
    marks[S1_PARTS_OK_KEY] = sorted(set(marks.get(S1_PARTS_OK_KEY) or []) | parts)
    trip.rr_synced_doc_urls = marks


def forget_s1_parts(trip, parts) -> None:
    """Papers of these parts left the trip (reassign / booking cancel): their marks and "reached RR" record go too,
    so the NEW driver's / truck's / owner's papers are pulled and sent as new."""
    clear(trip, [c for p in parts for c in S1_PARTS[p]])
    forget_rr_values(trip, [c for p in parts for c in S1_PARTS[p]])
    marks = dict(getattr(trip, "rr_synced_doc_urls", None) or {})
    left = set(marks.get(S1_PARTS_OK_KEY) or []) - set(parts)
    if left:
        marks[S1_PARTS_OK_KEY] = sorted(left)
    else:
        marks.pop(S1_PARTS_OK_KEY, None)
    trip.rr_synced_doc_urls = marks
