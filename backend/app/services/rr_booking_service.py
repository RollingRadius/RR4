"""Cancel booking / re-book / cancel trip (md/RR_BOOKING_CANCEL_RULES.md, user decisions 2026-11-20).

Each action is sent to RR at once (no separate sync) and our trip is changed only after RR accepted it:
- cancel booking: RR `cancel_vehicle_booking_by_trip_owner` {trip_id, cancel_remark}; refused for ever once a loaded
  weight / weight slip exists in RR or in our trip (same as RR web, whose Loading dialog cannot remove a weight);
- re-book: RR web's own booking order - truck offer -> offline price -> award -> driver on the truck's crew -> book;
- cancel trip: RR `cancel_trip_for_non_placement` (only when no truck is booked). Its reason is kept in our database
  only (user, 2026-11-20); the cancel-booking reason also goes to RR as cancel_remark.
On cancel booking the old truck, driver and owner leave the trip completely (papers, numbers, "already sent" marks,
cached RR file ids, Stage 2-3 truck checks, GPS link), so nothing of theirs can ever be sent to the next booking's
records (lesson of F10: owner papers went to the driver's record).
"""
import json
import logging
from datetime import datetime, timezone

import httpx
import jwt

from app.config import settings
from app.core.document_map import UPLOAD_COLUMNS
from app.services import rr_change_marks

logger = logging.getLogger(__name__)

CSR_ROLES = {"CSR", "CSR Supervisor"}
BOOKING_CANCELLED = "booking_cancelled"
REBOOKED = "rebooked"
BOOKING_REASON_MAX = 500          # RR web's Cancel Booking box (maxlength 500)
TRIP_REASON_MAX = 1000            # our database only
WEIGHT_RECORDED_MSG = "The truck is loaded (weight recorded), so this booking can't be cancelled."
# RR web's booking amount (manage-bidding offlineBidAmount, test + prod): required, 999 - 99,999,999, up to 5 decimals
# (user 2026-12-01: follow RR web). RR's server takes any number.
BOOKING_AMOUNT_MIN, BOOKING_AMOUNT_MAX = 999, 99_999_999
BOOKING_AMOUNT_MSG = "The booking amount must be between 999 and 99,999,999 (up to 5 decimals), as in RR web."
RR_DATETIME = "%Y-%m-%dT%H:%M:%S"        # RR's datetime format (Eve DATE_FORMAT, bidding.py datetime_format)


def check_booking_amount(value):
    """RR web's booking amount rule; returns the value or raises ValueError (pydantic shows the message)."""
    if value is None:
        return value
    v = float(value)
    if not (BOOKING_AMOUNT_MIN <= v <= BOOKING_AMOUNT_MAX) or round(v, 5) != v:
        raise ValueError(BOOKING_AMOUNT_MSG)
    return v


def rr_datetime(dt) -> str:
    """A datetime as RR stores it: UTC digits, no offset."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime(RR_DATETIME)
# RR keeps ONE offer per truck owner (company, or person with no company) on a trip and refuses that owner's trucks
# after a cancel; re-awarding the old offer books on its deleted purchase order (md/RR_SAME_TRUCK_REBOOK_BUG.md).
# So after a cancel only ANOTHER owner's truck can be booked on the trip (user, 2026-11-27).
CANCELLED_OFFER_STATUSES = ("Booking Canceled By Trip Owner", "Booking Canceled By Vehicle Owner")
# Offers RR reuses when the same owner's truck is added again (save_potential_vehicle_to_be_hired_v2); any other status
# makes RR refuse that owner ("booking is canceled" / "Already exists" / "removed").
REUSABLE_OFFER_STATUSES = ("To Be Hired", "Interested", "Interested And To Be Hired", "Bidding Requested")
PROVIDER_CANCELLED_MSG = "RR can't book this provider again on this trip. Choose another provider's truck."

# Every "already sent" key of a Stage 1 document (driver, truck, owner) in trips.rr_synced_doc_urls.
STAGE1_SYNC_KEY_PREFIXES = (
    "Driving Licence::", "Aadhaar Card::", "Registration Certificate::", "PUC Certificate::",
    "Fitness Certificate::", "Permit::", "Insurance::", "Owner PAN::", "Owner Tax Declaration::", "Owner Cheque::",
)
# The trip's cached RR file ids of Stage 1 documents.
STAGE1_RR_FILE_ID_COLUMNS = (
    "rr_dl_file_id", "rr_dl_back_file_id", "rr_aadhaar_file_id", "rr_aadhaar_back_file_id", "rr_pan_file_id",
    "rr_tax_declaration_file_id", "rr_rc_file_id", "rr_rc_back_file_id", "rr_puc_file_id", "rr_fitness_file_id",
    "rr_permit_file_id", "rr_insurance_file_id",
)
STAGE1_NUMBER_COLUMNS = (
    "s1_driver_name", "s1_driver_phone", "s1_driving_license", "s1_aadhaar", "s1_rc_number", "s1_puc_number",
    "s1_fitness_number", "s1_permit_number", "s1_insurance_number", "s1_pan_number", "s1_tax_declaration_expiry",
    "s1_helper_rr_user_id", "s1_helper_name", "s1_helper_phone",
)
# Stage 2 / 3 values that belong to the booked truck (user decision: the loading slip, e-way bill and invoice stay).
TRUCK_STAGE_COLUMNS = (
    "s2_specs_verified", "s2_docs_verified", "s2_driver_docs_valid", "s2_entry_permission", "s2_verified_at",
    "s2_dharam_kanta_loc", "s2_empty_weight_kg", "s2_empty_weight_unit",
    "s3_driver_parked", "s3_docs_submitted", "s3_security_verified", "s3_driver_exited_cabin", "s3_wheel_stoppers",
    "s3_safety_gear", "s3_vehicle_reach_datetime", "s3_empty_truck_weight_kg", "s3_empty_truck_weight_unit",
)
BOOKING_COLUMNS = ("rr_vehicle_id", "vehicle_number", "rr_driver_id", "driver_id", "transporter_rr_company_id",
                   "transporter_rr_user_id", "rr_booking_id")


# ── Checks ──────────────────────────────────────────────────────────────────────

def token_roles(token: str | None) -> list[str]:
    """The roles inside an RR access token (RR's JWT 'roles' claim). Read only - RR checks the signature itself."""
    if not token:
        return []
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except Exception:
        return []
    roles = claims.get("roles") or []
    return [str(r) for r in roles] if isinstance(roles, list) else []


def is_csr_token(token: str | None) -> bool:
    return bool(CSR_ROLES & set(token_roles(token)))


def weight_recorded_locally(trip) -> bool:
    """Our trip holds a loaded weight or a loaded-weight slip (synced or not)."""
    return bool(trip.s3_loaded_truck_weight_kg or trip.s3_loaded_weight_slip_url)


def weight_recorded_in_rr(parcels: list[dict]) -> bool:
    """RR web's rule (vehicles.component.ts checkBookingCancelableOrNot): any parcel with a weight slip
    (documents.weight_receipt present at all) or an actual kanta weight value."""
    for p in parcels or []:
        if (p.get("documents") or {}).get("weight_receipt") is not None:
            return True
        if (p.get("actual_kanta_weight") or {}).get("weight"):
            return True
    return False


def rr_message(resp) -> str:
    """RR's own refusal text."""
    try:
        body = resp.json()
    except Exception:
        return (resp.text or "")[:300]
    if isinstance(body, dict):
        msg = body.get("statusText") or (body.get("_error") or {}).get("message") or body.get("_issues")
        if msg:
            return msg if isinstance(msg, str) else json.dumps(msg)[:300]
    return (resp.text or "")[:300]


# ── RR reads ────────────────────────────────────────────────────────────────────

def _hdr(token: str, json_body: bool = False) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


async def rr_parcels(client: httpx.AsyncClient, token: str, rr_trip_id: str) -> list[dict] | None:
    """All parcels of the RR trip (None when RR cannot be read)."""
    resp = await client.get(f"{settings.RR_API_BASE}/parcels", headers=_hdr(token),
                            params={"where": json.dumps({"trip_id": rr_trip_id}), "max_results": 50})
    if resp.status_code != 200:
        return None
    return resp.json().get("_items", [])


async def rr_booked_offer(client: httpx.AsyncClient, token: str, rr_trip_id: str) -> tuple[bool, dict | None]:
    """(could read, the trip's Booked truck offer or None)."""
    resp = await client.get(f"{settings.RR_API_BASE}/potential_vehicles", headers=_hdr(token),
                            params={"where": json.dumps({"trip_id": rr_trip_id, "vehicle_status": "Booked"}),
                                    "max_results": 1})
    if resp.status_code != 200:
        return False, None
    items = resp.json().get("_items", [])
    return True, (items[0] if items else None)


async def cancelled_providers(client: httpx.AsyncClient, token: str, rr_trip_id: str) -> dict | None:
    """Who RR won't book on this trip again - RR's two checks (bidding.py save_potential_vehicle_to_be_hired_v2 and
    potential_vehicles/hooks.py before_insert_potential_vehicle; same in prod), user 2026-11-28:
    - "companies" / "users": owners whose offer on the trip RR won't reuse (any status but To Be Hired / Interested /
      Interested And To Be Hired / Bidding Requested). RR looks the offer up by the TRUCK's real owner, so none of
      that owner's trucks can be booked.
    - "participants": owners of EVERY offer on the trip. When the truck's owner has no offer, RR makes a new one
      under the participant (the company / person booked to - the hirer for a hired truck) and refuses if that
      participant already has any offer on the trip.
    None when RR cannot be read."""
    resp = await client.get(f"{settings.RR_API_BASE}/potential_vehicles", headers=_hdr(token), params={
        "where": json.dumps({"trip_id": rr_trip_id}),
        "projection": json.dumps({"vehicle_owner_company_id": 1, "vehicle_owner_user_id": 1, "vehicle_status": 1}),
        "max_results": 100})
    if resp.status_code != 200:
        return None
    blocked = {"companies": set(), "users": set()}
    every = {"companies": set(), "users": set()}
    for offer in resp.json().get("_items", []):
        kind, owner = (("companies", offer["vehicle_owner_company_id"]) if offer.get("vehicle_owner_company_id")
                       else ("users", offer.get("vehicle_owner_user_id")))
        if not owner:
            continue
        every[kind].add(str(owner))
        if offer.get("vehicle_status") not in REUSABLE_OFFER_STATUSES:
            blocked[kind].add(str(owner))
    return {"companies": sorted(blocked["companies"]), "users": sorted(blocked["users"]),
            "participants": {"companies": sorted(every["companies"]), "users": sorted(every["users"])}}


async def truck_owner(client: httpx.AsyncClient, token: str, rr_vehicle_id: str) -> tuple[str | None, str | None] | None:
    """(company id, None) or (None, person id): the truck's REAL owner in RR (`created_by_company`, else
    `created_by`) - what RR looks the trip's offer up by (save_potential_vehicle_to_be_hired_v2), also for a HIRED
    truck booked to its hirer. None when RR cannot be read."""
    resp = await client.get(f"{settings.RR_API_BASE}/vehicles/{rr_vehicle_id}", headers=_hdr(token),
                            params={"projection": json.dumps({"created_by": 1, "created_by_company": 1})})
    if resp.status_code != 200:
        return None
    v = resp.json()
    company, person = v.get("created_by_company"), v.get("created_by")
    company = company.get("_id") if isinstance(company, dict) else company
    person = person.get("_id") if isinstance(person, dict) else person
    return (str(company), None) if company else (None, str(person) if person else None)


def rebook_blocked(offers: dict, truck_owner: tuple[str | None, str | None],
                   participant: tuple[str | None, str | None]) -> bool:
    """True when RR would refuse booking this truck to this participant on the trip (cancelled_providers' two
    checks): the truck's real owner has an offer RR won't reuse; or the owner has no offer and the participant
    already has one (RR's insert check). An owner's reusable offer is reused by RR, whoever the participant is."""
    def has(group: dict, owner) -> bool:
        company, person = owner
        return (company in group.get("companies", [])) if company else bool(person) and person in group.get("users", [])
    if has(offers, truck_owner):
        return True
    if has(offers.get("participants", {}), truck_owner):
        return False
    return has(offers.get("participants", {}), participant)


async def booking_guard(trip, client: httpx.AsyncClient, token: str) -> str | None:
    """Why this trip must not be synced now, or None. Stops the sync (nothing sent) when the trip or its booking is
    cancelled, or when RR's booked truck is not the trip's truck any more (booking changed / cancelled in RR web)."""
    if trip.status == "cancelled":
        return "Trip is cancelled - nothing is synced."
    if trip.booking_status == BOOKING_CANCELLED:
        return "The truck booking was cancelled - book another truck first."
    if not (trip.rr_trip_id and trip.rr_vehicle_id):
        return None
    try:
        ok, offer = await rr_booked_offer(client, token, trip.rr_trip_id)
    except Exception as exc:
        return f"Could not check the booking in RR ({str(exc)[:120]}) - nothing sent."
    if not ok:
        return "Could not check the booking in RR - nothing sent."
    if offer is None:
        return "The truck booking was cancelled in RR web - nothing sent. Book another truck from the app."
    if str(offer.get("vehicle") or "") != str(trip.rr_vehicle_id):
        return "The booked truck was changed in RR web - nothing sent. Cancel and re-book from the app."
    return None


# ── Our side ────────────────────────────────────────────────────────────────────

def reset_trip_after_booking_cancel(trip) -> None:
    """The old truck, driver and owner leave the trip completely (md/RR_BOOKING_CANCEL_RULES.md 9.3). Stored
    documents stay under their own driver / truck / owner; only the trip's links, numbers and "already sent" state
    go. The loading slip, e-way bill and invoice stay. The caller commits."""
    for col in BOOKING_COLUMNS:
        setattr(trip, col, None)
    for c in UPLOAD_COLUMNS:
        if c.stage == 1:
            setattr(trip, c.column, None)
    for col in STAGE1_NUMBER_COLUMNS + STAGE1_RR_FILE_ID_COLUMNS + TRUCK_STAGE_COLUMNS:
        setattr(trip, col, None)
    synced = {k: v for k, v in (trip.rr_synced_doc_urls or {}).items()
              if not k.startswith(STAGE1_SYNC_KEY_PREFIXES) and k != rr_change_marks.S1_PARTS_OK_KEY}
    stage1 = set(rr_change_marks.STAGE_COLUMNS.get(1, ()))
    changed = [c for c in synced.get(rr_change_marks.CHANGED_KEY, []) if c not in stage1]
    if changed:
        synced[rr_change_marks.CHANGED_KEY] = changed
    else:
        synced.pop(rr_change_marks.CHANGED_KEY, None)
    trip.rr_synced_doc_urls = synced
    trip.s1_submitted_at = None
    for col in ("s1_submitted_by", "s2_submitted_by", "s3_submitted_by", "s1_claimed_by", "s1_claimed_at",
                "s2_claimed_by", "s2_claimed_at", "s3_claimed_by", "s3_claimed_at"):
        if hasattr(trip, col):
            setattr(trip, col, None)
    trip.rr_s1_sync_status = "not_synced"
    trip.rr_s1_sync_error = None
    trip.rr_s1_synced_at = None
    trip.current_stage = 0
    trip.booking_status = BOOKING_CANCELLED


def apply_rebooking(trip, *, rr_vehicle_id: str, vehicle_number: str | None, rr_driver_id: str,
                    owner_rr_company_id: str | None, booking_id: str | None, booking_amount,
                    owner_rr_user_id: str | None = None) -> None:
    """The new booking on our trip. Stage 1 starts empty (pre-filled from RR web on the Stage 1 screen) and is
    'not synced', so its first sync sends everything - to the NEW driver / truck / booking owner only. The caller
    commits, then links the driver (GPS) and collects the new owner's papers."""
    trip.rr_vehicle_id = rr_vehicle_id
    trip.vehicle_number = vehicle_number
    trip.rr_driver_id = rr_driver_id
    trip.transporter_rr_company_id = owner_rr_company_id
    trip.transporter_rr_user_id = None if owner_rr_company_id else owner_rr_user_id   # an owner person, no company
    trip.rr_booking_id = booking_id
    if booking_amount is not None:
        trip.booking_amount = booking_amount
    # 'rebooked' (not NULL): booked again, and the trip keeps the mark that it has had a cancel - the app then loads
    # the Cancellations list only for trips with a booking_status (user, 2026-11-21). Every guard compares with
    # BOOKING_CANCELLED only, so a re-booked trip works like any booked trip.
    trip.booking_status = REBOOKED
    trip.rr_s1_sync_status = "not_synced"


# ── RR writes ───────────────────────────────────────────────────────────────────

async def cancel_booking_in_rr(client, token, rr_trip_id: str, reason: str) -> tuple[bool, str]:
    resp = await client.post(f"{settings.RR_API_BASE}/cancel_vehicle_booking_by_trip_owner",
                             headers=_hdr(token, True), json={"trip_id": rr_trip_id, "cancel_remark": reason})
    return resp.status_code == 200, rr_message(resp)


TRUCK_UNREADABLE_MSG = "Could not read the truck's crew from RR - nothing was changed"


KEEP_HELPER = object()         # the truck's Helper stays as RR has him


async def crew_with_truck_helper(client, token, rr_vehicle_id: str, rr_driver_id: str,
                                 helper=KEEP_HELPER) -> list[dict] | None:
    """The crew for RR's add_vehicle_crew as RR web's crew dialog sends it (driver-documents.component.ts
    getCrewPayload, test = prod 3.6): the chosen Driver + the truck's existing Helper kept as RR has it. add_vehicle_crew
    REPLACES the truck's (and the booked trip's) crew, so sending the Driver alone dropped the Helper (found 2026-12-01).
    RR web's form holds one Helper - the last one in the truck's crew. `helper`: an RR user id = this Helper, None = no
    Helper (RR web's emptied field), left out = keep the truck's. A person who was already in that seat keeps RR's
    assigned_at. None when the truck can't be read."""
    now = datetime.now(timezone.utc).strftime(RR_DATETIME)
    r = await client.get(f"{settings.RR_API_BASE}/vehicles/{rr_vehicle_id}", headers=_hdr(token),
                         params={"projection": json.dumps({"crew": 1})})
    if r.status_code != 200:
        return None
    seats = {}                                            # position -> (worker id, assigned_at); the last one counts
    for c in r.json().get("crew") or []:
        w = c.get("worker")
        w = w.get("_id") if isinstance(w, dict) else w
        if w:
            seats[c.get("position") or "Driver"] = (str(w), c.get("assigned_at"))

    def row(worker, position):
        old_worker, at = seats.get(position, (None, None))
        return {"worker": worker, "position": position, "assigned_at": (at if old_worker == worker else None) or now}

    if helper is KEEP_HELPER:
        helper = seats.get("Helper", (None, None))[0]
    crew = [row(str(rr_driver_id), "Driver")]
    if helper and str(helper) != str(rr_driver_id):
        crew.append(row(str(helper), "Helper"))
    return crew


def crew_helper(crew) -> str | None:
    """The Helper's RR user id in an RR crew list (the last one, as RR web's crew dialog), or None."""
    found = [c["worker"] for c in crew or [] if c.get("position") == "Helper" and c.get("worker")]
    if not found:
        return None
    return str(found[-1].get("_id") if isinstance(found[-1], dict) else found[-1])


async def save_helper_in_rr(client, token, *, rr_trip_id: str, rr_vehicle_id: str, rr_driver_id: str,
                            rr_helper_id: str | None) -> tuple[bool, str | None]:
    """RR web's crew dialog save (add_vehicle_crew): the trip's Driver + this Helper (None = no Helper) on the truck and
    the booked trip. (accepted, why not)."""
    crew = await crew_with_truck_helper(client, token, rr_vehicle_id, rr_driver_id, rr_helper_id)
    if crew is None:
        return False, TRUCK_UNREADABLE_MSG
    r = await client.post(f"{settings.RR_API_BASE}/add_vehicle_crew", headers=_hdr(token, True),
                          json={"vehicle_id": rr_vehicle_id, "trip_id": rr_trip_id, "crew": crew})
    return (True, None) if r.status_code == 200 else (False, rr_message(r))


async def book_truck_in_rr(client, token, *, rr_trip_id: str, rr_vehicle_id: str, owner_rr_company_id: str | None,
                           rr_driver_id: str, booking_amount: float,
                           owner_rr_user_id: str | None = None,
                           booking_back_date=None) -> tuple[bool, str, str | None]:
    """RR web's booking order (tracked 2026-11-20). Returns (booked, message, potential_vehicle_id). The owner is a
    company (participant_company_id) or a person with no company (participant_user_id), as RR web books them."""
    base = settings.RR_API_BASE
    participant = ({"participant_company_id": owner_rr_company_id} if owner_rr_company_id
                   else {"participant_user_id": owner_rr_user_id})
    crew = await crew_with_truck_helper(client, token, rr_vehicle_id, rr_driver_id)   # read first: nothing sent yet
    if crew is None:
        return False, TRUCK_UNREADABLE_MSG, None
    r = await client.post(f"{base}/v2/save_potential_vehicle_to_be_hired", headers=_hdr(token, True),
                          json={"vehicle_id": rr_vehicle_id, "trip_id": rr_trip_id, **participant})
    pv = r.json().get("potential_vehicle_id") if r.status_code == 200 else None
    if not pv and "booking is canceled" in rr_message(r).lower():
        # This owner's booking on the trip was cancelled: RR refuses all his trucks, and re-awarding his old offer
        # would book on its deleted purchase order - never done (user, 2026-11-27).
        return False, PROVIDER_CANCELLED_MSG, None
    if not pv:
        return False, f"Adding the truck to the trip failed: {rr_message(r)}", None
    steps = (
        ("Saving the booking amount", "submit_offline_bid_by_trip_owner", {"potential_vehicle_id": pv, "amount": booking_amount}),
        ("Awarding the truck", "award_bidding", {"potential_vehicle_id": pv}),
        # the Driver + the truck's Helper (RR replaces the whole crew - a Driver alone dropped the Helper)
        ("Adding the driver to the truck", "add_vehicle_crew", {"potential_vehicle_id": pv, "crew": crew}),
        # RR web's Confirm Booking dialog: an optional earlier "Booking Date And Time" (booking_back_date; RR refuses a
        # date before the trip's creation or in the future) - user 2026-12-01
        ("Booking the truck", "award_vehicle", {"trip_id": rr_trip_id, "potential_vehicle_id": pv,
                                                **({"booking_back_date": rr_datetime(booking_back_date)}
                                                   if booking_back_date else {})}),
    )
    for label, path, body in steps:
        r = await client.post(f"{base}/{path}", headers=_hdr(token, True), json=body)
        if r.status_code != 200:
            return False, f"{label} failed: {rr_message(r)}", pv
    return True, rr_message(r), pv


async def rr_booking_id(client, token, rr_trip_id: str) -> str | None:
    """The RR trip's booking id after a booking (booked_vehicle.booking_id), or None."""
    resp = await client.get(f"{settings.RR_API_BASE}/trips/{rr_trip_id}", headers=_hdr(token))
    if resp.status_code != 200:
        return None
    bid = (resp.json().get("booked_vehicle") or {}).get("booking_id")
    return str(bid) if bid else None


async def cancel_trip_in_rr(client, token, rr_trip_id: str) -> tuple[bool, str]:
    """RR's trip cancel (no reason field; ours stays in our database)."""
    resp = await client.get(f"{settings.RR_API_BASE}/cancel_trip_for_non_placement", headers=_hdr(token),
                            params={"trip_id": rr_trip_id})
    return resp.status_code == 200, rr_message(resp)
