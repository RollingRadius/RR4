"""
RR Sync API
Proxy endpoints for RR city/material resolution and sync status queries.
All endpoints require authentication — RR details are never exposed to the client.
"""

import json
import logging
import re
import string
import secrets
import unicodedata
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx
import mimetypes

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db, SessionLocal
from app.dependencies import get_current_user
from app.models import UserOrganization
from app.models.company import Organization
from app.models.trip import Trip
from app.models.trip_booking_event import PROVIDER_EDITED
from app.models.role import Role
from app.models.user import User
from app.services.rr_org_token_service import get_org_rr_token
from app.services.trip_document_service import drop_unlinked_loading_slips, save_loading_slip
from app.services.upload_storage import describe_upload, write_disk_copy
from app.services.rr_sync_service import (RR_DEFAULT_VEHICLE_PROVIDER, _json_header, _read_upload,
                                          fetch_owner_identities, fetch_owner_primary_bank, find_vehicle_owner, owner_doc_items, owner_item_pending,
                                          pull_owner_documents)
from app.services.driver_link_service import link_driver_to_trip
from app.services.stage1_document_service import clear_driver_documents
from app.services import rr_booking_service as bs
from app.services import rr_change_marks, rr_current_papers, rr_follow_service, rr_parcel_details, rr_pull_service
from app.utils.phone import normalize_phone

logger = logging.getLogger(__name__)
router = APIRouter()


def _prefix_regex(q: str) -> str:
    """Case-insensitive "starts with" pattern for an RR Mongo `$regex` search.

    RR's API only takes Mongo filters, so typeahead searches are written as a
    regex. The user's text is escaped so characters like ( [ * . + are matched
    literally: unescaped, "(" broke the search with an RR error and a crafted
    pattern could make RR's database work hard (security audit V-12).
    """
    return f"^{re.escape(q)}"


def _clean_city_query(q: str) -> str:
    """City search text: letters in any language (with vowel signs), spaces, "-" and "." only, max 50.
    The app blocks other characters while typing; this also covers old APKs and the silent city
    lookup from a picked address suggestion."""
    kept = "".join(c for c in q if unicodedata.category(c)[0] in "LM" or c in " .-")
    return kept.strip()[:50]


def _clean_rc_query(q: str) -> str:
    """Vehicle RC search text: capitals A-Z and digits only, max 12 (e.g. UP78AB1234)."""
    return "".join(c for c in q.upper() if "A" <= c <= "Z" or "0" <= c <= "9")[:12]


def _rc_prefix_regex(rc: str) -> str:
    """RR does not enforce one RC format, so stored numbers may hold spaces or dashes
    ("UP 78 AB 1234", "UP-78-AB-1234"). Allow an optional space/dash between characters so
    "UP78AB" still finds them. `rc` is already cleaned to A-Z0-9, so nothing needs escaping."""
    return "^" + r"[\s\-]*".join(rc)

# Only LP owners and RR-ops workers may authenticate to RR / drive sync. LP-workers
# (and drivers/transporters) can submit stage data locally but must never obtain or
# use an RR session — enforced here, not just hidden in the Flutter UI.
_RR_SESSION_ROLES = ('logistic_partner', 'lp_rr_operations', 'super_admin')


def _extract_phone(phone) -> str:
    """
    RR's `phone` field is a nested {"country_phone_code", "number"} dict on
    users, not a flat string (same shape encountered when investigating
    driver-profile sync) — plain strings can still show up on some embedded
    records though, so handle both rather than assuming one shape.
    """
    if isinstance(phone, dict):
        return phone.get("number") or ""
    if isinstance(phone, str):
        return phone
    return ""


def _require_rr_session_role(current_user: User, db: Session) -> None:
    from app.models import UserOrganization
    from app.models.role import Role

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    role = db.query(Role).filter(Role.id == user_org.role_id).first()
    role_key = role.role_key if role else ''
    if role_key not in _RR_SESSION_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Only Logistic Partner owners or RR Ops workers can sign in to / sync with RR",
        )



def _refuse_locked_trip(trip, trip_level: bool) -> None:
    """Nothing is sent to RR for a cancelled trip; while no truck is booked (booking cancelled) only trip-level data
    (loading slip, parcel details) may go - never driver / truck / owner data (md/RR_BOOKING_CANCEL_RULES.md)."""
    if trip.status == "cancelled":
        raise HTTPException(status_code=423, detail="This trip is cancelled - nothing is sent to RR")
    if not trip_level and trip.booking_status == "booking_cancelled":
        raise HTTPException(status_code=423, detail="The truck booking was cancelled - book another truck first")

async def _resolve_org_rr_token(rr_token: str, db: Session, current_user: User) -> str:
    """
    Read-only proxies accept an explicit rr_token from the client, but fall back to
    the org's stored RR session so any active org member can use them without having
    personally logged into RR (same org-token pattern as complete-trip/sync/reassign-driver).
    Raises 409 (never a silent unauthenticated RR call) if neither is available, so the
    frontend's runRrAction can uniformly catch it and prompt an RR login.
    """
    if rr_token:
        return rr_token
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org or not user_org.organization:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    return token


# ── City proxy ────────────────────────────────────────────────────────────────

@router.get("/cities", summary="Resolve city name to RR ObjectId")
async def get_rr_cities(
    q: str = Query(..., min_length=2, description="City name prefix to search"),
    _: User = Depends(get_current_user),
):
    """
    Proxy to RR /cities endpoint.
    Returns a list of {_id, name} matches for the given prefix.
    Used silently when the user picks a LocationIQ autocomplete result.
    """
    import json
    q = _clean_city_query(q)
    if len(q) < 2:
        return {"items": []}
    where = json.dumps({"name": {"$regex": _prefix_regex(q), "$options": "i"}})
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/cities",
                params={"where": where, "max_results": 10},
            )
            resp.raise_for_status()
            data = resp.json()
            items = data.get("_items", [])
            return {
                "items": [
                    {"rr_city_id": c["_id"], "name": c.get("name", "")}
                    for c in items
                ]
            }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"RR city proxy error: {exc}")
        return {"items": []}   # non-fatal — trip still syncs without city link


@router.get("/states", summary="Search RR states by name (Add Vehicle travel locations)")
async def get_rr_states(
    q: str = Query(..., min_length=2, description="State name prefix to search"),
    _: User = Depends(get_current_user),
):
    """Proxy to RR /states - {rr_state_id, name} matches for the prefix (RR web's Add Vehicle state picker)."""
    q = _clean_city_query(q)
    if len(q) < 2:
        return {"items": []}
    where = json.dumps({"name": {"$regex": _prefix_regex(q), "$options": "i"}})
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
            resp = await client.get(f"{settings.RR_API_BASE}/states", params={"where": where, "max_results": 10})
            resp.raise_for_status()
            return {"items": [{"rr_state_id": c["_id"], "name": c.get("name", "")} for c in resp.json().get("_items", [])]}
    except Exception as exc:
        logger.error(f"RR state proxy error: {exc}")
        return {"items": []}


# ── Materials proxy ───────────────────────────────────────────────────────────

@router.get("/materials", summary="Search RR material types")
async def get_materials(
    q: str = Query("", description="Material name prefix to search"),
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxy to RR GET /material_types endpoint.
    Returns a list of {rr_material_id, name} matches for the given prefix.
    rr_token required on RR 3.6 (prod) where material_types is not public —
    falls back to the org's shared RR session (same pattern as the other
    RR-token proxies below) so it works without a personal RR login.
    """
    import json
    params: dict = {"max_results": 20}
    if q:
        params["where"] = json.dumps({"name": {"$regex": _prefix_regex(q), "$options": "i"}})
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/material_types",
                params=params,
                headers=headers,
            )
            resp.raise_for_status()
            items = resp.json().get("_items", [])
            return {
                "items": [
                    {"rr_material_id": m["_id"], "name": m.get("name", "")}
                    for m in items
                ]
            }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"RR material_types proxy error: {exc}")
        return {"items": []}


# ── Enum proxy ────────────────────────────────────────────────────────────────

@router.get("/enums", summary="Proxy RR get_enum — QuantityUnit, VehicleBodyTypes, etc.")
async def get_enum(
    name: str = Query(..., description="Enum name e.g. QuantityUnit or VehicleBodyTypes"),
    _: User = Depends(get_current_user),
):
    """
    Proxies GET /get_enum?enum_name=<name> (public endpoint on RR, no auth required).
    Returns {values: ["TONNES", "KILOGRAMS", ...]} for the requested enum.
    """
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/get_enum",
                params={"enum_name": name},
            )
            resp.raise_for_status()
            data = resp.json()
            # get_enum returns {"_status": "Ok", "_items": ["TONNES", ...]}
            values = data.get("_items", [])
            return {"values": values if isinstance(values, list) else []}
    except Exception as exc:
        logger.error(f"RR get_enum proxy error ({name}): {exc}")
        return {"values": []}


# ── Sync status ───────────────────────────────────────────────────────────────

@router.get("/sync/status/{trip_id}", summary="Get RR sync status for a trip")
def get_sync_status(
    trip_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Returns the current RR sync state for a given RR4 trip."""
    from app.models import UserOrganization

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    return {
        "trip_id":        str(trip.id),
        "trip_number":    trip.trip_number,
        "rr_sync_status": trip.rr_sync_status,
        "rr_sync_error":  trip.rr_sync_error,
        "rr_trip_id":     trip.rr_trip_id,
        "rr_trip_number": trip.rr_trip_number,
        "rr_parcel_id":   trip.rr_parcel_id,
        "rr_synced_at":   trip.rr_synced_at.isoformat() if trip.rr_synced_at else None,
    }


# ── RR Authentication proxy ───────────────────────────────────────────────────

class RrAuthRequest(BaseModel):
    username: str
    password: str


@router.post("/auth/login", summary="Authenticate with RR and obtain an access token")
async def rr_auth_login(
    body: RrAuthRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Proxy to RR GET /persons/authenticate (Basic Auth).
    Returns a short-lived RR access token for use in the sync endpoint.
    RR credentials are never stored — they are used once to obtain a token.
    """
    if not settings.RR_SYNC_ENABLED:
        raise HTTPException(status_code=503, detail="RR sync is disabled on this server")

    _require_rr_session_role(current_user, db)

    # RR requires full phone with country code (e.g. 918905393266).
    # Auto-prepend India country code if a bare 10-digit number is supplied.
    rr_username = body.username.strip()
    if rr_username.isdigit() and len(rr_username) == 10:
        rr_username = "91" + rr_username

    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/persons/authenticate",
                auth=(rr_username, body.password),
            )
    except Exception as exc:
        logger.error(f"RR auth proxy error: {exc}")
        raise HTTPException(status_code=503, detail="Could not reach RR server")

    if resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Invalid RR credentials")

    data = resp.json()
    token = data.get("access_token") or data.get("token")
    if not token:
        logger.error(f"RR auth response missing token: {resp.text[:200]}")
        raise HTTPException(status_code=500, detail="RR auth response missing token")
    refresh_token = data.get("refresh_token")

    user_record   = data.get("user_record") or {}
    rr_user_id    = str(user_record.get("_id",     "")) if user_record else ""
    company_raw   = user_record.get("current_company") if user_record else None
    # current_company may be a plain ObjectId string or an embedded dict
    if isinstance(company_raw, dict):
        rr_company_id = str(company_raw.get("_id", ""))
    elif company_raw:
        rr_company_id = str(company_raw)
    else:
        rr_company_id = ""

    # Auto-populate on first RR login (never overwrite once set).
    needs_commit = False
    if rr_user_id and not current_user.rr_company_id:
        current_user.rr_company_id = rr_user_id
        needs_commit = True

    from app.models import UserOrganization
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if rr_company_id and user_org and user_org.organization and not user_org.organization.rr_company_id:
        user_org.organization.rr_company_id = rr_company_id
        needs_commit = True
    if needs_commit:
        db.commit()

    # Persist this session on the org so background stage-sync tasks can reuse it
    # (LP or RR-ops signing in is what unblocks any pending/auth_required stage syncs).
    if user_org and user_org.organization and refresh_token:
        from app.services.rr_org_token_service import store_org_rr_session
        store_org_rr_session(
            user_org.organization, db, token, refresh_token, current_user.id
        )

    return {"token": token, "rr_user_id": rr_user_id}


@router.get("/connection-status", summary="Check the org's RR session status")
async def rr_connection_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Powers the Connected/Disconnected badge on LP/RR-ops dashboards.
    Any active org member may call this (read-only) — not restricted to
    LP/RR-ops, same reasoning as get_prefill.

    Actually attempts a live token refresh (via get_org_rr_token, the exact
    path every real sync/prefill call already goes through) instead of
    trusting our own locally-stored 30-day expiry alone — that alone can't
    detect the RR-side account being deactivated or having its password
    changed on RR's own end, which RR would reject immediately regardless of
    where our own timer sits. get_org_rr_token's own ~15-min access-token
    cache naturally rate-limits how often this actually reaches RR, so
    repeated badge loads stay cheap.
    """
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token, is_rr_session_expiring_soon

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    org = user_org.organization
    connected = await get_org_rr_token(org, db) is not None
    return {
        "connected": connected,
        "expires_at": org.rr_session_expires_at.isoformat() if org.rr_session_expires_at else None,
        "expiring_soon": connected and is_rr_session_expiring_soon(org),
    }


@router.post("/disconnect", summary="Explicitly end the org's RR session")
async def rr_disconnect(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """LP/RR-ops only — the 'Disconnect' button. Clears the org's stored RR
    session; the next action requiring RR will prompt a fresh login."""
    from app.models import UserOrganization

    _require_rr_session_role(current_user, db)

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    org = user_org.organization
    org.rr_access_token = None
    org.rr_refresh_token = None
    org.rr_token_expires_at = None
    org.rr_session_expires_at = None
    org.rr_expiry_notified_at = None
    db.commit()

    return {"success": True, "connected": False}


# ── Manual sync trigger ───────────────────────────────────────────────────────

class RrSyncRequest(BaseModel):
    rr_token: str | None = None


@router.post("/sync/trip/{trip_id}", summary="Manually trigger RR sync for a trip")
async def trigger_sync(
    trip_id: str,
    body: RrSyncRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Manually trigger sync of a trip to RR (runs as background task).
    Uses the caller's rr_token if supplied, else falls back to the org's stored RR session.
    """
    from app.services import rr_sync_service
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    if trip.status == "cancelled":
        raise HTTPException(status_code=423, detail="This trip is cancelled - nothing is synced")
    if trip.booking_status == "booking_cancelled":
        raise HTTPException(status_code=423, detail="The truck booking was cancelled - book another truck first")

    # Reset failed status so sync will retry
    if trip.rr_sync_status == "failed":
        trip.rr_sync_status = "not_synced"
        trip.rr_sync_error = None
        db.commit()

    background_tasks.add_task(rr_sync_service.sync_all_to_rr, trip_id, token)

    return {
        "message": "Sync triggered — check status in a few seconds",
        "trip_id": str(trip.id),
        "trip_number": trip.trip_number,
    }


class RrSyncRetryRequest(BaseModel):
    rr_token: str | None = None
    rr_refresh_token: str | None = None


TRIP_CANCELLED_NO_SYNC = "Trip cancelled - nothing is synced to RR web"
TRIP_NOT_IN_RR_NO_SYNC = "Trip creation failed on RR web - nothing is synced"


@router.post("/sync/retry/{trip_id}", summary="Sync all completed stages of a trip to RR")
async def retry_stage_sync(
    trip_id: str,
    body: RrSyncRetryRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    LP/RR-ops calls this (via the trip's "Sync to RR" action) to push every
    stage submitted so far. Stages no longer auto-sync as they're submitted —
    this is the single sync trigger, so it attempts every stage up to
    current_stage regardless of prior status (not just previously-failed ones).
    If a fresh RR token is supplied, it's persisted onto the org first.
    """
    from app.models import UserOrganization

    _require_rr_session_role(current_user, db)

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    if body.rr_token and body.rr_refresh_token:
        from app.services.rr_org_token_service import store_org_rr_session
        store_org_rr_session(
            user_org.organization, db, body.rr_token, body.rr_refresh_token, current_user.id
        )

    # Fail fast, synchronously, if the org genuinely has no usable RR session
    # — otherwise this would silently queue background tasks that all fail
    # the same way, with no clear signal back to the caller to prompt a login.
    from app.services.rr_org_token_service import get_org_rr_token
    if not await get_org_rr_token(user_org.organization, db):
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    # Nothing is synced for a cancelled trip, or for a trip RR never created (its creation failed): Stage 1 papers
    # used to go to the driver / truck / owner records anyway (user, 2026-11-25). Every role is stopped here.
    if trip.status == "cancelled":
        raise HTTPException(status_code=423, detail=TRIP_CANCELLED_NO_SYNC)
    if not trip.rr_trip_id:
        raise HTTPException(status_code=423, detail=TRIP_NOT_IN_RR_NO_SYNC)

    # First take what RR web changed on this trip (cancel / re-book / driver change + the papers), on EVERY stage -
    # Sync is available from Stage 0 for LP / RR-ops (user, 2026-11-25), so a re-book or a new driver made on RR web
    # reaches us even before any stage is filled, and a booking cancelled here but re-booked on RR web comes back.
    rr_web_changes = [kind for _, kind in await rr_follow_service.follow_org_trips(db, user_org.organization, [trip])]
    db.refresh(trip)

    if trip.status == "cancelled":                       # cancelled on RR web just now (the follow above)
        raise HTTPException(status_code=423, detail=TRIP_CANCELLED_NO_SYNC)
    if rr_change_marks.parcel_pending(trip):             # + New Trip could not send them (RR was down)
        await _send_new_trip_parcel_fields(trip, await get_org_rr_token(user_org.organization, db), db)
    if trip.booking_status == "booking_cancelled":
        raise HTTPException(status_code=423, detail="The truck booking was cancelled - book another truck first")

    from app.services.rr_sync_service import sync_stage
    stages_to_sync = [s for s in (1, 2, 3, 4, 5) if s <= (trip.current_stage or 0)]
    for stage in stages_to_sync:
        background_tasks.add_task(sync_stage, str(trip.id), stage)

    return {
        "message": f"Syncing {len(stages_to_sync)} stage(s) to RR" if stages_to_sync
                   else "Up to date with RR web — no stage to send yet",
        "trip_id": str(trip.id),
        "synced_stages": stages_to_sync,
        "rr_web_changes": rr_web_changes,
    }


@router.get("/identity-status/{trip_id}", summary="Check driver/vehicle doc sync status against RR")
async def get_identity_status(
    trip_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    For the trip's driver + vehicle, reports each of the 8 tracked Stage 1 doc
    types: whether WE have pushed it (ours_synced, from local tracking columns)
    and whether RR already has ANY entry for that id_name (rr_has_entry) — which
    may be a different document than ours, since our auto-sync skips pushing
    when RR already has an entry rather than silently overwriting it. Use
    /identity-override to explicitly replace RR's copy with ours after preview.
    """
    from app.models import UserOrganization
    from app.models.vehicle import Vehicle
    from app.models.driver import Driver
    from app.services.rr_sync_service import driver_doc_items, vehicle_doc_items
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    token = await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    vehicle = db.query(Vehicle).filter(Vehicle.id == trip.vehicle_id).first() if trip.vehicle_id else None
    driver  = db.query(Driver).filter(Driver.id == trip.driver_id).first()   if trip.driver_id  else None

    # Prefer the local Driver/Vehicle row; fall back to the RR-picker id with
    # the trip itself as the cache entity when no local row exists — same
    # resolution as _sync_stage1_docs, so status shown here matches what a
    # sync/retry would actually do.
    driver_entity, driver_rr_id = (
        (driver, driver.rr_user_id) if driver and driver.rr_user_id
        else (trip, trip.rr_driver_id) if trip.rr_driver_id
        else (None, None)
    )
    vehicle_entity, vehicle_rr_id = (
        (vehicle, vehicle.rr_vehicle_id) if vehicle and vehicle.rr_vehicle_id
        else (trip, trip.rr_vehicle_id) if trip.rr_vehicle_id
        else (None, None)
    )

    results = []
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
        auth_hdr = {"Authorization": f"Bearer {token}"}

        if driver_entity is not None:
            rr_entries: dict = {}
            try:
                resp = await client.get(f"{settings.RR_API_BASE}/users/{driver_rr_id}", headers=auth_hdr)
                if resp.status_code == 200:
                    for entry in (resp.json().get("identities") or []):
                        name = entry.get("id_name")
                        photos = entry.get("photos") or []
                        if name and photos:
                            rr_entries[name] = str(photos[0].get("photo"))
            except Exception:
                pass
            for item in driver_doc_items(trip):
                results.append({
                    "entity_type": "driver",
                    "id_name": item["id_name"],
                    "ours_synced": bool(getattr(driver_entity, item["front_attr"])),
                    "rr_has_entry": item["id_name"] in rr_entries,
                    "rr_file_id": rr_entries.get(item["id_name"]),
                })

        if vehicle_entity is not None:
            rr_entries: dict = {}
            try:
                resp = await client.get(f"{settings.RR_API_BASE}/vehicles/{vehicle_rr_id}", headers=auth_hdr)
                if resp.status_code == 200:
                    for entry in (resp.json().get("identities") or []):
                        name = entry.get("id_name")
                        photos = entry.get("photos") or []
                        if name and photos:
                            rr_entries[name] = str(photos[0].get("photo"))
            except Exception:
                pass
            for item in vehicle_doc_items(trip):
                results.append({
                    "entity_type": "vehicle",
                    "id_name": item["id_name"],
                    "ours_synced": bool(getattr(vehicle_entity, item["front_attr"])),
                    "rr_has_entry": item["id_name"] in rr_entries,
                    "rr_file_id": rr_entries.get(item["id_name"]),
                })

        # The truck owner's PAN / tax declaration, read where RR keeps them: the owner of the trip's booking.
        owner = await find_vehicle_owner(trip, client, token)
        if owner is not None:
            current = await fetch_owner_identities(owner, client, token)
            rr_entries = {}
            for entry in (current[0] if current else []):
                photos = [p for p in (entry.get("photos") or []) if p.get("photo")]
                if entry.get("id_name") and photos:
                    rr_entries[entry["id_name"]] = str(photos[0].get("photo"))
            synced = trip.rr_synced_doc_urls or {}
            for item in owner_doc_items(trip, owner[0]):
                results.append({
                    "entity_type": "owner",
                    "owner_kind": owner[0],
                    "id_name": item["id_name"],
                    "ours_synced": bool(item["front_url"])
                                   and not any(owner_item_pending(item, synced).values()),
                    "rr_has_entry": item["id_name"] in rr_entries,
                    "rr_file_id": rr_entries.get(item["id_name"]),
                })
            # The cheque lives on the owner's primary bank record (banking_details.account_identity)
            _readable, bank = await fetch_owner_primary_bank(owner, client, token)
            cheque = str(bank.get("account_identity")) if bank and bank.get("account_identity") else None
            results.append({
                "entity_type": "owner",
                "owner_kind": owner[0],
                "id_name": "Cancelled Cheque",
                "ours_synced": bool(trip.s1_cancelled_cheque)
                               and synced.get("Owner Cheque::front") == trip.s1_cancelled_cheque,
                "rr_has_entry": cheque is not None,
                "rr_file_id": cheque,
            })

    return {"items": results}


def _photo_file_ids(photos: list) -> dict:
    """Split an RR identities[]-style photos array into {front,back}_file_id."""
    front = back = None
    for p in (photos or []):
        side = p.get("side")
        photo_id = p.get("photo")
        if side == "Front" and photo_id:
            front = str(photo_id)
        elif side == "Back" and photo_id:
            back = str(photo_id)
    return {"front_file_id": front, "back_file_id": back}


@router.get("/prefill", summary="Pre-fill existing driver/vehicle docs from RR")
async def get_prefill(
    driver_rr_id: str = Query(None, description="RR driver user _id to pre-fill from"),
    vehicle_rr_id: str = Query(None, description="RR vehicle _id to pre-fill from"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Pull whatever RR already has for a previously-hired driver/vehicle so
    Stage 1 doesn't need re-entry — mirrors RR web's own getUserRecord/
    getVehicleRecord + get*Identities pre-fill (driver-documents.component.ts,
    booked-vehicle-documents.component.ts).

    Driver name/phone/identities come from RR's `get_user_record_by_id`
    (not a plain `GET /users/{id}`) — that endpoint is the one RR web itself
    uses, precisely because standard `GET /users/{id}` 404s for a non-owner
    session (RR's `auth_field` restricted-resource mechanism); the custom
    route has no such restriction.

    Vehicle identities/insurance/crew come from a plain `GET /vehicles/{id}`
    — vehicles aren't subject to the same per-item ownership restriction.

    Photo values returned are RR file ids (ObjectIds), not URLs — resolve
    them for display via the existing GET /file-preview/{rr_file_id} proxy.
    """
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    # Deliberately NOT gated to LP/RR-ops (unlike RR write-actions elsewhere
    # in this file) — this is read-only and uses the org's already-stored
    # RR token, never FE's own credentials (FE has none). The whole point of
    # pre-fill is to save FE from re-entering docs, so restricting it to
    # LP/RR-ops would defeat its purpose. Any active org member may call it.
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    if not driver_rr_id and not vehicle_rr_id:
        raise HTTPException(status_code=400, detail="Provide driver_rr_id and/or vehicle_rr_id")

    token = await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    result: dict = {"driver": None, "vehicle": None}

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
        auth_hdr = {"Authorization": f"Bearer {token}"}

        if driver_rr_id:
            try:
                resp = await client.get(
                    f"{settings.RR_API_BASE}/get_user_record_by_id",
                    params={"record_id": driver_rr_id},
                    headers=auth_hdr,
                )
            except Exception:
                resp = None
            if resp is not None and resp.status_code == 200:
                data = resp.json()
                dl = aadhaar = None
                for entry in (data.get("identities") or []):
                    if entry.get("id_name") == "Driving Licence":
                        dl = {"number": entry.get("number"), **_photo_file_ids(entry.get("photos"))}
                    elif entry.get("id_name") == "Aadhaar Card":
                        aadhaar = {"number": entry.get("number"), **_photo_file_ids(entry.get("photos"))}
                result["driver"] = {
                    "name": data.get("name"),
                    "phone": (data.get("phone") or {}).get("number"),
                    "dl": dl,
                    "aadhaar": aadhaar,
                }

        if vehicle_rr_id:
            try:
                resp = await client.get(f"{settings.RR_API_BASE}/vehicles/{vehicle_rr_id}", headers=auth_hdr)
            except Exception:
                resp = None
            if resp is not None and resp.status_code == 200:
                data = resp.json()
                id_map = {
                    "Registration Certificate": "rc",
                    "PUC Certificate": "puc",
                    "Fitness Certificate": "fitness",
                    "Permit": "permit",
                }
                docs: dict = {}
                for entry in (data.get("identities") or []):
                    key = id_map.get(entry.get("id_name"))
                    if key:
                        docs[key] = {"number": entry.get("number"), **_photo_file_ids(entry.get("photos"))}
                insurance = data.get("insurance") or {}
                insurance_ids = _photo_file_ids(insurance.get("photos"))
                crew = [
                    {"worker": str(c.get("worker")), "position": c.get("position")}
                    for c in (data.get("crew") or []) if c.get("worker")
                ]
                result["vehicle"] = {
                    "rc": docs.get("rc"),
                    "puc": docs.get("puc"),
                    "fitness": docs.get("fitness"),
                    "permit": docs.get("permit"),
                    "insurance": {
                        "policy_number": insurance.get("policy_number"),
                        "front_file_id": insurance_ids.get("front_file_id"),
                    },
                    "crew": crew,
                }

    return result


@router.get("/file-preview/{rr_file_id}", summary="Proxy an RR file's content for preview")
async def get_rr_file_preview(
    rr_file_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxies GET {RR_API_BASE}/files/{id} using the org's RR session and decodes
    Eve's base64 media response into raw bytes, so the Flutter app can just do
    Image.network(...) against this URL with no RR auth handling of its own.
    """
    import base64
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    # Same reasoning as get_prefill above: read-only, org-token-based, and
    # this is the proxy pre-fill's photo previews depend on — restricting it
    # to LP/RR-ops would silently break photo pre-fill for FE for no
    # security benefit (no RR credentials of FE's own are ever used/exposed).
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    token = await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/files/{rr_file_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not reach RR server: {exc}")

    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR /files returned {resp.status_code}")

    data = resp.json()
    # RR's GridFS-backed /files/{id} nests the actual content one level
    # deeper than it looks: `file` is itself a dict — {"file": "<base64>",
    # "content_type": ..., "filename": ..., ...} — not a plain base64 string.
    # Confirmed against live RR test data (consistent across every file
    # sampled); the fallback below just guards against a bare-string shape
    # in case some RR path ever returns one directly.
    file_obj = data.get("file")
    if isinstance(file_obj, dict):
        file_b64 = file_obj.get("file")
        content_type = file_obj.get("content_type") or "application/octet-stream"
    else:
        file_b64 = file_obj
        content_type = data.get("content_type") or "application/octet-stream"

    if not file_b64:
        raise HTTPException(status_code=502, detail="RR /files response missing file content")

    try:
        file_bytes = base64.b64decode(file_b64)
    except Exception:
        raise HTTPException(status_code=502, detail="RR /files content could not be decoded")

    return Response(content=file_bytes, media_type=content_type)


class RrIdentityOverrideRequest(BaseModel):
    trip_id: str
    entity_type: str   # "driver" | "vehicle" | "owner" (the truck owner of the booking)
    id_name: str


@router.post("/identity-override", summary="Force-replace an RR driver/vehicle doc with ours")
async def override_identity(
    body: RrIdentityOverrideRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Deliberate human action (LP/RR-ops, after previewing what RR already has via
    /identity-status + /file-preview): removes RR's existing identities[] entry
    for this id_name and replaces it with our copy. Auto-sync never does this on
    its own — _push_identities always skips on conflict to avoid silently
    clobbering RR's data.
    """
    from app.models import UserOrganization
    from app.models.vehicle import Vehicle
    from app.models.driver import Driver
    from app.services.rr_sync_service import driver_doc_items, vehicle_doc_items, _override_identity
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)

    if body.entity_type not in ("driver", "vehicle", "owner"):
        raise HTTPException(status_code=400, detail="entity_type must be 'driver', 'vehicle' or 'owner'")

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == body.trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    _refuse_locked_trip(trip, trip_level=False)

    token = await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    if body.entity_type == "owner":
        # Replace RR's copy of the truck owner's document with ours: forget that this trip sent it, then send it
        # to the owner of the booking (merged into his current documents, never wiping the others).
        from app.services.rr_sync_service import _push_owner_cheque, _push_owner_documents
        keys = {"PAN": "Owner PAN", "PAN Card": "Owner PAN", "Tax Declaration Slip": "Owner Tax Declaration",
                "Cancelled Cheque": "Owner Cheque"}
        if body.id_name not in keys:
            raise HTTPException(status_code=400, detail=f"Unknown id_name: {body.id_name}")
        trip.rr_synced_doc_urls = {k: v for k, v in (trip.rr_synced_doc_urls or {}).items()
                                   if k != f"{keys[body.id_name]}::front"}
        push = _push_owner_cheque if body.id_name == "Cancelled Cheque" else _push_owner_documents
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            ok, err = await push(trip, client, token, db)
        if not ok:
            raise HTTPException(status_code=502, detail=err)
        db.commit()
        return {"success": True, "id_name": body.id_name}

    if body.entity_type == "driver":
        local_driver = db.query(Driver).filter(Driver.id == trip.driver_id).first() if trip.driver_id else None
        if local_driver and local_driver.rr_user_id:
            entity, rr_id = local_driver, local_driver.rr_user_id
        elif trip.rr_driver_id:
            entity, rr_id = trip, trip.rr_driver_id
        else:
            raise HTTPException(status_code=422, detail="Driver not found in RR")
        entity_collection = "users"
        items = {i["id_name"]: i for i in driver_doc_items(trip)}
    else:
        local_vehicle = db.query(Vehicle).filter(Vehicle.id == trip.vehicle_id).first() if trip.vehicle_id else None
        if local_vehicle and local_vehicle.rr_vehicle_id:
            entity, rr_id = local_vehicle, local_vehicle.rr_vehicle_id
        elif trip.rr_vehicle_id:
            entity, rr_id = trip, trip.rr_vehicle_id
        else:
            raise HTTPException(status_code=422, detail="Vehicle not found in RR")
        entity_collection = "vehicles"
        items = {i["id_name"]: i for i in vehicle_doc_items(trip)}

    item = items.get(body.id_name)
    if not item:
        raise HTTPException(status_code=400, detail=f"Unknown id_name: {body.id_name}")

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
        ok, err = await _override_identity(entity, entity_collection, rr_id, item, client, token, db)

    if not ok:
        raise HTTPException(status_code=502, detail=err)
    db.commit()

    return {"success": True, "id_name": body.id_name}


def _extract_gstin(obj: dict) -> str:
    """Extract GSTIN from an RR identities array (id_name == 'GST')."""
    for identity in (obj.get("identities") or []):
        if isinstance(identity, dict) and identity.get("id_name") == "GST":
            return identity.get("number", "") or ""
    return ""


# ── Preferred partners proxy ──────────────────────────────────────────────────

@router.get("/preferred-partners", summary="Get LP's preferred partners from RR")
async def get_preferred_partners(
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxies GET /preferred_partners?where={"user_company":"<lp_rr_company_id>"}&embedded={...}
    Used to populate the consignor/consignee partner pickers in the FulfillSheet and CreateTripScreen.
    """
    import json
    from app.models import UserOrganization
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    lp_rr_company_id = user_org.organization.rr_company_id if user_org.organization else None
    if not lp_rr_company_id:
        return {"partners": []}

    params = {
        "where": json.dumps({"user_company": lp_rr_company_id}),
        "embedded": json.dumps({
            "user_preferred_partner": 1,
            "user_preferred_partner.postal_addresses.city": 1,
            "company_preferred_partner": 1,
        }),
        "max_results": 100,
    }
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/preferred_partners",
            params=params,
            headers=headers,
        )
        if resp.status_code != 200:
            logger.error(f"RR preferred-partners returned {resp.status_code}: {resp.text[:200]}")
            raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
        items = resp.json().get("_items", [])
        partners = []
        for item in items:
            user_p = item.get("user_preferred_partner")
            comp_p = item.get("company_preferred_partner")
            if isinstance(user_p, dict) and user_p.get("_id"):
                raw_addrs = user_p.get("postal_addresses") or []
                addresses = []
                for addr in (raw_addrs if isinstance(raw_addrs, list) else []):
                    city = addr.get("city") if isinstance(addr.get("city"), dict) else {}
                    addresses.append({
                        "address_line_1": addr.get("address_line_1", ""),
                        "address_line_2": addr.get("address_line_2", ""),
                        "pin":            addr.get("pin", ""),
                        "no_entry_zone":  bool(addr.get("no_entry_zone", False)),
                        "city_id":        city.get("_id", ""),
                        "city_name":      city.get("name", ""),
                    })
                partners.append({
                    "partner_id":       item["_id"],
                    "rr_user_id":       user_p["_id"],
                    "name":             user_p.get("name") or user_p.get("full_name", ""),
                    "phone":            user_p.get("phone", ""),
                    "postal_addresses": addresses,
                    "gstin":            _extract_gstin(user_p),
                    "type":             "user",
                })
            elif isinstance(comp_p, dict) and comp_p.get("_id"):
                partners.append({
                    "partner_id":       item["_id"],
                    "rr_company_id":    comp_p["_id"],
                    "name":             comp_p.get("name", ""),
                    "phone":            "",
                    "postal_addresses": [],
                    "gstin":            _extract_gstin(comp_p),
                    "type":             "company",
                })
        return {"partners": partners}


# ── Company workers proxy ─────────────────────────────────────────────────────

@router.get("/company-workers", summary="Get LP's workers from RR")
async def get_company_workers(
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxies GET /get_company_workers?company_id=<lp_rr_company_id>
    Used to populate the RR Ops worker dropdown.
    Returns {rr_user_id, name, phone, position} per worker.
    """
    from app.models import UserOrganization
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    lp_rr_company_id = user_org.organization.rr_company_id if user_org.organization else None
    if not lp_rr_company_id:
        return {"workers": []}

    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/get_company_workers",
            params={"company_id": lp_rr_company_id},
            headers=headers,
        )
        if resp.status_code != 200:
            logger.error(f"RR company-workers returned {resp.status_code}: {resp.text[:200]}")
            raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
        data = resp.json()
        raw = data if isinstance(data, list) else data.get("workers", [])
        # Enrich with local DB UUID so the fulfill endpoint can use it
        from app.models.user import User as UserModel
        workers = []
        for w in raw:
            rr_uid = str(w.get("user_id", ""))
            if not rr_uid:
                continue
            local_user = db.query(UserModel).filter(
                UserModel.rr_company_id == rr_uid
            ).first()
            workers.append({
                "rr_user_id":    rr_uid,
                "local_user_id": str(local_user.id) if local_user else None,
                "name":          w.get("name", ""),
                "phone":         w.get("phone", ""),
                "position":      w.get("position", ""),
            })
        return {"workers": workers}


# ── Partner companies proxy ───────────────────────────────────────────────────

@router.get("/partner-companies", summary="Get RR companies linked to a preferred partner user")
async def get_partner_companies(
    user_id: str = Query(..., description="RR user ObjectId of the preferred partner"),
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxies GET /get_user_companies?user_id=<id>
    Called after the LP selects a preferred partner — returns the companies that partner belongs to.
    LP then picks one as the consignor/consignee company (rr_company_id).
    """
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/get_user_companies",
            params={"user_id": user_id},
            headers=headers,
        )
        if resp.status_code != 200:
            logger.error(f"RR partner-companies returned {resp.status_code}: {resp.text[:200]}")
            raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
        items = resp.json().get("_items", [])
        return {
            "companies": [
                {
                    "rr_company_id": c.get("_id", ""),
                    "name":          c.get("name", ""),
                    "gstin":         _extract_gstin(c),
                }
                for c in items
                if c.get("_id")
            ]
        }


# ── Operation locations proxy ─────────────────────────────────────────────────

@router.get("/operation-locations", summary="Get company's operation locations from RR")
async def get_operation_locations(
    company_id: str = Query(..., description="RR company ObjectId"),
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxies GET /operation_locations?embedded={"city":1,"state":1}&where={"company":"<id>"}
    Called when a company-type partner is selected or a company is chosen from the dropdown,
    to populate the consignor/consignee address selector.
    """
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/operation_locations",
            params={
                "where":    json.dumps({"company": company_id}),
                "embedded": json.dumps({"city": 1, "state": 1}),
            },
            headers=headers,
        )
        if resp.status_code != 200:
            logger.error(f"RR operation-locations returned {resp.status_code}: {resp.text[:200]}")
            raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
        items = resp.json().get("_items", [])
        locations = []
        for loc in items:
            city = loc.get("city") if isinstance(loc.get("city"), dict) else {}
            locations.append({
                "address_line_1": loc.get("address_line_1", ""),
                "address_line_2": loc.get("address_line_2", ""),
                "pin":            loc.get("pin", ""),
                "no_entry_zone":  bool(loc.get("no_entry_zone", False)),
                "city_id":        city.get("_id", ""),
                "city_name":      city.get("name", ""),
            })
        return {"locations": locations}


# ── Vehicle-provider helpers ──────────────────────────────────────────────────

def _extract_vehicle_entry(v: dict, source: str) -> dict | None:
    """
    Build a normalised vehicle dict from a /vehicles or /market_vehicles item.
    For market_vehicles the actual vehicle doc is embedded in v["vehicle_id"].
    Also extracts the driver from crew (position == "Driver") if crew is embedded.
    """
    if source == "market_vehicles":
        actual = v.get("vehicle_id") if isinstance(v.get("vehicle_id"), dict) else {}
        if not actual.get("_id"):
            return None
        rr_id      = str(actual["_id"])
        identities = actual.get("identities") or []
        body_type  = actual.get("body_type", "")
        crew       = actual.get("crew") or []
        engine     = actual.get("engine") or {}
    else:
        if not v.get("_id"):
            return None
        rr_id      = str(v["_id"])
        identities = v.get("identities") or []
        body_type  = v.get("body_type", "")
        crew       = v.get("crew") or []
        engine     = v.get("engine") or {}

    number = next(
        (i.get("number", "") for i in identities if isinstance(i, dict) and i.get("number")),
        ""
    )
    model_name = (engine.get("model") or {}).get("name") or "" if isinstance(engine, dict) else ""

    # Extract driver from crew
    driver_id   = ""
    driver_name = ""
    for member in crew:
        if not isinstance(member, dict):
            continue
        if member.get("position") == "Driver":
            worker = member.get("worker")
            if isinstance(worker, dict):          # embedded user document
                driver_id   = str(worker.get("_id") or "")
                driver_name = worker.get("name") or ""
            elif worker:                           # raw ObjectId string
                driver_id = str(worker)
            break

    # The truck's REAL owner (also for a hired truck): RR's booking rules go by it (rr_booking_service.truck_owner)
    doc = actual if source == "market_vehicles" else v
    owner_company, owner_user = doc.get("created_by_company"), doc.get("created_by")
    owner_company = owner_company.get("_id") if isinstance(owner_company, dict) else owner_company
    owner_user = owner_user.get("_id") if isinstance(owner_user, dict) else owner_user
    return {
        "rr_vehicle_id": rr_id,
        "number":        number,
        "model_name":    model_name,
        "body_type":     body_type,
        "source":        source,
        "driver_id":     driver_id,
        "driver_name":   driver_name,
        "owner_company_id": str(owner_company) if owner_company else None,
        "owner_user_id":    None if owner_company else (str(owner_user) if owner_user else None),
    }


@router.get("/vehicle-provider-user", summary="Look up a vehicle provider (transporter) by phone in RR")
async def get_vehicle_provider_user(
    phone: str = Query(..., description="Phone number of the transporter"),
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Proxies GET /users/get_user_by_phone → returns {"_items": [{...}]}.
    Returns {user_id, name} so the frontend can load companies + vehicles.
    """
    raw = phone.strip().lstrip("+")
    phone_10 = raw[-10:] if len(raw) >= 10 else raw
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/users/get_user_by_phone",
            params={"phone_number": phone_10, "username": phone_10},
            headers=headers,
        )
    if resp.status_code not in (200,):
        raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
    # Response shape: {"_items": [{_id, name, phone, ...}]}
    items = resp.json().get("_items", [])
    if not items:
        raise HTTPException(status_code=404, detail="No RR user found for this phone number")
    user = items[0]
    return {
        "user_id": str(user.get("_id") or ""),
        "name":    user.get("name") or "",
    }


@router.get("/user-vehicles", summary="Get vehicles directly owned by an RR user (no company)")
async def get_user_vehicles(
    user_id: str  = Query(..., description="RR user ObjectId"),
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Combines:
    - GET /vehicles?where={"$and":[{"created_by":"<id>","$or":[...no company...]}]}  (owned fleet)
    - GET /market_vehicles?where={"$and":[{"third_party_user_id":"<id>"},{"status":"Approved"},…]}
    Returns a deduplicated vehicle list.
    """
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    vehicles: list[dict] = []

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        # ── Owned fleet vehicles ──────────────────────────────────────────────
        try:
            resp = await client.get(
                f"{settings.RR_API_BASE}/vehicles",
                params={
                    "where": json.dumps({"$and": [
                        {
                            "created_by": user_id,
                            "$or": [
                                {"created_by_company": {"$eq": None}},
                                {"created_by_company": {"$exists": False}},
                            ],
                        }
                    ]}),
                    "embedded":   json.dumps({"engine.model": 1, "created_by": 1, "crew.worker": 1}),
                    "sort":       json.dumps([("_created", -1)]),
                    "max_results": 300000,
                },
                headers=headers,
            )
            if resp.status_code == 200:
                for v in resp.json().get("_items", []):
                    entry = _extract_vehicle_entry(v, "vehicles")
                    if entry:
                        vehicles.append(entry)
        except Exception as exc:
            logger.warning(f"[user-vehicles] /vehicles failed: {exc}")

        # ── Market vehicles (third-party, approved) ───────────────────────────
        try:
            resp = await client.get(
                f"{settings.RR_API_BASE}/market_vehicles",
                params={
                    "where": json.dumps({"$and": [
                        {"third_party_user_id": user_id},
                        {"status": "Approved"},
                        {"approved_start_date": {"$exists": True, "$ne": None}},
                        {"approved_end_date":   {"$exists": True, "$ne": None}},
                        {"$or": [
                            {"third_party_company_id": {"$eq": None}},
                            {"third_party_company_id": {"$exists": False}},
                        ]},
                    ]}),
                    "embedded":   json.dumps({"vehicle_id": 1, "vehicle_id.engine.model": 1,
                                              "vehicle_id.crew.worker": 1,
                                              "third_party_user_id": 1}),
                    "max_results": 300000,
                },
                headers=headers,
            )
            if resp.status_code == 200:
                for v in resp.json().get("_items", []):
                    entry = _extract_vehicle_entry(v, "market_vehicles")
                    if entry:
                        vehicles.append(entry)
        except Exception as exc:
            logger.warning(f"[user-vehicles] /market_vehicles failed: {exc}")

    # deduplicate by rr_vehicle_id
    seen: set[str] = set()
    unique = []
    for v in vehicles:
        if v["rr_vehicle_id"] not in seen:
            seen.add(v["rr_vehicle_id"])
            unique.append(v)
    return {"vehicles": unique}


@router.get("/company-vehicles", summary="Get vehicles linked to an RR company")
async def get_company_vehicles(
    company_id: str = Query(..., description="RR company ObjectId"),
    rr_token: str   = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Combines:
    - GET /vehicles?where={"$and":[{"created_by_company":"<id>"}]}  (owned fleet)
    - GET /market_vehicles?where={"$and":[{"third_party_company_id":"<id>"},{"status":"Approved"},…]}
    Returns a deduplicated vehicle list.
    """
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    vehicles: list[dict] = []

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        # ── Owned fleet vehicles ──────────────────────────────────────────────
        try:
            resp = await client.get(
                f"{settings.RR_API_BASE}/vehicles",
                params={
                    "where":      json.dumps({"$and": [{"created_by_company": company_id}]}),
                    "embedded":   json.dumps({"engine.model": 1, "travel_locations.city": 1,
                                              "travel_locations.state": 1, "created_by": 1,
                                              "crew.worker": 1}),
                    "sort":       json.dumps([("_created", -1)]),
                    "max_results": 300000,
                },
                headers=headers,
            )
            if resp.status_code == 200:
                for v in resp.json().get("_items", []):
                    entry = _extract_vehicle_entry(v, "vehicles")
                    if entry:
                        vehicles.append(entry)
        except Exception as exc:
            logger.warning(f"[company-vehicles] /vehicles failed: {exc}")

        # ── Market vehicles (third-party, approved) ───────────────────────────
        try:
            resp = await client.get(
                f"{settings.RR_API_BASE}/market_vehicles",
                params={
                    "where": json.dumps({"$and": [
                        {"third_party_company_id": company_id},
                        {"status": "Approved"},
                        {"approved_start_date": {"$exists": True, "$ne": None}},
                        {"approved_end_date":   {"$exists": True, "$ne": None}},
                    ]}),
                    "embedded":   json.dumps({"vehicle_id": 1, "vehicle_id.engine.model": 1,
                                              "vehicle_id.crew.worker": 1,
                                              "third_party_company_id": 1}),
                    "max_results": 300000,
                },
                headers=headers,
            )
            if resp.status_code == 200:
                for v in resp.json().get("_items", []):
                    entry = _extract_vehicle_entry(v, "market_vehicles")
                    if entry:
                        vehicles.append(entry)
        except Exception as exc:
            logger.warning(f"[company-vehicles] /market_vehicles failed: {exc}")

    # deduplicate by rr_vehicle_id
    seen: set[str] = set()
    unique = []
    for v in vehicles:
        if v["rr_vehicle_id"] not in seen:
            seen.add(v["rr_vehicle_id"])
            unique.append(v)
    return {"vehicles": unique}


# ── Sync readiness list ───────────────────────────────────────────────────────

def _check_trip_readiness(trip: Trip, db: Session) -> dict:
    """
    Check whether a trip has all required RR IDs for sync.
    Returns {ready: bool, missing: [field_names]}.

    If the trip already has rr_parcel_id, it is already in RR — skip ID checks
    entirely (create_trip was already called successfully). Only trips not yet
    in RR need the full pre-flight check.
    """
    # Trip already created in RR — just needs more data pushed, always ready.
    if trip.rr_parcel_id:
        return {"ready": True, "missing": []}

    # Must match the pre-flight in rr_sync_service.sync_all_to_rr exactly (6 fields).
    # lp_org.rr_company_id, vehicle, and driver are no longer required for sync.
    missing = []

    # Consignor: prefer direct field, fall back to load owner org lookup
    consignor_ok = bool(trip.consignor_rr_company_id)
    if not consignor_ok and trip.load_owner_org_id:
        lo_org = db.query(Organization).filter(Organization.id == trip.load_owner_org_id).first()
        consignor_ok = bool(lo_org and lo_org.rr_company_id)
    if not consignor_ok:
        missing.append("consignor_rr_company_id")

    if not trip.origin_rr_city_id:
        missing.append("origin_rr_city_id")
    if not trip.destination_rr_city_id:
        missing.append("destination_rr_city_id")
    if not trip.material_rr_id:
        missing.append("material_rr_id")
    if not trip.weight_value:
        missing.append("weight_value")
    if not trip.weight_unit:
        missing.append("weight_unit")

    return {"ready": len(missing) == 0, "missing": missing}


def _last_completed_stage(trip: Trip) -> str:
    if trip.s5_completed_at:
        return "S5"
    if trip.s3_completed_at:
        return "S3"
    if trip.s2_verified_at or trip.s2_loading_slip_url:
        return "S2"
    return "S1"


@router.get("/sync/ready", summary="List trips ready or pending sync")
def get_sync_ready(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Returns two lists:
    - ready: trips that have all required RR IDs and are not yet fully synced
    - missing_data: trips that are missing some RR IDs
    Excludes only pod_synced trips (fully complete).
    loading_slip_synced and bilty_synced are included because S3/S5 may still need pushing.
    """
    from app.models import UserOrganization

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    # All ongoing trips in LP's org that aren't fully synced
    syncable_statuses = ("not_synced", "failed", "trip_created", "loading_slip_synced", "bilty_synced")
    trips = (
        db.query(Trip)
        .filter(
            Trip.organization_id == user_org.organization_id,
            Trip.rr_sync_status.in_(syncable_statuses),
        )
        .order_by(Trip.created_at.desc())
        .limit(100)
        .all()
    )

    ready = []
    missing_data = []

    for trip in trips:
        check = _check_trip_readiness(trip, db)
        entry = {
            "trip_id":        str(trip.id),
            "trip_number":    trip.trip_number,
            "origin":         trip.origin or "",
            "destination":    trip.destination or "",
            "rr_sync_status": trip.rr_sync_status,
            "rr_sync_error":  trip.rr_sync_error,
            "last_stage":     _last_completed_stage(trip),
        }
        if check["ready"]:
            ready.append(entry)
        else:
            missing_data.append({**entry, "missing": check["missing"]})

    return {
        "ready":        ready,
        "missing_data": missing_data,
        "ready_count":  len(ready),
    }


def _not_in_future(v, message: str):
    """pydantic helper: a datetime that is not later than now (naive = UTC)."""
    if v is not None:
        if (v if v.tzinfo else v.replace(tzinfo=timezone.utc)) > datetime.now(timezone.utc):
            raise ValueError(message)
    return v


def _rr_utc_str(dt) -> str:
    """A datetime as RR stores it (UTC digits, RR's "%Y-%m-%dT%H:%M:%S")."""
    return bs.rr_datetime(dt)


# ── Complete Trip (calls POST /create_trip on RR) ────────────────────────────

_RR_DEFAULT_VEHICLE_PROVIDER = RR_DEFAULT_VEHICLE_PROVIDER  # Rolling Radius LP company (one source: rr_sync_service)

_RR_UNITS = {"TONNES", "KILOGRAMS", "LITRES", "BOX", "CUBIC METERS"}
_UNIT_MAP  = {"TONS": "TONNES", "KG": "KILOGRAMS", "QUINTAL": "TONNES"}


class RrCompleteTripRequest(BaseModel):
    # Optional — falls back to the org's own auto-refreshing RR session
    # (get_org_rr_token) when not supplied, same as /sync/retry already does.
    # Kept for backward compatibility with any caller still supplying one.
    rr_token: str | None = None


async def _collect_owner(trip, token: str, db, *, user, role_key: str, org_id) -> None:
    """Collect the truck owner company's PAN, tax declaration and cheque from RR web into our database (+ New Trip /
    Confirm Booking), only those we do not store for him yet (pull_owner_documents). Best-effort: never raises."""
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            await pull_owner_documents(db, trip, client, token, user=user, role_key=role_key, org_id=org_id)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception(f"[Collect Owner] could not collect the truck owner's documents for {trip.trip_number}")


async def _do_create_trip_in_rr(trip, rr_token: str, db, *, user=None, role_key: str | None = None,
                                org_id=None) -> dict:
    """
    Core POST /create_trip logic. Auto-resolves vehicle/driver/provider IDs,
    calls RR, saves results back to trip.
    Raises ValueError for missing required fields, RuntimeError for RR API errors.
    """
    from datetime import datetime as _dt
    from app.models.user import User as UserModel
    from app.models.vehicle import Vehicle
    from app.models.driver import Driver

    auth_hdr = {"Authorization": f"Bearer {rr_token}"}

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:

        # ── Resolve vehicle RR ID ─────────────────────────────────────────────
        rr_vehicle_id = None
        rr_vehicle_company_id = None  # company_id from RR vehicle (overrides transporter phone lookup)

        # Path A: directly selected via picker (already resolved — no lookup needed)
        if trip.rr_vehicle_id:
            rr_vehicle_id = trip.rr_vehicle_id
            # vehicle_provider_id comes from transporter_rr_company_id set during selection

        # Path B: fleet vehicle linked to trip
        elif trip.vehicle_id:
            vehicle = db.query(Vehicle).filter(Vehicle.id == trip.vehicle_id).first()
            if vehicle:
                rr_vehicle_id = vehicle.rr_vehicle_id
                if not rr_vehicle_id and vehicle.vehicle_number:
                    try:
                        resp = await client.get(
                            f"{settings.RR_API_BASE}/vehicles",
                            params={"where": json.dumps({"identities.number": vehicle.vehicle_number}), "max_results": 1},
                            headers=auth_hdr,
                        )
                        if resp.status_code == 200:
                            items = resp.json().get("_items", [])
                            if items:
                                rr_vehicle_id = str(items[0]["_id"])
                                rr_vehicle_company_id = str(items[0].get("company_id") or "")
                                vehicle.rr_vehicle_id = rr_vehicle_id
                                db.flush()
                                logger.info(f"[Create Trip] Resolved rr_vehicle_id={rr_vehicle_id} for {vehicle.vehicle_number}")
                    except Exception as exc:
                        logger.warning(f"[Create Trip] Vehicle lookup failed: {exc}")

        # Path C: manually entered vehicle number (no fleet link) — lookup by reg number
        if not rr_vehicle_id and trip.vehicle_number:
            try:
                resp = await client.get(
                    f"{settings.RR_API_BASE}/vehicles",
                    params={"where": json.dumps({"identities.number": trip.vehicle_number}), "max_results": 1},
                    headers=auth_hdr,
                )
                if resp.status_code == 200:
                    items = resp.json().get("_items", [])
                    if items:
                        rr_vehicle_id = str(items[0]["_id"])
                        rr_vehicle_company_id = str(items[0].get("company_id") or "")
                        logger.info(f"[Create Trip] Resolved rr_vehicle_id={rr_vehicle_id} for manual number {trip.vehicle_number}")
            except Exception as exc:
                logger.warning(f"[Create Trip] Manual vehicle lookup failed: {exc}")

        if not rr_vehicle_id:
            raise ValueError("No vehicle resolved — select a vehicle via the provider picker or link a fleet vehicle")

        # ── Resolve driver RR user ID ─────────────────────────────────────────
        rr_driver_id = None

        # Path A: directly selected via picker (already resolved)
        if trip.rr_driver_id:
            rr_driver_id = trip.rr_driver_id

        # Path B: fleet driver linked
        elif trip.driver_id:
            driver = db.query(Driver).filter(Driver.id == trip.driver_id).first()
            if driver:
                rr_driver_id = driver.rr_user_id
                if not rr_driver_id and driver.phone:
                    phone_10 = normalize_phone(driver.phone)
                    if phone_10:
                        try:
                            resp = await client.get(
                                f"{settings.RR_API_BASE}/users",
                                params={"where": json.dumps({"phone.number": int(phone_10)}), "max_results": 1},
                                headers=auth_hdr,
                            )
                            if resp.status_code == 200:
                                items = resp.json().get("_items", [])
                                if items:
                                    rr_driver_id = str(items[0]["_id"])
                                    driver.rr_user_id = rr_driver_id
                                    db.flush()
                                    logger.info(f"[Create Trip] Resolved rr_driver_id={rr_driver_id} for phone {phone_10}")
                        except Exception as exc:
                            logger.warning(f"[Create Trip] Driver lookup failed: {exc}")

        # ── Resolve vehicle_provider_id (prefer vehicle's own company_id) ───────
        # vehicle lookup already gave us the company — use it first
        vehicle_provider_id = rr_vehicle_company_id or trip.transporter_rr_company_id
        if trip.transporter_rr_user_id and not trip.transporter_rr_company_id:
            # the truck owner is a person with no company: RR's create_trip takes his user id as the provider and
            # books with participant_user_id (as RR web) - never the truck record's own company (user, 2026-11-24)
            vehicle_provider_id = trip.transporter_rr_user_id
        if not vehicle_provider_id and trip.transporter_user_id:
            transporter = db.query(UserModel).filter(UserModel.id == trip.transporter_user_id).first()
            if transporter and transporter.phone:
                phone_10 = normalize_phone(transporter.phone)
                if phone_10:
                    try:
                        # Step 1: get RR user_id by phone (response: {"_items": [{_id, name, ...}]})
                        r1 = await client.get(
                            f"{settings.RR_API_BASE}/users/get_user_by_phone",
                            params={"phone_number": phone_10, "username": phone_10},
                            headers=auth_hdr,
                        )
                        rr_user_id = None
                        if r1.status_code == 200:
                            items = r1.json().get("_items", [])
                            if items:
                                rr_user_id = str(items[0].get("_id") or "")
                        # Step 2: get companies for that user
                        if rr_user_id:
                            r2 = await client.get(
                                f"{settings.RR_API_BASE}/get_user_companies",
                                params={"user_id": rr_user_id},
                                headers=auth_hdr,
                            )
                            if r2.status_code == 200:
                                companies = r2.json().get("_items", [])
                                if companies:
                                    company_id = str(companies[0].get("_id") or "")
                                    if company_id:
                                        vehicle_provider_id = company_id
                                        trip.transporter_rr_company_id = vehicle_provider_id
                                        db.flush()
                                        logger.info(f"[Create Trip] Resolved vehicle_provider_id={vehicle_provider_id} for transporter phone {phone_10}")
                    except Exception as exc:
                        logger.warning(f"[Create Trip] Transporter company lookup failed: {exc}")
        vehicle_provider_id = vehicle_provider_id or _RR_DEFAULT_VEHICLE_PROVIDER

    # ── Pre-flight checks ─────────────────────────────────────────────────────
    missing = []
    if not trip.consignor_rr_company_id:           missing.append("consignor_rr_company_id")
    if not trip.origin_rr_city_id:                 missing.append("origin_rr_city_id")
    if not trip.destination_rr_city_id:            missing.append("destination_rr_city_id")
    if not trip.material_rr_id:                    missing.append("material_rr_id")
    if not trip.weight_value:                      missing.append("weight_value")
    if not trip.weight_unit:                       missing.append("weight_unit")
    if not trip.invoice_value:                     missing.append("invoice_value")
    if not trip.expected_freight or float(trip.expected_freight) <= 0:
        missing.append("expected_freight (freight amount must be > 0)")
    if not trip.booking_amount or float(trip.booking_amount) <= 0:
        missing.append("booking_amount (LP offline bid price must be > 0)")
    if not (trip.rr_vehicle_id or trip.vehicle_id or trip.vehicle_number): missing.append("vehicle (select via provider picker)")
    if not rr_driver_id: missing.append("driver (no driver linked to selected vehicle — ensure vehicle has a driver assigned in RR)")
    if missing:
        raise ValueError(f"Missing required fields: {', '.join(missing)}")

    # ── Map weight unit to RR enum ────────────────────────────────────────────
    raw_unit = (trip.weight_unit or "").strip().upper()
    rr_weight_unit = raw_unit if raw_unit in _RR_UNITS else _UNIT_MAP.get(raw_unit, "TONNES")

    # ── Build create_trip payload ─────────────────────────────────────────────
    payload: dict = {
        "consignor_company_id":       trip.consignor_rr_company_id,
        "vehicle_provider_id":        vehicle_provider_id,
        "pickup_city":                trip.origin_rr_city_id,
        "unload_city":                trip.destination_rr_city_id,
        "material":                   trip.material_rr_id,
        "weight":                     float(trip.weight_value),
        "weight_unit":                rr_weight_unit,
        "freight_amount":             float(trip.expected_freight or 0),
        "invoice_value":              float(trip.invoice_value),
        "booking_amount":             float(trip.booking_amount or 0),
        "loading_amount":             0,
        "unloading_amount":           0,
        "advance_amount":             0,
        "diesel_charges":             0,
        # RR's trip-level back date: the date the user picked on + New Trip (user 2026-12-01), else the creation time
        "back_entry_date":            _rr_utc_str(trip.rr_back_entry_date or trip.created_at),
        "force_create":               True,
        "data_entry":                 True,
        "consignor_address_1":        trip.pickup_address_line1 or None,
        "consignor_address_pin_code": int(trip.pickup_pin) if trip.pickup_pin and trip.pickup_pin.isdigit() else None,
        "consignee_address_1":        trip.unload_address_line1 or None,
        "consignee_address_pin_code": int(trip.unload_pin) if trip.unload_pin and trip.unload_pin.isdigit() else None,
    }
    if trip.consignee_rr_company_id: payload["consignee_company_id"] = trip.consignee_rr_company_id
    if rr_vehicle_id:                payload["vehicle_id"]           = rr_vehicle_id
    if rr_driver_id:                 payload["driver_id"]            = rr_driver_id

    # ── Call RR POST /create_trip ─────────────────────────────────────────────
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=60) as client:
            resp = await client.post(
                f"{settings.RR_API_BASE}/create_trip",
                json=payload,
                headers={"Authorization": f"Bearer {rr_token}", "Content-Type": "application/json"},
            )
    except Exception as exc:
        raise RuntimeError(f"Could not reach RR server: {exc}")

    if resp.status_code not in (200, 201):
        raise RuntimeError(f"RR create_trip failed ({resp.status_code}): {resp.text[:300]}")

    data          = resp.json()
    rr_trip_id    = data.get("trip_id")
    rr_parcel_id  = data.get("parcel_id")
    rr_booking_id = str(data.get("booking_id")) if data.get("booking_id") else None

    if not rr_trip_id:
        raise RuntimeError(f"RR create_trip missing trip_id: {resp.text[:200]}")

    # ── Fetch trip_number + parcel etag from RR ───────────────────────────────
    rr_trip_number = None
    rr_parcel_etag = None
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
        try:
            tr = await client.get(
                f"{settings.RR_API_BASE}/trips/{rr_trip_id}",
                headers={"Authorization": f"Bearer {rr_token}"},
            )
            if tr.status_code == 200:
                rr_trip_number = tr.json().get("trip_number")
        except Exception:
            pass
        if rr_parcel_id:
            try:
                pr = await client.get(
                    f"{settings.RR_API_BASE}/parcels/{rr_parcel_id}",
                    headers={"Authorization": f"Bearer {rr_token}"},
                )
                if pr.status_code == 200:
                    rr_parcel_etag = pr.json().get("_etag")
            except Exception:
                pass

    # ── Guard: ensure no other trip already owns this rr_trip_id ─────────────
    existing = db.query(Trip).filter(
        Trip.rr_trip_id == rr_trip_id,
        Trip.id != trip.id,
    ).first()
    if existing:
        raise RuntimeError(
            f"rr_trip_id {rr_trip_id} is already linked to trip "
            f"{existing.trip_number} — possible RR deduplication collision"
        )

    # ── Save back to trip ─────────────────────────────────────────────────────
    trip.rr_trip_id     = rr_trip_id
    trip.rr_trip_created_at = trip.rr_trip_created_at or _dt.now(__import__('datetime').timezone.utc)
    trip.rr_trip_number = rr_trip_number
    trip.rr_parcel_id   = rr_parcel_id
    trip.rr_parcel_etag = rr_parcel_etag
    trip.rr_booking_id  = rr_booking_id
    trip.rr_sync_status = "trip_created"
    trip.rr_sync_error  = None
    trip.rr_synced_at   = _dt.utcnow()
    # waiting until sent below: a background look at the new trip must not take RR's values over them meanwhile
    rr_change_marks.set_parcel_pending(trip, bool(_new_trip_parcel_updates(trip)))
    db.commit()
    await _send_new_trip_parcel_fields(trip, rr_token, db)

    # Best-effort local driver link (phone match) — never blocks trip-creation
    # success. Covers both the first-attempt path and the Stage-0 retry path
    # (complete_trip_in_rr also calls this function). No driver row is made and
    # nothing is downloaded from RR for him (driver collection dropped, 2026-11-17):
    # the trip is linked only to a driver who already has a local record.
    if rr_driver_id:
        try:
            await link_driver_to_trip(trip, rr_driver_id, rr_token, db)
        except Exception:
            logger.exception(f"[Create Trip] driver phone-link failed for {trip.trip_number}")
    # The truck owner company's PAN, tax slip and cheque are still collected (F8; owner, not driver).
    if user is not None:
        await _collect_owner(trip, rr_token, db, user=user, role_key=role_key, org_id=org_id)

    logger.info(
        f"[Create Trip] {trip.trip_number} -> rr_trip_id={rr_trip_id}, "
        f"rr_trip_number={rr_trip_number}, parcel_id={rr_parcel_id}, booking_id={rr_booking_id}"
    )
    return {
        "rr_trip_id":     rr_trip_id,
        "rr_trip_number": rr_trip_number,
        "rr_parcel_id":   rr_parcel_id,
        "rr_booking_id":  rr_booking_id,
    }


@router.post("/complete-trip/{trip_id}", summary="Push trip to RR via POST /create_trip")
async def complete_trip_in_rr(
    trip_id: str,
    body: RrCompleteTripRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Calls _do_create_trip_in_rr after auth + ownership checks."""
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    _refuse_locked_trip(trip, trip_level=False)
    if trip.rr_trip_id:
        raise HTTPException(status_code=409, detail="Trip already exists in RR")

    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    try:
        result = await _do_create_trip_in_rr(
            trip, token, db, user=current_user, org_id=user_org.organization_id,
            role_key=db.query(Role.role_key).filter(Role.id == user_org.role_id).scalar())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        trip.rr_sync_status = "failed"
        trip.rr_sync_error  = str(exc)[:500]
        db.commit()
        raise HTTPException(status_code=503, detail=str(exc))

    return {
        "success":       True,
        "trip_number":   trip.trip_number,
        "rr_trip_id":    result["rr_trip_id"],
        "rr_parcel_id":  result["rr_parcel_id"],
        "rr_booking_id": result["rr_booking_id"],
    }


# ── Edit trip (RR web: Manage → Parcels step → edit pencil) ───────────────────

# RR web greys that pencil out from Enroute onward, but RR's server enforces
# nothing, so RR4 must. "Original POD…" and "Trip Cancelled" are added here:
# RR web's own list omits them, yet both are equally past editing.
_RR_EDIT_LOCKED_STAGES = {
    "Enroute",
    "Unloading",
    "Clear POD Balance",
    "Original POD with invoice submitted to consignor",
    "POD Invoice Clearance",
    "Trip Completed",
    "Trip Cancelled",
}

_EDIT_PIN_RE = re.compile(r"^[1-9][0-9]{5}$")

# Fields that may never be blanked — RR4's own create flow requires them too.
_EDIT_REQUIRED = {
    "consignor_rr_company_id": "Consignor company",
    "consignor_name":          "Consignor name",
    "origin_rr_city_id":       "Pickup city",
    "origin":                  "Pickup city",
    "destination_rr_city_id":  "Unload city",
    "destination":             "Unload city",
    "material_rr_id":          "Material",
    "load_item":               "Material",
    "weight_value":            "Weight",
    "weight_unit":             "Weight unit",
    "invoice_value":           "Total cost",
}


class RrEditTripRequest(BaseModel):
    """Only the fields the user actually changed — anything left out is untouched."""
    consignor_rr_company_id: str | None = None
    consignor_name:  str | None = Field(None, max_length=100)
    consignor_gstin: str | None = Field(None, max_length=15)
    consignee_rr_company_id: str | None = None
    consignee_name:  str | None = Field(None, max_length=100)
    consignee_gstin: str | None = Field(None, max_length=15)

    origin:                 str | None = None
    origin_rr_city_id:      str | None = None
    pickup_address_line1:   str | None = Field(None, max_length=200)
    pickup_address_line2:   str | None = Field(None, max_length=200)
    pickup_pin:             str | None = None
    pickup_no_entry_zone:   bool | None = None

    destination:            str | None = None
    destination_rr_city_id: str | None = None
    unload_address_line1:   str | None = Field(None, max_length=200)
    unload_address_line2:   str | None = Field(None, max_length=200)
    unload_pin:             str | None = None
    unload_no_entry_zone:   bool | None = None
    depot_code:             str | None = Field(None, max_length=50)

    load_item:          str | None = None
    material_rr_id:     str | None = None
    weight_value:       float | None = Field(None, ge=0.1, le=999999.99)
    weight_unit:        str | None = None
    invoice_value:      float | None = Field(None, gt=0, le=999999999)
    parcel_description: str | None = Field(None, max_length=100)
    part_load:          bool | None = None


def _normalize_edit_updates(raw: dict, snap: dict) -> dict:
    """Clean the changed fields and enforce RR's rules. Raises HTTP 422 with a user-readable reason."""
    updates = {}
    for key, value in raw.items():
        if isinstance(value, str):
            value = value.strip() or None
        updates[key] = value

    for key, label in _EDIT_REQUIRED.items():
        if key in updates and updates[key] is None:
            raise HTTPException(status_code=422, detail=f"{label} is required")

    for id_key, name_key, label in (
        ("origin_rr_city_id", "origin", "Pickup city"),
        ("destination_rr_city_id", "destination", "Unload city"),
        ("material_rr_id", "load_item", "Material"),
    ):
        if (id_key in updates) != (name_key in updates):
            raise HTTPException(status_code=422, detail=f"{label} must be picked from the list")

    for key in ("pickup_pin", "unload_pin"):
        if updates.get(key) is not None and not _EDIT_PIN_RE.match(updates[key]):
            raise HTTPException(status_code=422, detail="Pin code must be 6 digits")

    if updates.get("depot_code"):
        updates["depot_code"] = updates["depot_code"].upper()

    if "part_load" in updates:
        updates["part_load"] = bool(updates["part_load"])

    # RR's schema ties quantity_unit to quantity, so the two always travel together.
    if "weight_value" in updates or "weight_unit" in updates:
        raw_unit = (updates.get("weight_unit") or snap.get("weight_unit") or "").upper()
        unit = raw_unit if raw_unit in _RR_UNITS else _UNIT_MAP.get(raw_unit)
        if not unit:
            raise HTTPException(status_code=422, detail="Unsupported weight unit")
        value = updates.get("weight_value", snap.get("weight_value"))
        if value is None:
            raise HTTPException(status_code=422, detail="Weight is required")
        # Rounded to RR4's column precision so RR and RR4 hold the identical number.
        updates["weight_value"] = round(float(value), 3)
        updates["weight_unit"] = unit

    if "invoice_value" in updates:
        updates["invoice_value"] = round(float(updates["invoice_value"]), 2)
        if updates["invoice_value"] <= 0:
            raise HTTPException(status_code=422, detail="Total cost must be greater than 0")

    if "consignor_gstin" in updates or "consignee_gstin" in updates:
        consignor = (updates["consignor_gstin"] if "consignor_gstin" in updates else snap.get("consignor_gstin")) or ""
        consignee = (updates["consignee_gstin"] if "consignee_gstin" in updates else snap.get("consignee_gstin")) or ""
        if consignor and consignee and consignor.upper() == consignee.upper() and consignor.upper() != "URP":
            raise HTTPException(status_code=422, detail="Consignor and Consignee GSTIN should not be the same")

    return updates


def _build_rr_parcel_patch(updates: dict, parcel: dict) -> dict:
    """
    Translate the changed fields into RR's parcel document. RR replaces nested
    objects (sender/receiver/addresses) wholesale on PATCH, so each one is
    merged onto RR's *current* copy — never sent as a bare partial, which would
    wipe fields RR4 doesn't manage (e.g. sender_person set from RR web).
    """
    patch: dict = {}
    if "material_rr_id" in updates:
        patch["material_type"] = updates["material_rr_id"]
    if "weight_value" in updates:
        patch["quantity"] = updates["weight_value"]
        patch["quantity_unit"] = updates["weight_unit"]
    if "invoice_value" in updates:
        patch["cost"] = updates["invoice_value"]
    if "parcel_description" in updates:
        patch["description"] = updates["parcel_description"]
    if "part_load" in updates:
        patch["part_load"] = updates["part_load"]
    if "depot_code" in updates:
        patch["depot_code"] = updates["depot_code"]

    def merged(section: str, mapping: dict) -> dict | None:
        changed = {rr_key: updates[local_key] for local_key, rr_key in mapping.items() if local_key in updates}
        if not changed:
            return None
        if changed.get("pin") is not None:
            changed["pin"] = int(changed["pin"])
        return {**(parcel.get(section) or {}), **changed}

    sections = {
        "pickup_postal_address": {
            "origin_rr_city_id": "city", "pickup_address_line1": "address_line_1",
            "pickup_address_line2": "address_line_2", "pickup_pin": "pin",
            "pickup_no_entry_zone": "no_entry_zone",
        },
        "unload_postal_address": {
            "destination_rr_city_id": "city", "unload_address_line1": "address_line_1",
            "unload_address_line2": "address_line_2", "unload_pin": "pin",
            "unload_no_entry_zone": "no_entry_zone",
        },
        "sender": {
            "consignor_rr_company_id": "sender_company", "consignor_name": "name", "consignor_gstin": "gstin",
        },
        "receiver": {
            "consignee_rr_company_id": "receiver_company", "consignee_name": "name", "consignee_gstin": "gstin",
        },
    }
    for section, mapping in sections.items():
        section_patch = merged(section, mapping)
        if section_patch is not None:
            patch[section] = section_patch
    return patch


def _new_trip_parcel_updates(trip) -> dict:
    """The filled + New Trip fields that RR's create_trip has no input for (only RR web's own parcel save takes them)."""
    updates = {key: getattr(trip, key) for key in (
        "parcel_description", "part_load", "depot_code", "pickup_address_line2", "pickup_no_entry_zone",
        "unload_address_line2", "unload_no_entry_zone", "consignor_name", "consignor_gstin", "consignee_name",
        "consignee_gstin") if getattr(trip, key)}
    if updates.get("depot_code"):
        updates["depot_code"] = updates["depot_code"].upper()          # as the edit pencil
    for key in ("consignor_gstin", "consignee_gstin"):
        if len(updates.get(key) or "") > 15:                           # RR's limit; it would refuse all the others too
            del updates[key]
    return updates


async def _send_new_trip_parcel_fields(trip, token: str, db) -> None:
    """Right after create_trip: put those fields on the new RR parcel, as the edit pencil does. The trip already exists
    in RR, so this never raises: what could not be sent stays marked and goes with the next Sync."""
    updates = _new_trip_parcel_updates(trip)
    sent = not updates
    if updates and trip.rr_parcel_id and token:
        try:
            async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
                parcel = await _rr_get_json(client, f"parcels/{trip.rr_parcel_id}", token)
                patch = {k: v for k, v in _build_rr_parcel_patch(updates, parcel).items() if parcel.get(k) != v}
                sent = not patch
                if patch:
                    resp = await client.patch(
                        f"{settings.RR_API_BASE}/parcels/{trip.rr_parcel_id}",
                        json=patch,
                        headers={**_json_header(token), "If-Match": parcel.get("_etag", "")},
                    )
                    sent = resp.status_code in (200, 201)
                    if sent:
                        trip.rr_parcel_etag = resp.json().get("_etag") or trip.rr_parcel_etag
                    else:
                        logger.warning(f"[Create Trip] {trip.trip_number}: RR did not take {sorted(patch)} "
                                       f"({resp.status_code}): {_rr_error_text(resp)}")
        except Exception as exc:
            sent = False
            logger.warning(f"[Create Trip] {trip.trip_number}: parcel fields not sent yet: {getattr(exc, 'detail', exc)}")
    if sent == rr_change_marks.parcel_pending(trip):                   # the mark has to change
        rr_change_marks.set_parcel_pending(trip, not sent)
    if sent and updates:
        rr_parcel_details.mark_sent(trip, updates)
    db.commit()


async def _rr_get_json(client: httpx.AsyncClient, path: str, token: str) -> dict:
    try:
        resp = await client.get(
            f"{settings.RR_API_BASE}/{path}",
            headers={"Authorization": f"Bearer {token}"},
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR: {str(exc)[:200]}")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR could not be read ({resp.status_code})")
    return resp.json()


def _rr_error_text(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:300]
    if not isinstance(body, dict):
        return resp.text[:300]
    reason = body.get("_issues") or (body.get("_error") or {}).get("message") or body.get("statusText") or body
    return (reason if isinstance(reason, str) else json.dumps(reason))[:300]


def _rr_issue_leaves(issues, path="") -> list[tuple[str, str]]:
    """RR / Eve `_issues` flattened to (field path, message) pairs."""
    if isinstance(issues, dict):
        return [x for k, v in issues.items() for x in _rr_issue_leaves(v, f"{path}.{k}" if path else str(k))]
    if isinstance(issues, list):
        return [x for v in issues for x in _rr_issue_leaves(v, path)]
    return [(path, str(issues))]


def _rr_refusal(resp: httpx.Response, action: str) -> HTTPException:
    """RR's refusal in words a user can act on (2026-11-21: RR's raw JSON was shown, e.g. for a duplicate phone).
    RR server errors -> 502; RR's own refusals -> 422 with RR's sentence (409 stays reserved for 'RR login required')."""
    if resp.status_code >= 500:
        return HTTPException(status_code=502, detail=f"RR server had an error while {action} - try again later.")
    try:
        body = resp.json()
    except ValueError:
        body = None
    issues = body.get("_issues") if isinstance(body, dict) else None
    texts = []
    for path, msg in _rr_issue_leaves(issues) if issues else []:
        if "not unique" in msg:
            if "phone" in path or "username" in path:
                texts.append("This phone number is already registered in RR - search for the person instead of adding them again.")
            else:
                texts.append(f"{path.split('.')[0].replace('_', ' ').capitalize()} already exists in RR.")
        else:
            texts.append(msg)
    if not texts and isinstance(body, dict):
        msg = body.get("statusText") or (body.get("_error") or {}).get("message")
        if isinstance(msg, str) and msg:
            texts.append(msg)
    text_ = " ".join(dict.fromkeys(texts)) or (resp.text or "")[:200]
    return HTTPException(status_code=422, detail=f"RR refused {action}: {text_}")


@router.patch("/edit-trip/{trip_id}", summary="Edit a trip's parcel details and push them to RR")
async def edit_trip(
    trip_id: str,
    body: RrEditTripRequest,
    current_user: User = Depends(get_current_user),
):
    """
    Mirrors RR web's parcel-edit pencil. Booked trips: RR is checked live
    (stage / payment), updated first, and RR4's own row is saved only if RR
    accepts — the two never disagree. Unbooked trips have nothing on RR yet, so
    only RR4's row changes; Confirm Booking sends it later.
    """
    raw = body.model_dump(exclude_unset=True)
    if not raw:
        raise HTTPException(status_code=400, detail="No changes to save")
    try:
        trip_uuid = uuid.UUID(trip_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid trip ID")

    # Phase 1 — checks on a short-lived session, closed before any RR call
    db = SessionLocal()
    try:
        _require_rr_session_role(current_user, db)
        user_org = db.query(UserOrganization).filter(
            UserOrganization.user_id == current_user.id,
            UserOrganization.status == "active",
        ).first()
        if not user_org:
            raise HTTPException(status_code=403, detail="User must be in an active organization")

        trip = db.query(Trip).filter(
            Trip.id == trip_uuid,
            Trip.organization_id == user_org.organization_id,
        ).first()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        _refuse_locked_trip(trip, trip_level=True)
        if trip.moved_to_records_at is not None:
            raise HTTPException(status_code=423, detail="This trip is in Records and can no longer be edited")

        org_id = user_org.organization_id
        rr_trip_id, rr_parcel_id = trip.rr_trip_id, trip.rr_parcel_id
        snap = {
            "weight_value":    float(trip.weight_value) if trip.weight_value is not None else None,
            "weight_unit":     trip.weight_unit,
            "consignor_gstin": trip.consignor_gstin,
            "consignee_gstin": trip.consignee_gstin,
        }
        token = None
        if rr_parcel_id:
            token = await get_org_rr_token(user_org.organization, db)
            if not token:
                raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    finally:
        db.close()

    updates = _normalize_edit_updates(raw, snap)

    # Phase 2 — RR round-trip, no DB session held
    rr_etag = None
    if rr_parcel_id:
        if not rr_trip_id:
            raise HTTPException(status_code=422, detail="This trip is not fully linked to RR — contact support")
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            rr_trip = await _rr_get_json(client, f"trips/{rr_trip_id}", token)
            stage = rr_trip.get("trip_stage")
            if stage in _RR_EDIT_LOCKED_STAGES:
                raise HTTPException(
                    status_code=423,
                    detail=f"This trip is at '{stage}' on RR — parcel details can no longer be edited",
                )
            parcel = await _rr_get_json(client, f"parcels/{rr_parcel_id}", token)
            if (parcel.get("invoice_receiving_payment") or {}).get("amount"):
                raise HTTPException(
                    status_code=423,
                    detail="Payment has already been received for this trip — parcel details can no longer be edited",
                )
            patch = _build_rr_parcel_patch(updates, parcel)
            if patch:
                try:
                    resp = await client.patch(
                        f"{settings.RR_API_BASE}/parcels/{rr_parcel_id}",
                        json=patch,
                        headers={**_json_header(token), "If-Match": parcel.get("_etag", "")},
                    )
                except Exception as exc:
                    raise HTTPException(status_code=502, detail=f"Could not reach RR: {str(exc)[:200]}")
                if resp.status_code == 412:
                    raise HTTPException(
                        status_code=412,
                        detail="This trip was changed on RR a moment ago — close this and try again",
                    )
                if resp.status_code not in (200, 201):
                    raise HTTPException(
                        status_code=422 if resp.status_code < 500 else 502,
                        detail=f"RR rejected the update: {_rr_error_text(resp)}",
                    )
                rr_etag = resp.json().get("_etag")

    # Phase 3 — write RR4's own row on a fresh session
    db = SessionLocal()
    try:
        trip = db.query(Trip).filter(Trip.id == trip_uuid, Trip.organization_id == org_id).first()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        for key, value in updates.items():
            setattr(trip, key, value)
        if "weight_value" in updates:
            trip.weight = f"{updates['weight_value']:.3f}".rstrip("0").rstrip(".") + f" {updates['weight_unit']}"
        if rr_etag:
            trip.rr_parcel_etag = rr_etag
            rr_parcel_details.mark_sent(trip, updates)
        db.commit()
        logger.info(f"[Edit Trip] {trip.trip_number} by user {current_user.id}: {sorted(updates)}")
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        logger.exception(f"[Edit Trip] RR accepted the edit for trip {trip_id} but saving it locally failed")
        raise HTTPException(
            status_code=500,
            detail="Updated on RR but could not be saved here — please repeat the same edit (it is safe to retry)",
        )
    finally:
        db.close()

    return {"success": True, "rr_updated": bool(rr_parcel_id)}


class RrReassignDriverRequest(BaseModel):
    # Optional — falls back to the org's own auto-refreshing RR session when
    # not supplied, same as /sync/retry and /complete-trip.
    rr_token: str | None = None
    driver_rr_id: str
    # The app warned that this driver has another open trip and the user chose to reassign anyway:
    # unlink him from that trip and track him on this one (user, 2026-11-14).
    move_from_open_trip: bool = False


@router.post("/reassign-driver/{trip_id}", summary="Reassign the trip's driver via RR's add_vehicle_crew")
async def reassign_driver(
    trip_id: str,
    body: RrReassignDriverRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Change which driver RR considers assigned to this trip's vehicle — calls
    RR's own `POST /add_vehicle_crew` (the exact endpoint RR web's crew
    dialog uses), confirmed to have no trip-stage restriction server-side
    (works before booking, after Confirm Booking, mid-trip, right up to
    completion — RR web's own "can only change up to loading stage" rule is
    dead code, not actually enforced anywhere).

    `add_vehicle_crew` only writes the `crew` reference on `vehicles`/
    `trips` — it never touches the driver's own name/phone/docs, so this is
    safe to call independently of doc sync.
    """
    from app.models import UserOrganization

    _require_rr_session_role(current_user, db)

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    _refuse_locked_trip(trip, trip_level=False)
    if not trip.rr_trip_id:
        raise HTTPException(status_code=409, detail="Trip must be created on RR first (Confirm Booking)")
    if not trip.rr_vehicle_id:
        raise HTTPException(status_code=409, detail="No vehicle assigned to this trip")

    from app.services.rr_org_token_service import get_org_rr_token
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
            # RR web's crew dialog: the new Driver + the truck's existing Helper (add_vehicle_crew replaces the whole
            # crew - sending the Driver alone dropped the Helper from the truck and the trip; found 2026-12-01)
            crew = await bs.crew_with_truck_helper(client, token, trip.rr_vehicle_id, body.driver_rr_id)
            if crew is None:
                raise HTTPException(status_code=502, detail=bs.TRUCK_UNREADABLE_MSG)
            payload = {"crew": crew, "vehicle_id": trip.rr_vehicle_id, "trip_id": trip.rr_trip_id}
            resp = await client.post(
                f"{settings.RR_API_BASE}/add_vehicle_crew",
                json=payload,
                headers=_json_header(token),
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not reach RR server: {exc}")

    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR add_vehicle_crew HTTP {resp.status_code}: {resp.text[:300]}")

    # Re-point our own driver reference, and clear cached doc file ids from
    # the OLD driver so the new driver's docs aren't skipped as "already
    # pushed" on the next sync (these cache columns live on the trip itself,
    # since the current trip-creation flow never links a local Driver row —
    # see driver_doc_items()/the fallback resolution in _sync_stage1_docs).
    trip.rr_driver_id = body.driver_rr_id
    trip.rr_dl_file_id = None
    trip.rr_dl_back_file_id = None
    trip.rr_aadhaar_file_id = None
    trip.rr_aadhaar_back_file_id = None
    # The old driver's licence/Aadhaar files and numbers leave the trip (F3, kept by the user 2026-11-17). Nothing is
    # stored for the new driver: the Stage 1 screen pre-fills him from RR web and saves him when Stage 1 is submitted.
    clear_driver_documents(trip)
    db.commit()

    # Re-link (or clear) the local Driver used for GPS tracking — same
    # phone-match as trip creation. Best-effort, never raises. When the user
    # confirmed the "driver has another open trip" warning, he is moved here.
    try:
        await link_driver_to_trip(trip, body.driver_rr_id, token, db,
                                  move_from_open_trip=body.move_from_open_trip)
    except Exception:
        logger.exception(f"[Reassign Driver] driver phone-link failed for {trip.trip_number}")
    await _pull_from_rr(trip, token, db)   # the new driver's papers from RR at once (plan section 10)

    db.refresh(trip)

    # Real-time propagation: LP/RR-ops/FE viewing this trip's Stage 1 should
    # see the reassignment happened, even before anyone re-syncs. Shaped to
    # satisfy the Flutter client's NotificationModel parser (id/type/title/
    # body/is_read/created_at are all required fields there) — the client
    # reacts to it by prompting a refresh rather than silently mutating a
    # form the user might be mid-edit on.
    try:
        from app.services.ws_manager import manager
        import uuid as _uuid_mod
        await manager.send_to_org(str(trip.organization_id), {
            "type": "driver_reassigned",
            "id": str(_uuid_mod.uuid4()),
            "trip_id": str(trip.id),
            "title": "Driver Reassigned",
            "body": f"Trip {trip.trip_number}'s driver was just changed by another user.",
            "is_read": False,
            "created_at": datetime.utcnow().isoformat(),
        })
    except Exception:
        pass  # best-effort — known single-worker-process constraint on ws_manager

    return {"success": True, "trip": rr_current_papers.trip_dict(db, trip)}


# ── Cancel booking / re-book / cancel trip (md/RR_BOOKING_CANCEL_RULES.md) ────
# Each runs at once (no separate sync): RR first, our trip only after RR accepted. HTTP 409 stays reserved for
# "RR login required" (the app's runRrAction opens the RR login on any 409); refusals use 423 (state) / 422 (input,
# RR's own refusal) / 502 (RR unreachable).

class RrCancelBookingRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class RrRebookRequest(BaseModel):
    rr_vehicle_id: str = Field(..., min_length=24, max_length=24)
    vehicle_number: str | None = Field(None, max_length=30)
    transporter_rr_company_id: str | None = Field(None, min_length=24, max_length=24)   # the truck's owner company
    # ...or the owner person with no company (RR web's participant_user_id), user 2026-11-24
    transporter_rr_user_id: str | None = Field(None, min_length=24, max_length=24)
    rr_driver_id: str = Field(..., min_length=24, max_length=24)
    booking_amount: float                 # RR web's rule: 999 - 99,999,999, up to 5 decimals (user 2026-12-01)
    # RR web's Confirm Booking "Booking Date And Time": optional earlier date (not in the future; RR also refuses one
    # before the trip's creation)
    booking_back_date: datetime | None = None
    move_from_open_trip: bool = False

    @field_validator("booking_amount")
    @classmethod
    def _amount_as_rr_web(cls, v):
        return bs.check_booking_amount(v)

    @field_validator("booking_back_date")
    @classmethod
    def _back_date_not_in_future(cls, v):
        return _not_in_future(v, "The booking date can't be in the future, as in RR web.")


class RrCancelTripRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


async def _booking_action_trip(trip_id: str, current_user: User, db: Session):
    """(user_org, trip, CSR token) for a booking action, or the right refusal."""
    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id, UserOrganization.status == "active").first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    trip = db.query(Trip).filter(Trip.id == trip_id, Trip.organization_id == user_org.organization_id).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    if not trip.rr_trip_id:
        raise HTTPException(status_code=423, detail="This trip is not in RR web")
    if trip.status == "cancelled":
        raise HTTPException(status_code=423, detail="This trip is cancelled - nothing can be booked or cancelled")
    token = await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    from app.services.rr_booking_service import is_csr_token
    if not is_csr_token(token):
        raise HTTPException(status_code=423, detail="Log in to RR with a CSR account to cancel or book")
    return user_org, trip, token


def _booking_event(trip, event: str, reason: str | None, user: User, **extra):
    from app.models.trip_booking_event import TripBookingEvent
    return TripBookingEvent(trip_id=trip.id, event=event, reason=reason, created_by=user.id,
                            rr_trip_id=trip.rr_trip_id, **extra)


async def _notify_booking_change(trip, title: str, body: str) -> None:
    try:
        from app.services.ws_manager import manager
        await manager.send_to_org(str(trip.organization_id), {
            "type": "booking_changed", "id": str(uuid.uuid4()), "trip_id": str(trip.id), "title": title,
            "body": body, "is_read": False, "created_at": datetime.utcnow().isoformat()})
    except Exception:
        pass   # best-effort


async def _pull_from_rr(trip, token: str, db: Session) -> None:
    """Best-effort: copy what RR holds for this trip's papers / fields into it (rr_pull_service). Never raises."""
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            await rr_pull_service.pull_trips(db, [trip], client, token)
    except Exception:
        logger.exception(f"[RR Pull] after the booking change of {trip.trip_number}")


def _unlink_driver(trip, db: Session) -> None:
    """The trip's local driver (GPS) is unlinked and his app told to refresh."""
    if not trip.driver_id:
        return
    from app.models.driver import Driver
    from app.services.driver_link_service import _nudge_driver_refresh
    old = db.query(Driver).filter(Driver.id == trip.driver_id).first()
    trip.driver_id = None
    if old:
        try:
            _nudge_driver_refresh(old, trip)
        except Exception:
            logger.exception(f"[Booking] driver refresh nudge failed for {trip.trip_number}")


@router.post("/cancel-booking/{trip_id}", summary="Cancel the trip's truck booking in RR and on our trip")
async def cancel_booking(trip_id: str, body: RrCancelBookingRequest, db: Session = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """Same rules as RR web's Cancel Booking: blocked for ever once a loaded weight / weight slip exists (in RR or on
    our trip). RR first (`cancel_vehicle_booking_by_trip_owner`, reason = cancel_remark); then the old truck, driver
    and owner leave our trip completely (rr_booking_service.reset_trip_after_booking_cancel)."""
    from app.services import rr_booking_service as bs
    from app.models.trip_booking_event import BOOKING_CANCELLED
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="Enter the reason for cancelling the booking")
    user_org, trip, token = await _booking_action_trip(trip_id, current_user, db)
    if trip.booking_status == bs.BOOKING_CANCELLED:
        raise HTTPException(status_code=423, detail="The booking is already cancelled")
    if bs.weight_recorded_locally(trip):
        raise HTTPException(status_code=423, detail=bs.WEIGHT_RECORDED_MSG)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            parcels = await bs.rr_parcels(client, token, trip.rr_trip_id)
            if parcels is None:
                raise HTTPException(status_code=502, detail="Could not read the trip from RR - nothing was changed")
            if bs.weight_recorded_in_rr(parcels):
                raise HTTPException(status_code=423, detail=bs.WEIGHT_RECORDED_MSG)
            read_ok, offer = await bs.rr_booked_offer(client, token, trip.rr_trip_id)
            if not read_ok:
                raise HTTPException(status_code=502, detail="Could not read the booking from RR - nothing was changed")
            already_cancelled_in_rr = offer is None
            if not already_cancelled_in_rr:
                ok, msg = await bs.cancel_booking_in_rr(client, token, trip.rr_trip_id, reason)
                if not ok:
                    raise HTTPException(status_code=422, detail=f"RR refused: {msg}")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server - nothing was changed ({exc})")

    event = _booking_event(
        trip, BOOKING_CANCELLED,
        reason + (" [booking was already cancelled in RR web]" if already_cancelled_in_rr else ""), current_user,
        rr_booking_id=trip.rr_booking_id, old_rr_vehicle_id=trip.rr_vehicle_id, old_vehicle_number=trip.vehicle_number,
        old_rr_driver_id=trip.rr_driver_id, old_driver_name=trip.s1_driver_name,
        old_owner_rr_company_id=trip.transporter_rr_company_id, old_owner_rr_user_id=trip.transporter_rr_user_id,
        booking_amount=trip.booking_amount)
    _unlink_driver(trip, db)
    bs.reset_trip_after_booking_cancel(trip)
    db.add(event)
    db.commit()
    db.refresh(trip)
    await _notify_booking_change(trip, "Booking cancelled", f"Trip {trip.trip_number}: the truck booking was cancelled.")
    return {"success": True, "already_cancelled_in_rr": already_cancelled_in_rr, "trip": rr_current_papers.trip_dict(db, trip)}


@router.get("/cancelled-providers/{trip_id}", summary="Truck owners whose booking on this trip was cancelled")
async def cancelled_providers(trip_id: str, db: Session = Depends(get_db),
                              current_user: User = Depends(get_current_user)):
    """For Book another truck: these owners (companies / persons with no company) can't be booked on the trip again;
    RR refuses their trucks after a cancel (rr_booking_service.PROVIDER_CANCELLED_MSG)."""
    from app.services import rr_booking_service as bs
    _user_org, trip, token = await _booking_action_trip(trip_id, current_user, db)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            cancelled = await bs.cancelled_providers(client, token, trip.rr_trip_id)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server ({exc})")
    if cancelled is None:
        raise HTTPException(status_code=502, detail="Could not read the trip's offers from RR")
    return cancelled


@router.post("/rebook/{trip_id}", summary="Book another truck on the trip in RR after a cancelled booking")
async def rebook_truck(trip_id: str, body: RrRebookRequest, db: Session = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    """RR web's booking order: truck offer -> offline price -> award -> driver on the truck's crew -> book. Our trip
    gets the new truck / driver / booking owner only after RR booked it; Stage 1 is then filled again and its first
    sync sends everything to the NEW records. An owner whose booking on this trip was cancelled is refused before
    anything is sent (RR would book on the old, deleted purchase order)."""
    from app.services import rr_booking_service as bs
    from app.models.trip_booking_event import REBOOKED
    user_org, trip, token = await _booking_action_trip(trip_id, current_user, db)
    if trip.booking_status != bs.BOOKING_CANCELLED:
        raise HTTPException(status_code=423, detail="Cancel the current booking first")
    if bool(body.transporter_rr_company_id) == bool(body.transporter_rr_user_id):
        raise HTTPException(status_code=422, detail="Choose the truck owner: a company or a person (one of them)")
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            read_ok, offer = await bs.rr_booked_offer(client, token, trip.rr_trip_id)
            if not read_ok:
                raise HTTPException(status_code=502, detail="Could not read the booking from RR - nothing was changed")
            if offer is not None:
                raise HTTPException(status_code=423, detail="RR web already has a booked truck on this trip")
            cancelled = await bs.cancelled_providers(client, token, trip.rr_trip_id)
            if cancelled is None:
                raise HTTPException(status_code=502, detail="Could not read the trip's offers from RR - nothing was changed")
            # RR looks the trip's offer up by the TRUCK's real owner (also for a hired truck booked to its hirer)
            owner = await bs.truck_owner(client, token, body.rr_vehicle_id)
            if owner is None:
                raise HTTPException(status_code=502, detail="Could not read the truck from RR - nothing was changed")
            participant = ((body.transporter_rr_company_id, None) if body.transporter_rr_company_id
                           else (None, body.transporter_rr_user_id))
            if bs.rebook_blocked(cancelled, owner, participant):
                raise HTTPException(status_code=423, detail=bs.PROVIDER_CANCELLED_MSG)
            ok, msg, _pv = await bs.book_truck_in_rr(
                client, token, rr_trip_id=trip.rr_trip_id, rr_vehicle_id=body.rr_vehicle_id,
                owner_rr_company_id=body.transporter_rr_company_id, owner_rr_user_id=body.transporter_rr_user_id,
                rr_driver_id=body.rr_driver_id, booking_amount=body.booking_amount,
                booking_back_date=body.booking_back_date)
            if not ok:
                if msg == bs.PROVIDER_CANCELLED_MSG:
                    raise HTTPException(status_code=423, detail=msg)
                raise HTTPException(status_code=422, detail=f"RR refused: {msg}")
            booking_id = await bs.rr_booking_id(client, token, trip.rr_trip_id)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server ({exc})")

    bs.apply_rebooking(trip, rr_vehicle_id=body.rr_vehicle_id, vehicle_number=body.vehicle_number,
                       rr_driver_id=body.rr_driver_id, owner_rr_company_id=body.transporter_rr_company_id,
                       owner_rr_user_id=body.transporter_rr_user_id,
                       booking_id=booking_id, booking_amount=body.booking_amount)
    db.add(_booking_event(
        trip, REBOOKED, None, current_user, rr_booking_id=booking_id, new_rr_vehicle_id=body.rr_vehicle_id,
        new_vehicle_number=body.vehicle_number, new_rr_driver_id=body.rr_driver_id,
        new_owner_rr_company_id=body.transporter_rr_company_id, new_owner_rr_user_id=body.transporter_rr_user_id,
        booking_amount=body.booking_amount, booking_date=body.booking_back_date))
    db.commit()
    # Same follow-ups as trip creation: GPS link to the new driver, and the NEW booking owner's papers from RR
    # (pull_owner_documents collects only when RR's booking owner == the trip's owner company).
    try:
        await link_driver_to_trip(trip, body.rr_driver_id, token, db, move_from_open_trip=body.move_from_open_trip)
    except Exception:
        logger.exception(f"[Rebook] driver phone-link failed for {trip.trip_number}")
    await _collect_owner(trip, token, db, user=current_user, org_id=user_org.organization_id,
                         role_key=db.query(Role.role_key).filter(Role.id == user_org.role_id).scalar())
    await _pull_from_rr(trip, token, db)   # the new driver's / truck's / owner's papers from RR at once
    db.refresh(trip)
    await _notify_booking_change(trip, "Truck booked", f"Trip {trip.trip_number}: another truck was booked.")
    return {"success": True, "trip": rr_current_papers.trip_dict(db, trip)}


# ── Booking settings + Edit vehicle provider (RR web's CSR controls after booking; user 2026-12-01) ──────────────
# RR web (vehicles.component, trip-booking-settings, edit-vehicle-provider; test = prod release-3.18.3.6) shows both
# only after a booking and not on a cancelled trip; md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 13a. LP and RR-ops.

class RrBookingSettingsRequest(BaseModel):
    # RR web's "allow bonus" switch - COMMENTED OUT, not in our app for now (user 2026-12-01). While it is off,
    # allow_bonus_calculation is never sent, so RR keeps its own value (md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md 13b).
    # allow_bonus_calculation: bool
    # RR web's "Pod Expected Payment Date" (estimated_delivery_date; date + time, not before the booked date)
    estimated_delivery_date: datetime | None = None


class RrEditProviderRequest(BaseModel):
    # RR web's Edit Vehicle Provider: a person OR a company (one of them)
    vehicle_provider_user_id: str | None = Field(None, min_length=24, max_length=24)
    vehicle_provider_company_id: str | None = Field(None, min_length=24, max_length=24)
    rr_vehicle_id: str | None = Field(None, min_length=24, max_length=24)     # empty = the truck stays
    vehicle_number: str | None = Field(None, max_length=30)
    booking_date: datetime                                                     # required (RR web)
    booking_amount: float = Field(..., ge=0, le=999999999)                     # required, min 0 (RR web's edit dialog)

    @field_validator("booking_amount")
    @classmethod
    def _five_decimals(cls, v):
        if round(v, 5) != v:
            raise ValueError("The booking amount can have up to 5 decimals, as in RR web.")
        return v


def _rr_naive_utc(value):
    """RR's naive UTC datetime string (or None) -> an aware UTC datetime."""
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "").split(".")[0])
    except ValueError:
        try:
            return parsedate_to_datetime(str(value)).astimezone(timezone.utc)
        except Exception:
            return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


async def _booked_trip(trip_id: str, current_user: User, db: Session):
    """(user_org, trip, token) of a trip with a live booking, as RR web enables these controls."""
    user_org, trip, token = await _booking_action_trip(trip_id, current_user, db)
    if trip.status == "cancelled":
        raise HTTPException(status_code=423, detail="The trip has been Cancelled, so updating the information is no longer possible.")
    if trip.booking_status == bs.BOOKING_CANCELLED:
        raise HTTPException(status_code=423, detail="First confirm booking.")
    return user_org, trip, token


async def _rr_booked_offer_doc(client, token: str, rr_trip_id: str) -> dict:
    """The trip's Booked offer in RR (full record with _etag), or a 423 / 502."""
    r = await client.get(f"{settings.RR_API_BASE}/potential_vehicles", headers={"Authorization": f"Bearer {token}"},
                         params={"where": json.dumps({"trip_id": rr_trip_id, "vehicle_status": "Booked", "_deleted": False}),
                                 "max_results": 1})
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail="Could not read the booking from RR - nothing was changed")
    items = r.json().get("_items") or []
    if not items:
        raise HTTPException(status_code=423, detail="First confirm booking.")
    return items[0]


@router.get("/booking-settings/{trip_id}", summary="RR web's booking settings of the booked truck")
async def get_booking_settings(trip_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _, trip, token = await _booked_trip(trip_id, current_user, db)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
            offer = await _rr_booked_offer_doc(client, token, trip.rr_trip_id)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server ({exc})")
    booked = _rr_naive_utc((offer.get("flags") or {}).get("booked"))
    eta = _rr_naive_utc(offer.get("estimated_delivery_date"))
    return {
        # "allow bonus" COMMENTED OUT for now (user 2026-12-01). RR web shows the switch OFF when RR has no value
        # (`?? false`) although RR's payout counts a missing value as ON - gap marked in section 13b.
        # "allow_bonus_calculation": bool(offer.get("allow_bonus_calculation") or False),
        "estimated_delivery_date": eta.isoformat() if eta else None,
        "booked_at": booked.isoformat() if booked else None,
    }


@router.patch("/booking-settings/{trip_id}", summary="Save RR web's booking settings of the booked truck")
async def save_booking_settings(trip_id: str, body: RrBookingSettingsRequest, db: Session = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    _, trip, token = await _booked_trip(trip_id, current_user, db)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
            offer = await _rr_booked_offer_doc(client, token, trip.rr_trip_id)
            booked = _rr_naive_utc((offer.get("flags") or {}).get("booked"))
            eta = body.estimated_delivery_date
            if eta is not None:
                eta = eta if eta.tzinfo else eta.replace(tzinfo=timezone.utc)
                if booked and eta < booked:
                    raise HTTPException(status_code=422, detail="The POD expected payment date can't be before the booking date.")
            r = await client.patch(
                f"{settings.RR_API_BASE}/potential_vehicles/{offer['_id']}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                         "If-Match": offer.get("_etag", "")},
                json={  # "allow_bonus_calculation": body.allow_bonus_calculation,   # COMMENTED OUT for now
                      "estimated_delivery_date": bs.rr_datetime(eta) if eta else None})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server - nothing was changed ({exc})")
    if r.status_code not in (200, 201):
        raise _rr_refusal(r, "the booking settings")
    return {"success": True}


@router.get("/booked-vehicle/{trip_id}", summary="RR web's Edit Vehicle Provider: the booked provider, truck, date, amount")
async def get_booked_vehicle(trip_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _, trip, token = await _booked_trip(trip_id, current_user, db)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
            r = await client.get(f"{settings.RR_API_BASE}/get_edit_booked_vehicle_details",
                                 headers={"Authorization": f"Bearer {token}"}, params={"trip_id": trip.rr_trip_id})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server ({exc})")
    if r.status_code != 200:
        raise _rr_refusal(r, "the booking")
    d = r.json()
    user, company, vehicle = d.get("vehicle_owner_user") or {}, d.get("vehicle_owner_company") or {}, d.get("vehicle_id") or {}
    rc = next((i.get("number") for i in vehicle.get("identities") or [] if i.get("id_name") == "Registration Certificate"), None)
    booked = _rr_naive_utc(d.get("booking_date"))
    return {
        "trip_number": d.get("trip_number"),
        "provider_company": {"rr_company_id": company.get("_id"), "name": company.get("name")} if company.get("_id") else None,
        "provider_user": {"user_id": user.get("_id"), "name": user.get("name"),
                          "phone": (user.get("phone") or {}).get("number")} if user.get("_id") else None,
        "vehicle": {"rr_vehicle_id": vehicle.get("_id"), "vehicle_number": rc} if vehicle.get("_id") else None,
        "booking_date": booked.isoformat() if booked else None,
        "booking_amount": d.get("booking_amount"),
    }


@router.post("/edit-vehicle-provider/{trip_id}", summary="RR web's Edit Vehicle Provider (RR lets only a CSR login save)")
async def edit_vehicle_provider(trip_id: str, body: RrEditProviderRequest, db: Session = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    """RR's get_edit_booked_vehicle_details POST: provider (person or company), truck, booking date and amount of the
    booked truck - RR rewrites its trip, offer, purchase order and booking entries; the driver stays. RR decides
    ("Unauthorised Access." for a non-CSR login) and its message is passed on. Our trip follows after RR saved it."""
    if bool(body.vehicle_provider_user_id) == bool(body.vehicle_provider_company_id):
        raise HTTPException(status_code=422, detail="Either Vehicle Provider User or Vehicle Owner Company is required.")
    _, trip, token = await _booked_trip(trip_id, current_user, db)
    payload = {"trip_id": trip.rr_trip_id, "booking_amount": body.booking_amount,
               "booking_date": bs.rr_datetime(body.booking_date)}
    if body.vehicle_provider_user_id:
        payload["vehicle_provider_user_id"] = body.vehicle_provider_user_id
    else:
        payload["vehicle_provider_company_id"] = body.vehicle_provider_company_id
    if body.rr_vehicle_id:
        payload["vehicle_id"] = body.rr_vehicle_id
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            r = await client.post(f"{settings.RR_API_BASE}/get_edit_booked_vehicle_details", json=payload,
                                  headers=_json_header(token))
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server - nothing was changed ({exc})")
    if r.status_code not in (200, 201):
        raise _rr_refusal(r, "the vehicle provider change")

    old = dict(old_rr_vehicle_id=trip.rr_vehicle_id, old_vehicle_number=trip.vehicle_number,
               old_owner_rr_company_id=trip.transporter_rr_company_id, old_owner_rr_user_id=trip.transporter_rr_user_id)
    trip.transporter_rr_company_id = body.vehicle_provider_company_id
    trip.transporter_rr_user_id = body.vehicle_provider_user_id
    if body.rr_vehicle_id:
        trip.rr_vehicle_id = body.rr_vehicle_id
        if body.vehicle_number:
            trip.vehicle_number = body.vehicle_number.strip().upper()
    trip.booking_amount = body.booking_amount
    db.add(_booking_event(
        trip, PROVIDER_EDITED, None, current_user, **old, new_rr_vehicle_id=trip.rr_vehicle_id,
        new_vehicle_number=trip.vehicle_number, new_owner_rr_company_id=trip.transporter_rr_company_id,
        new_owner_rr_user_id=trip.transporter_rr_user_id, booking_amount=body.booking_amount,
        booking_date=body.booking_date))
    db.commit()
    db.refresh(trip)
    await _notify_booking_change(trip, "Vehicle provider changed",
                                 f"Trip {trip.trip_number}: the vehicle provider / booking was edited.")
    return {"success": True, "trip": rr_current_papers.trip_dict(db, trip)}


@router.post("/cancel-trip/{trip_id}", summary="Cancel the trip in RR and on our trip (no booked truck)")
async def cancel_trip_rr(trip_id: str, body: RrCancelTripRequest, db: Session = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """RR's rule: only while no truck is booked ('Cancel the booking first'). RR's call takes no reason - ours is kept
    in our database only (user, 2026-11-20). A cancelled trip can never be booked or synced again."""
    from app.services import rr_booking_service as bs
    from app.models.trip_booking_event import TRIP_CANCELLED
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="Enter the reason for cancelling the trip")
    user_org, trip, token = await _booking_action_trip(trip_id, current_user, db)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            read_ok, offer = await bs.rr_booked_offer(client, token, trip.rr_trip_id)
            if not read_ok:
                raise HTTPException(status_code=502, detail="Could not read the booking from RR - nothing was changed")
            if offer is not None:
                raise HTTPException(status_code=423, detail="Cancel the booking first")
            ok, msg = await bs.cancel_trip_in_rr(client, token, trip.rr_trip_id)
            if not ok:
                raise HTTPException(status_code=422, detail=f"RR refused: {msg}")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach RR server - nothing was changed ({exc})")

    if trip.booking_status != bs.BOOKING_CANCELLED:
        # RR had no booked truck although our trip still showed one (cancelled in RR web): drop it here too.
        _unlink_driver(trip, db)
        bs.reset_trip_after_booking_cancel(trip)
    trip.status = "cancelled"
    if getattr(trip, "load_requirement_id", None):
        from app.models.load_requirement import LoadRequirement
        linked = db.query(LoadRequirement).filter(LoadRequirement.id == trip.load_requirement_id,
                                                  LoadRequirement.status == "assigned").first()
        if linked:
            linked.status = "cancelled"
    db.add(_booking_event(trip, TRIP_CANCELLED, reason, current_user))
    db.commit()
    db.refresh(trip)
    await _notify_booking_change(trip, "Trip cancelled", f"Trip {trip.trip_number} was cancelled.")
    return {"success": True, "trip": rr_current_papers.trip_dict(db, trip)}


@router.get("/booking-events/{trip_id}", summary="The trip's booking cancel / re-book / trip cancel history")
def booking_events(trip_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.trip_booking_event import TripBookingEvent
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id, UserOrganization.status == "active").first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    trip = db.query(Trip).filter(Trip.id == trip_id, Trip.organization_id == user_org.organization_id).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    rows = db.query(TripBookingEvent, User.username).outerjoin(User, User.id == TripBookingEvent.created_by) \
        .filter(TripBookingEvent.trip_id == trip.id).order_by(TripBookingEvent.created_at.desc()).all()
    return {"events": [{
        "event": e.event, "reason": e.reason,
        "by": name or ("RR web" if (e.event or "").startswith("rr_web_") else None),
        "at": e.created_at.isoformat() if e.created_at else None,
        "old_vehicle_number": e.old_vehicle_number, "old_driver_name": e.old_driver_name,
        "new_vehicle_number": e.new_vehicle_number, "new_driver_name": e.new_driver_name,
        "rr_booking_id": e.rr_booking_id,
        "booking_amount": float(e.booking_amount) if e.booking_amount is not None else None,
    } for e, name in rows]}


# ── Follow RR web (md/RR_TWO_WAY_SYNC_PLAN.md) ─────────────────────────────────
# Trip opened / dashboard refresh: read RR and apply what RR web changed (cancel / truck / driver) with the app's
# own code. Any active member may trigger it (it only reads RR with the org's login); RR down or no RR login ->
# nothing changes and no error is shown.

class RrRefreshTripsRequest(BaseModel):
    trip_ids: list[str] = Field(..., max_length=200)


def _member_org(current_user: User, db: Session):
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id, UserOrganization.status == "active").first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    return user_org


async def _org_token_or_none(organization, db):
    try:
        return await get_org_rr_token(organization, db)
    except Exception:
        return None


@router.post("/refresh-trip/{trip_id}", summary="Follow RR web's changes to this trip (trip opened)")
async def refresh_trip_from_rr(trip_id: str, db: Session = Depends(get_db),
                               current_user: User = Depends(get_current_user)):
    user_org = _member_org(current_user, db)
    trip = db.query(Trip).filter(Trip.id == trip_id, Trip.organization_id == user_org.organization_id).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    applied = await rr_follow_service.follow_org_trips(db, user_org.organization, [trip])
    db.refresh(trip)
    return {"changed": [kind for _, kind in applied], "trip": rr_current_papers.trip_dict(db, trip)}


@router.post("/refresh-trips", summary="Follow RR web's changes to these trips (dashboard refresh)")
async def refresh_trips_from_rr(body: RrRefreshTripsRequest, db: Session = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    user_org = _member_org(current_user, db)
    ids = [i for i in body.trip_ids if i]
    if not ids:
        return {"changed": []}
    try:
        trips = db.query(Trip).filter(Trip.id.in_(ids), Trip.organization_id == user_org.organization_id,
                                      Trip.rr_trip_id.isnot(None), Trip.status.notin_(rr_follow_service.NOT_FOLLOWED_STATUSES)).all()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=422, detail="Invalid trip ids")
    applied = await rr_follow_service.follow_org_trips(db, user_org.organization, trips)
    return {"changed": [{"trip_id": str(t.id), "change": kind} for t, kind in applied]}


# ── Loading slip upload ───────────────────────────────────────────────────────

@router.post("/sync/loading-slip/{trip_id}", summary="Upload loading slip to RR")
async def post_loading_slip(
    trip_id: str,
    file: UploadFile,
    rr_token: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Accepts a loading slip image from the mobile app:
    1. Saves the file to local storage (uploads/trips/{trip_id}/)
    2. Uploads it to RR /files → gets rr_file_id
    3. Calls RR /post_loading_slip
    4. Persists rr_loading_slip_url, rr_loading_slip_file_id, rr_sync_status
    """
    import uuid as _uuid_mod
    import datetime as _dt
    from pathlib import Path
    from app.models import UserOrganization

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    _refuse_locked_trip(trip, trip_level=True)
    if not trip.rr_trip_id:
        raise HTTPException(status_code=409, detail="Trip has not been synced to RR yet")

    file_bytes = await file.read()
    orig_name  = file.filename or "loading_slip.jpg"
    ext        = Path(orig_name).suffix or ".jpg"
    mime_type  = file.content_type or mimetypes.guess_type(orig_name)[0] or "image/jpeg"

    # ── Step 1: save locally ──────────────────────────────────────────────────
    trip_dir  = Path(settings.UPLOAD_DIR) / "trips" / trip_id
    local_name = f"rr_loading_slip_{_uuid_mod.uuid4().hex[:8]}{ext}"
    slip_upload = describe_upload(file_bytes, orig_name, file.content_type)
    write_disk_copy(trip_dir / local_name, file_bytes)
    local_url = f"/uploads/trips/{trip_id}/{local_name}"

    auth_hdr = {"Authorization": f"Bearer {rr_token}"}

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
        # ── Step 2: upload to RR /files ───────────────────────────────────────
        try:
            files_resp = await client.post(
                f"{settings.RR_API_BASE}/files",
                files={"file": (local_name, file_bytes, mime_type)},
                data={"file_name": local_name},
                headers=auth_hdr,
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"RR /files upload failed: {exc}")

        if files_resp.status_code not in (200, 201):
            raise HTTPException(
                status_code=502,
                detail=f"RR /files returned {files_resp.status_code}: {files_resp.text[:200]}",
            )

        rr_file_id = files_resp.json().get("_id")
        if not rr_file_id:
            raise HTTPException(status_code=502, detail="RR /files response missing _id")

        # ── Step 3: call RR /post_loading_slip ────────────────────────────────
        try:
            slip_resp = await client.post(
                f"{settings.RR_API_BASE}/post_loading_slip",
                json={"trip_id": trip.rr_trip_id, "loading_slip": rr_file_id},
                headers={**auth_hdr, "Content-Type": "application/json"},
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"RR /post_loading_slip failed: {exc}")

        if slip_resp.status_code not in (200, 201):
            raise HTTPException(
                status_code=502,
                detail=f"RR /post_loading_slip returned {slip_resp.status_code}: {slip_resp.text[:200]}",
            )

    # ── Step 4: persist to DB ─────────────────────────────────────────────────
    trip.rr_loading_slip_url     = local_url
    trip.rr_loading_slip_file_id = rr_file_id
    trip.s2_loading_slip_url     = local_url   # also set stage field for consistency
    save_loading_slip(db, trip=trip, doc_type='loading_slip', url_path=local_url,
                      file_name=local_name, upload=slip_upload, user=current_user,
                      role_key=db.query(Role.role_key).filter(Role.id == user_org.role_id).scalar(),
                      org_id=user_org.organization_id, uploaded_via='rr_sync', rr_file_id=rr_file_id)
    trip.rr_sync_status          = "loading_slip_synced"
    trip.rr_synced_at            = _dt.datetime.utcnow()
    db.commit()

    logger.info(
        f"[Loading Slip] {trip.trip_number} -> local={local_url}, "
        f"rr_file_id={rr_file_id}, status=loading_slip_synced"
    )

    return {"success": True, "rr_file_id": rr_file_id, "local_url": local_url, "trip": rr_current_papers.trip_dict(db, trip)}


@router.post("/sync/loading-slip-from-local/{trip_id}", summary="Sync LP Worker's loading slip to RR")
async def sync_loading_slip_from_local(
    trip_id: str,
    rr_token: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    RR Ops / LP Owner triggers sync of a loading slip already saved locally by LP Worker.
    1. Reads file from trip.rr_loading_slip_url on disk
    2. Uploads to RR /files → gets rr_file_id
    3. Calls RR /post_loading_slip
    4. Updates rr_loading_slip_file_id, rr_sync_status = loading_slip_synced
    """
    import datetime as _dt
    from pathlib import Path
    from app.models import UserOrganization

    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id,
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    _refuse_locked_trip(trip, trip_level=True)
    if not trip.rr_trip_id:
        raise HTTPException(status_code=409, detail="Trip has not been synced to RR yet")
    if not trip.rr_loading_slip_url:
        raise HTTPException(status_code=409, detail="No loading slip uploaded yet. LP Worker must upload first.")

    found = await _read_upload(trip.rr_loading_slip_url)
    if found is None:
        raise HTTPException(status_code=404, detail="Loading slip file not found on server")

    file_bytes, stored_type, file_name = found
    mime_type  = stored_type or mimetypes.guess_type(file_name)[0] or "image/jpeg"
    auth_hdr   = {"Authorization": f"Bearer {rr_token}"}

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
        try:
            files_resp = await client.post(
                f"{settings.RR_API_BASE}/files",
                files={"file": (file_name, file_bytes, mime_type)},
                data={"file_name": file_name},
                headers=auth_hdr,
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"RR /files upload failed: {exc}")

        if files_resp.status_code not in (200, 201):
            raise HTTPException(
                status_code=502,
                detail=f"RR /files returned {files_resp.status_code}: {files_resp.text[:200]}",
            )

        rr_file_id = files_resp.json().get("_id")
        if not rr_file_id:
            raise HTTPException(status_code=502, detail="RR /files response missing _id")

        try:
            slip_resp = await client.post(
                f"{settings.RR_API_BASE}/post_loading_slip",
                json={"trip_id": trip.rr_trip_id, "loading_slip": rr_file_id},
                headers={**auth_hdr, "Content-Type": "application/json"},
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"RR /post_loading_slip failed: {exc}")

        if slip_resp.status_code not in (200, 201):
            raise HTTPException(
                status_code=502,
                detail=f"RR /post_loading_slip returned {slip_resp.status_code}: {slip_resp.text[:200]}",
            )

    trip.rr_loading_slip_file_id = rr_file_id
    trip.s2_loading_slip_url     = trip.rr_loading_slip_url
    from app.services.rr_sync_service import _mark_stored_as_sent
    _mark_stored_as_sent(db, [(trip.rr_loading_slip_url, rr_file_id)])   # the manual sync will not send it again
    drop_unlinked_loading_slips(db, trip, user=current_user,
                                role_key=db.query(Role.role_key).filter(Role.id == user_org.role_id).scalar())
    trip.rr_sync_status          = "loading_slip_synced"
    trip.rr_synced_at            = _dt.datetime.utcnow()
    db.commit()

    logger.info(
        f"[Loading Slip From Local] {trip.trip_number} -> rr_file_id={rr_file_id}, status=loading_slip_synced"
    )

    return {"success": True, "rr_file_id": rr_file_id, "status": "loading_slip_synced", "trip": rr_current_papers.trip_dict(db, trip)}


# ── Quick-add: Vehicle / Company / User directly on RR ───────────────────────
# LP/RR-ops sidebar shortcuts (mirrors rr_kanpur's Add Vehicle/Add Company/Add
# User screens) — these write straight to RR, not into RR4's local DB, since
# there's nothing for RR4 to do with this data offline. Search endpoints power
# each screen's typeahead fields; create endpoints do the actual POST to RR.

@router.get("/users/search", summary="Search RR users by phone prefix or name (typeahead)")
async def search_rr_users(
    q: str = Query(..., min_length=1, description="Phone number prefix or name substring"),
    rr_token: str = Query("", description="LP's RR session token"),
    drivers_only: bool = Query(
        False,
        description="If true, restrict results to driver-role users "
                     "(plus untagged legacy users) — used by the trip driver picker. "
                     "Other callers (vehicle owner / company contact / hire-person "
                     "search) must leave this false so non-driver users aren't excluded.",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    # RR's generic `GET /users?where=...` (Eve resource GET) is restricted
    # server-side to the querying token's own record (`auth_field` self-only —
    # confirmed live: even an Admin/CSR token searching for a known, existing
    # user gets back an empty result). RR's own web app never queries /users
    # directly for this reason — it uses this dedicated endpoint instead,
    # which runs its own unrestricted DB lookup (rrbc-api/app/users/app.py:
    # get_user_by_phone). It only does an EXACT phone match (no prefix), so
    # pass q as both phone_number and name to cover "typed a full phone" and
    # "typed part of a name" in one call — RR tries phone first, falls back
    # to name-substring if that misses.
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/users/get_user_by_phone",
            params={"phone_number": q, "name": q},
            headers=headers,
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
    items = []
    for u in resp.json().get("_items", []):
        # This endpoint's projection doesn't include `user_type`, so
        # drivers_only can't be filtered server-side here — return all
        # matches rather than silently hiding real drivers.
        items.append({
            "user_id": str(u.get("_id") or ""),
            "name": u.get("name") or "",
            "phone": (u.get("phone") or {}).get("number") or "",
        })
    return {"items": items}


@router.get("/companies/search", summary="Search RR companies by name (typeahead)")
async def search_rr_companies(
    q: str = Query(..., min_length=1, description="Company name prefix"),
    rr_token: str = Query("", description="LP's RR session token"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    match = json.dumps({"name": {"$regex": _prefix_regex(q), "$options": "-i"}})
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/get_all_companies",
            params={"page": 1, "max_results": 5, "sort": '("_created",-1)', "match": match},
            headers=headers,
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
    body = resp.json()
    raw_items = body.get("_items") if isinstance(body, dict) else body
    items = []
    for c in (raw_items or []):
        items.append({"company_id": str(c.get("_id") or ""), "name": c.get("name") or ""})
    return {"items": items}


@router.get("/vehicle-engine-models/search", summary="Search RR vehicle engine models (typeahead)")
async def search_vehicle_engine_models(
    q: str = Query(..., min_length=1, description="Engine model name prefix"),
    rr_token: str = Query("", description="LP's RR session token"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    where = json.dumps({"name": {"$regex": _prefix_regex(q), "$options": "i"}})
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.get(
            f"{settings.RR_API_BASE}/vehicle_engine_models",
            params={"where": where, "max_results": 10},
            headers=headers,
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}")
    items = []
    for m in resp.json().get("_items", []):
        items.append({"engine_model_id": str(m.get("_id") or ""), "name": m.get("name") or ""})
    return {"items": items}


# ── Create engine model (RR web's "Create model" on Add Vehicle) ──────────────────

class RrCreateEngineModelRequest(BaseModel):
    """RR web's model form (vehicle-engine-model/manage/manage.component.ts) with RR's schema limits
    (settings.py `vehicle_engine_models`), user 2026-11-28."""
    rr_token: str | None = None
    name: str = Field(..., min_length=1, max_length=50)                     # unique in RR
    vehicle_engine_maker: str = Field(..., min_length=24, max_length=24)    # a company with "Engine Maker"
    vehicle_type_by_size: Literal["Ultra light", "Very light", "Light", "Medium", "Heavy", "Off road"]
    vehicle_type_by_cabin_location: Literal["Cabin beside engine", "Cabin over engine", "Conventional"]
    vehicle_type_by_mode_of_travel: Literal["Road", "Rail", "Air", "Ship"]
    number_of_wheels: Literal[4, 6, 8, 10, 12, 14, 16, 18, 22]
    emission_standard: str = Field(..., min_length=1, max_length=100)       # RR's VehicleEmissionStandards
    allowed_material_weight_in_kilogram: int | None = Field(None, ge=100, le=500000)
    engine_capacity_in_cubic_centimeters: int | None = Field(None, ge=50, le=10000)
    maximum_engine_output_in_horse_power: float | None = Field(None, ge=1, le=500)
    maximum_torque: str | None = Field(None, max_length=50)
    maximum_engine_output_rpm: float | None = Field(None, ge=1, le=50000)
    seating_capacity: int | None = Field(None, ge=2, le=20)


@router.get("/engine-makers", summary="RR companies that make engines (Create model's maker list)")
async def get_engine_makers(
    rr_token: str = Query("", description="LP's RR session token"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """RR web's maker list: companies?where={"company_functions": "Engine Maker"} with their names."""
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.get(f"{settings.RR_API_BASE}/companies", headers=headers, params={
            "where": json.dumps({"company_functions": "Engine Maker"}), "projection": json.dumps({"name": 1}),
            "sort": json.dumps([("name", 1)]), "max_results": 500})
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"Could not load the engine makers from RR ({resp.status_code})")
    return {"items": [{"company_id": str(c.get("_id") or ""), "name": c.get("name") or ""}
                      for c in resp.json().get("_items", [])]}


@router.post("/vehicle-engine-models", summary="Create a vehicle engine model in RR (as RR web's Create model)")
async def create_vehicle_engine_model(
    body: RrCreateEngineModelRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """POST /vehicle_engine_models with RR web's form fields; empty optional fields are left out, as RR web's form
    sends only what was filled. RR's refusal (e.g. the name already exists) is passed on as is."""
    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id, UserOrganization.status == "active").first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    payload = body.model_dump(exclude={"rr_token"}, exclude_none=True)
    payload["name"] = payload["name"].strip()
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.post(f"{settings.RR_API_BASE}/vehicle_engine_models", json=payload,
                                 headers=_json_header(token))
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "creating the model")
    return {"engine_model_id": str(resp.json().get("_id") or ""), "name": payload["name"]}


class RrTravelLocation(BaseModel):
    """One travel location row of RR web's Add Vehicle form (add-vehicle.component.ts): a State or a City + purpose."""
    location_type: Literal["State", "City"]
    location_purpose: Literal["Head Office", "Operational Location", "Branch", "Warehouse", "Other"]
    state_id: str | None = Field(None, min_length=24, max_length=24)
    city_id: str | None = Field(None, min_length=24, max_length=24)


class RrCreateVehicleRequest(BaseModel):
    rr_token: str | None = None
    engine_model_id: str
    rc_number: str
    owner_user_id: str
    company_id: str | None = None
    # RR web's body fields (user, 2026-11-28): empty -> null, as RR web sends them
    body_type: str | None = None
    number_of_wheels: int | None = Field(None, ge=1, le=99)
    carrying_capacity: float | None = Field(None, ge=100, le=70000)   # RR web's input: min 100, max 70000
    capacity_unit: str | None = "KG"                                  # RR web's default
    axle_type: Literal["Single", "Double", "Triple", "Multiple"] | None = None
    body_length_in_feet: float | None = Field(None, gt=0, le=200)
    body_height_in_feet: float | None = Field(None, gt=0, le=50)
    travel_locations: list[RrTravelLocation] = []


@router.post("/vehicles", summary="Create a new vehicle directly on RR")
async def create_rr_vehicle(
    body: RrCreateVehicleRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    travel_locations = []
    for loc in body.travel_locations:
        row = {"location_type": loc.location_type, "location_purpose": loc.location_purpose}
        if loc.location_type == "City":
            if not loc.city_id:
                raise HTTPException(status_code=422, detail="Please Select City Name")    # RR web's own message
            row["city"] = loc.city_id
        else:
            if not loc.state_id:
                raise HTTPException(status_code=422, detail="Please Select State Name")
            row["state"] = loc.state_id
        travel_locations.append(row)
    payload = {
        "engine.model": body.engine_model_id,
        "body": {
            "body_type": body.body_type or None,
            "number_of_wheels": body.number_of_wheels,
            "carrying_capacity": body.carrying_capacity,
            "capacity_unit": body.capacity_unit or None,
            "axle_type": body.axle_type,
            "body_length_in_feet": body.body_length_in_feet,
            "body_height_in_feet": body.body_height_in_feet,
        },
        "travel_locations": travel_locations,
        "created_by": body.owner_user_id,
        "created_by_company": body.company_id,
        "identities": [
            {"id_name": "Registration Certificate", "number": body.rc_number}
        ],
    }
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.post(
            f"{settings.RR_API_BASE}/vehicles",
            json=payload,
            headers=_json_header(token),
        )
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "adding the vehicle")
    data = resp.json()
    return {"vehicle_id": str(data.get("_id") or ""), "rc_number": body.rc_number}


class RrAssignVehicleDriverRequest(BaseModel):
    rr_token: str | None = None
    vehicle_id: str
    driver_user_id: str


@router.post("/vehicles/assign-driver",
             summary="Attach a driver to a vehicle's RR crew (required before RR allows booking)")
async def assign_vehicle_driver(
    body: RrAssignVehicleDriverRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    RR's own booking-confirmation check reads the driver directly off the
    vehicle's `crew` field (rrbc-api/app/trips/bidding.py) — a driver picked
    separately for a trip isn't enough; the vehicle itself must carry a crew
    entry with position == "Driver", or booking hard-rejects with "Please add
    driver for vehicle." (confirmed live against trip RR-71165). This actually
    writes that crew entry, rather than just recording the driver on our side.
    """
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    headers = _json_header(token)
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        get_resp = await client.get(
            f"{settings.RR_API_BASE}/vehicles/{body.vehicle_id}",
            headers={"Authorization": headers["Authorization"]},
        )
        if get_resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"RR vehicle lookup failed: {get_resp.text[:400]}")
        vehicle = get_resp.json()
        etag = vehicle.get("_etag")
        if not etag:
            raise HTTPException(status_code=502, detail="RR vehicle record missing _etag")

        # Preserve any non-driver crew (e.g. a Helper) already on the vehicle;
        # replace/add only the Driver entry.
        existing_crew = [c for c in (vehicle.get("crew") or []) if c.get("position") != "Driver"]
        new_crew = existing_crew + [{"worker": body.driver_user_id, "position": "Driver"}]

        patch_resp = await client.patch(
            f"{settings.RR_API_BASE}/vehicles/{body.vehicle_id}",
            json={"crew": new_crew},
            headers={**headers, "If-Match": etag},
        )
    if patch_resp.status_code not in (200, 201):
        raise HTTPException(status_code=502, detail=f"RR vehicle driver assignment failed: {patch_resp.text[:400]}")
    return {"vehicle_id": body.vehicle_id, "driver_user_id": body.driver_user_id}


class RrCreateCompanyRequest(BaseModel):
    rr_token: str | None = None
    name: str
    city_id: str
    business_type: str
    owner_user_id: str | None = None
    new_owner_phone: str | None = None


# RR web's Add company name check (rrbc-web add-company.component.ts checkCompany(), on leaving the name box): its special
# characters removed, trimmed, then companies?where={"name":{"$regex":"^<name>$","$options":"-i"}} - the same name in any case.
# A match blocks the save ("Company Name Is Not Unique"). RR web lets a match whose source is "Review" through and then PATCHes
# `company/<id>`, which RR does not have (404, nothing saved - checked on the local RR web copy 2026-12-10): we refuse it too.
_RR_WEB_NAME_STRIP = re.compile(r"[.*+?^${}()&|\[\]\\]")    # RR web: /[.*+?^${}()&|[\]\\]/g
_COMPANY_NAME_TAKEN = "Company Name Is Not Unique"


async def _rr_company_with_name(name: str, token: str) -> dict | None:
    """The RR company RR web's check finds for this name (any case), or None. Errors other than 401 are raised as 502."""
    cleaned = _RR_WEB_NAME_STRIP.sub("", name or "").strip()
    if not cleaned:
        return None
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
            resp = await client.get(f"{settings.RR_API_BASE}/companies", headers=_json_header(token), params={
                "where": json.dumps({"name": {"$regex": f"^{cleaned}$", "$options": "-i"}}),
                "projection": json.dumps({"name": 1, "source": 1}), "max_results": 5})
    except Exception as exc:
        logger.error(f"RR company name check error: {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR to check the company name - try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="RR could not check the company name - try again")
    items = resp.json().get("_items") or []
    return items[0] if items else None


@router.get("/companies/name-check", summary="Is this company name free in RR? (RR web's Add company check, any case)")
async def check_rr_company_name(
    name: str = Query(..., min_length=1, max_length=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    token = await _resolve_org_rr_token("", db, current_user)
    found = await _rr_company_with_name(name, token)
    return {"available": found is None,
            "existing": {"company_id": str(found.get("_id") or ""), "name": found.get("name") or "",
                         "source": found.get("source")} if found else None}


@router.post("/companies", summary="Create a new company (vehicle provider) directly on RR")
async def create_rr_company(
    body: RrCreateCompanyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    if not body.owner_user_id and not body.new_owner_phone:
        raise HTTPException(status_code=400, detail="Provide either owner_user_id or new_owner_phone")
    if await _rr_company_with_name(body.name, token):       # RR web's check, any case (RR itself refuses exact names only)
        raise HTTPException(status_code=422, detail=_COMPANY_NAME_TAKEN)

    payload = {
        "name": body.name,
        "city": body.city_id,
        "business_type": body.business_type,
        "website_address": "",
        "address_line_1": "",
        "pin": "",
        "logo": None,
        # RR's /add_company only reads "owner"/"new_owner" below when a
        # recognized "source" is present (CRM/Dashboard/Trip/MobileApp) —
        # without it, RR silently attributes the company to whoever's
        # logged in instead of the picked/typed owner. rr_kanpur's own
        # payload omits this and has the same gap; we fix it here.
        # Must be the enum VALUE string ("Mobile App", not the Python
        # member name "MobileApp") — verified against a live RR test call.
        "source": "Mobile App",
    }
    if body.owner_user_id:
        payload["owner"] = body.owner_user_id
    else:
        payload["new_owner"] = {"phone": {"number": body.new_owner_phone}}

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.post(
            f"{settings.RR_API_BASE}/add_company",
            json=payload,
            headers=_json_header(token),
        )
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "adding the company")
    data = resp.json()
    company = data.get("company") if isinstance(data, dict) and "company" in data else data
    return {
        "company_id": str((company or {}).get("_id") or (data.get("_id") if isinstance(data, dict) else "") or ""),
        "name": body.name,
    }


class RrCreateUserRequest(BaseModel):
    rr_token: str | None = None
    name: str
    phone: str


@router.post("/users", summary="Create a new user (driver) directly on RR")
async def create_rr_user(
    body: RrCreateUserRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    # Exactly RR web's Add driver (rrbc-web page-util/add-user userPayload): trimmed name, phone, a random 6-character
    # password, email "" and user_type Driver. The random password matters: RR's login also accepts the stored text as is,
    # so an empty password let anyone sign in to RR with only the driver's phone number (found 2026-12-10).
    payload = {
        "name": body.name.strip(),
        "phone": {"country_phone_code": "91", "number": body.phone},
        "password": "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(6)),
        "email": "",
        # Tags this user as a driver on RR from creation, independent of any
        # trip assignment — lets /users/search filter to drivers only.
        "user_type": "Driver",
    }
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.post(
            f"{settings.RR_API_BASE}/users",
            json=payload,
            headers=_json_header(token),
        )
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "adding the person")
    data = resp.json()
    # The driver is created in RR web only; no row in our drivers table (driver collection dropped, 2026-11-17).
    return {"user_id": str(data.get("_id") or ""), "name": body.name, "phone": body.phone}


# ── Vehicle hire requests (Market Vehicles — Requested → Approved/Rejected) ────
# We just hit a real trip stuck because a hired (third-party) vehicle's owner
# had never approved the hire request — RR's own booking flow refuses to book
# an unapproved market vehicle, surfacing a confusing unrelated error. This
# lets LP/RR-ops review and approve/reject those requests without leaving the
# app. market_vehicles has no self-only access restriction on RR's side
# (unlike /users), so any authenticated RR token can query/act on it.

def _to_rr_datetime_str(iso_str: str) -> str:
    """
    RR's Eve app pins DATE_FORMAT to "%Y-%m-%dT%H:%M:%S" (see rrbc-api/app/settings.py)
    and rejects anything else — including Dart's default `.toIso8601String()` output,
    which appends milliseconds (e.g. "2026-07-24T00:00:00.000") and 404s/422s as
    "must be of datetime type". Reparse and reformat to RR's exact expected format.
    """
    return datetime.fromisoformat(iso_str).strftime("%Y-%m-%dT%H:%M:%S")


class RrCreateHireRequest(BaseModel):
    rr_token: str | None = None
    vehicle_id: str
    owner_user_id: str | None = None
    owner_company_id: str | None = None
    hirer_user_id: str | None = None
    hirer_company_id: str | None = None
    requested_start_date: str | None = None
    requested_end_date: str | None = None


@router.post("/vehicle-hire-requests", summary="Request to hire a vehicle on behalf of any hirer")
async def create_vehicle_hire_request(
    body: RrCreateHireRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    The requester side of RR's vehicle-hire marketplace — mirrors RR web's
    "Hire Market Vehicle" dialog (hire-market-vehicle.component.ts) field for
    field: Vehicle Hire Person (hirer) and Vehicle Owner (lender) are both
    independent search fields, exactly like RR web — not implicitly the
    caller's own org, since a privileged RR session (Admin/CSR/CSR
    Supervisor — see get_vehicle_hire_requests above) can hire on behalf of
    any company, same as RR web's own CSR/Admin dashboard.
    """
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    if bool(body.owner_user_id) == bool(body.owner_company_id):
        raise HTTPException(status_code=400, detail="Provide exactly one of owner_user_id or owner_company_id")
    if bool(body.hirer_user_id) == bool(body.hirer_company_id):
        raise HTTPException(status_code=400, detail="Provide exactly one of hirer_user_id or hirer_company_id")

    owner_id = body.owner_user_id or body.owner_company_id
    hirer_id = body.hirer_user_id or body.hirer_company_id
    if owner_id == hirer_id:
        raise HTTPException(status_code=400, detail="The hiring person and lender must be different. You cannot hire your own vehicle.")

    payload: dict = {"vehicle_id": body.vehicle_id}
    if body.owner_user_id:
        payload["owner_user_id"] = body.owner_user_id
    if body.owner_company_id:
        payload["owner_company_id"] = body.owner_company_id
    if body.hirer_user_id:
        payload["third_party_user_id"] = body.hirer_user_id
    if body.hirer_company_id:
        payload["third_party_company_id"] = body.hirer_company_id
    if body.requested_start_date:
        payload["requested_start_date"] = _to_rr_datetime_str(body.requested_start_date)
    if body.requested_end_date:
        payload["requested_end_date"] = _to_rr_datetime_str(body.requested_end_date)

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.post(
            f"{settings.RR_API_BASE}/market_vehicles",
            json=payload,
            headers=_json_header(token),
        )
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "the hire request")
    data = resp.json()
    return {"market_vehicle_id": str(data.get("_id") or ""), "status": "Requested"}


# RR web's Market Vehicles filter (matdatatable.component.ts, test + prod): "Expired" is in RR's enum and offered by RR
# web, but RR never sets it - the list is empty, as on RR web (kept as RR web, user 2026-12-01; gap R12).
HIRE_STATUSES = ("Requested", "Approved", "Expired", "Rejected", "Terminated")


def _party_label(party: dict | None, missing: str) -> str:
    """RR web's Market Vehicles table text: a company = "name (business type)", a person = "name - (phone)"."""
    if not party:
        return missing
    name = party.get("name") or ""
    if "business_type" in party or party.get("company_functions") is not None:
        btype = party.get("business_type") or ""
        return f"{name} ({btype})" if btype else name
    phone = _extract_phone(party.get("phone")) or party.get("username") or ""
    return f"{name} - ({phone})" if name and phone else (name or phone)


def _hire_item(mv: dict) -> dict:
    vehicle = mv.get("vehicle_id") if isinstance(mv.get("vehicle_id"), dict) else {}
    rc_number = next((i.get("number") or "" for i in (vehicle.get("identities") or [])
                      if i.get("id_name") == "Registration Certificate"), "")
    engine_model = ((vehicle.get("engine") or {}).get("model") or {}).get("name") or ""
    owner_company = mv.get("owner_company_id") if isinstance(mv.get("owner_company_id"), dict) else None
    owner_user = mv.get("owner_user_id") if isinstance(mv.get("owner_user_id"), dict) else None
    hirer_company = mv.get("third_party_company_id") if isinstance(mv.get("third_party_company_id"), dict) else None
    hirer_user = mv.get("third_party_user_id") if isinstance(mv.get("third_party_user_id"), dict) else None
    owner = owner_company or owner_user
    hirer = hirer_company or hirer_user
    return {
        "market_vehicle_id": str(mv.get("_id") or ""),
        "vehicle_number": rc_number,
        "vehicle_model": engine_model,
        "owner_name": (owner or {}).get("name") or "",
        "hirer_name": (hirer or {}).get("name") or "",
        "owner_label": _party_label(owner, "Owner Not Linked"),
        "hirer_label": _party_label(hirer, "Hiring Person Not Found"),
        "requested_start_date": mv.get("requested_start_date"),
        "requested_end_date": mv.get("requested_end_date"),
        "approved_start_date": mv.get("approved_start_date"),
        "approved_end_date": mv.get("approved_end_date"),
        "termination_date": mv.get("termination_date"),
        "status": mv.get("status") or "",
    }


@router.get("/vehicle-hire-requests", summary="Vehicle hire requests of every status (RR web's Market Vehicles table)")
async def get_vehicle_hire_requests(
    status: str = Query("All", description="All | Requested | Approved | Rejected | Terminated"),
    rr_token: str = Query("", description="LP's RR session token"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """RR web's Market Vehicles table (list.component.ts + matdatatable status filter, user 2026-11-28): every hire
    record, newest first, optionally one status. RR's `market_vehicles` has no company-level restriction for
    Admin / CSR / CSR Supervisor sessions; review / terminate defer to RR's own authorization."""
    _require_rr_session_role(current_user, db)
    if status != "All" and status not in HIRE_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be All or one of {', '.join(HIRE_STATUSES)}")
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    params = {
        "sort": json.dumps([("_created", -1)]),
        "embedded": json.dumps({"vehicle_id": 1, "vehicle_id.engine.model": 1, "owner_company_id": 1,
                                "owner_user_id": 1, "third_party_company_id": 1, "third_party_user_id": 1}),
        "max_results": 300,
    }
    if status != "All":
        params["where"] = json.dumps({"status": status})
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.get(f"{settings.RR_API_BASE}/market_vehicles", params=params, headers=headers)
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR API error {resp.status_code}: {resp.text[:300]}")
    return {"items": [_hire_item(mv) for mv in resp.json().get("_items", [])]}


# ── Vehicle RC search + hire history (read-only reference on Hire Vehicle) ─────

@router.get("/vehicles/search-by-rc", summary="Search RR vehicles by RC number prefix")
async def search_vehicles_by_rc(
    q: str = Query(..., min_length=2, description="RC number prefix, e.g. RJ14"),
    rr_token: str = Query("", description="LP's RR session token"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Powers the RC-number autocomplete on the Hire Vehicle screen's read-only
    history lookup. RC number isn't a top-level field on RR's `vehicles`
    resource — it lives inside `identities[]` as
    {id_name: "Registration Certificate", number: "..."}, same as driver
    DL/Aadhaar — so this needs an $elemMatch, not a plain field regex.
    """
    _require_rr_session_role(current_user, db)
    q = _clean_rc_query(q)
    if len(q) < 2:
        return {"items": []}
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    where = json.dumps({
        "identities": {"$elemMatch": {
            "id_name": "Registration Certificate",
            "number": {"$regex": _rc_prefix_regex(q), "$options": "i"},
        }}
    })
    embedded = json.dumps({"engine.model": 1, "created_by": 1, "created_by_company": 1})
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/vehicles",
                params={"where": where, "embedded": embedded, "max_results": 20},
                headers=headers,
            )
    except Exception as exc:
        logger.error(f"RR vehicle RC search error: {exc}")
        return {"items": []}
    if resp.status_code != 200:
        return {"items": []}

    items = []
    for v in resp.json().get("_items", []):
        rc_number = ""
        for ident in (v.get("identities") or []):
            if ident.get("id_name") == "Registration Certificate":
                rc_number = ident.get("number") or ""
                break
        if not rc_number:
            continue
        engine_model = ((v.get("engine") or {}).get("model") or {}).get("name") or ""
        owner = v.get("created_by_company") if isinstance(v.get("created_by_company"), dict) else None
        if not owner:
            owner = v.get("created_by") if isinstance(v.get("created_by"), dict) else {}
        items.append({
            "vehicle_id": str(v.get("_id") or ""),
            "rc_number": rc_number,
            "model": engine_model,
            "owner_name": (owner or {}).get("name") or "",
        })
    return {"items": items}


@router.get("/vehicles/{vehicle_id}/hire-history", summary="Full hire history for one vehicle (any status) — read-only")
async def get_vehicle_hire_history(
    vehicle_id: str,
    rr_token: str = Query("", description="LP's RR session token"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Read-only reference lookup for the Hire Vehicle screen — every hire ever
    recorded for one specific vehicle (Requested/Approved/Terminated/
    everything), unlike get_vehicle_hire_requests above which is scoped to
    pending requests marketplace-wide. Mirrors what RR web's own CSR/Admin
    "Market Vehicles" table shows when filtered to one RC number.
    """
    _require_rr_session_role(current_user, db)
    token = await _resolve_org_rr_token(rr_token, db, current_user)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    embedded = json.dumps({
        "vehicle_id": 1,
        "vehicle_id.engine.model": 1,
        "owner_company_id": 1,
        "owner_user_id": 1,
        "third_party_company_id": 1,
        "third_party_user_id": 1,
    })
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
            resp = await client.get(
                f"{settings.RR_API_BASE}/market_vehicles",
                params={
                    "where": json.dumps({"vehicle_id": vehicle_id}),
                    "sort": json.dumps([("_created", -1)]),
                    "embedded": embedded,
                    "max_results": 100,
                },
                headers=headers,
            )
    except Exception as exc:
        logger.error(f"RR vehicle hire history error: {exc}")
        return {"items": []}
    if resp.status_code != 200:
        return {"items": []}

    items = []
    for mv in resp.json().get("_items", []):
        vehicle = mv.get("vehicle_id") if isinstance(mv.get("vehicle_id"), dict) else {}
        rc_number = ""
        for ident in (vehicle.get("identities") or []):
            if ident.get("id_name") == "Registration Certificate":
                rc_number = ident.get("number") or ""
                break
        engine_model = ((vehicle.get("engine") or {}).get("model") or {}).get("name") or ""

        owner = mv.get("owner_company_id") if isinstance(mv.get("owner_company_id"), dict) else None
        if not owner:
            owner = mv.get("owner_user_id") if isinstance(mv.get("owner_user_id"), dict) else {}
        hirer = mv.get("third_party_company_id") if isinstance(mv.get("third_party_company_id"), dict) else None
        if not hirer:
            hirer = mv.get("third_party_user_id") if isinstance(mv.get("third_party_user_id"), dict) else {}

        items.append({
            "market_vehicle_id": str(mv.get("_id") or ""),
            "rc_number": rc_number,
            "model": engine_model,
            "owner_name": (owner or {}).get("name") or "",
            "owner_phone": _extract_phone((owner or {}).get("phone")),
            "contractor_name": (hirer or {}).get("name") or "",
            "contractor_phone": _extract_phone((hirer or {}).get("phone")),
            "contractor_business_type": (hirer or {}).get("business_type") or "",
            "requested_start_date": mv.get("requested_start_date"),
            "requested_end_date": mv.get("requested_end_date"),
            "approved_start_date": mv.get("approved_start_date"),
            "approved_end_date": mv.get("approved_end_date"),
            "termination_date": mv.get("termination_date"),
            "status": mv.get("status") or "",
        })
    return {"items": items}


class RrReviewHireRequest(BaseModel):
    rr_token: str | None = None
    status: str  # "Approved" | "Rejected"
    approved_start_date: str | None = None
    approved_end_date: str | None = None


class RrTerminateHireRequest(BaseModel):
    rr_token: str | None = None
    termination_date: str


@router.post("/vehicle-hire-requests/{market_vehicle_id}/terminate", summary="Terminate a vehicle hire (RR decides)")
async def terminate_vehicle_hire_request(
    market_vehicle_id: str,
    body: RrTerminateHireRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """RR web's "Terminate" dialog (terminate-market-vehicle-service.component.ts): RR's
    `terminate_market_vehicle_request` with market_vehicle_id + termination_date. RR decides (e.g. "Vehicle cannot
    be terminated because it is booked in Trip.") and its message is passed on as is."""
    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    payload = {"market_vehicle_id": market_vehicle_id, "termination_date": _to_rr_datetime_str(body.termination_date)}
    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        # RR decides every terminate, as RR web (user 2026-12-01: follow RR fully). RR refuses while the hirer's
        # booking is past Vehicle Booking; at Vehicle Booking it ends the hire and leaves the trip booked - both kept as
        # RR does (gaps marked in md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 12, R6 / R8).
        resp = await client.post(f"{settings.RR_API_BASE}/terminate_market_vehicle_request", json=payload,
                                 headers=_json_header(token))
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "the termination")
    return {"market_vehicle_id": market_vehicle_id, "status": "Terminated"}


@router.post("/vehicle-hire-requests/{market_vehicle_id}/review", summary="Approve or reject a vehicle hire request")
async def review_vehicle_hire_request(
    market_vehicle_id: str,
    body: RrReviewHireRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.models import UserOrganization
    from app.services.rr_org_token_service import get_org_rr_token

    _require_rr_session_role(current_user, db)
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == "active",
    ).first()
    if not user_org:
        raise HTTPException(status_code=403, detail="User must be in an active organization")
    token = body.rr_token or await get_org_rr_token(user_org.organization, db)
    if not token:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")

    if body.status not in ("Approved", "Rejected"):
        raise HTTPException(status_code=400, detail="status must be 'Approved' or 'Rejected'")
    if body.status == "Approved" and not (body.approved_start_date and body.approved_end_date):
        raise HTTPException(status_code=400, detail="approved_start_date and approved_end_date are required to approve")

    # No ownership check here — RR's own market_vehicles access control
    # (allowed_roles: RolesAllowedWithAndForUser, rrbc-api/app/enum_directory.py)
    # already lets Admin/CSR/CSR Supervisor RR sessions review ANY request
    # regardless of company (confirmed live: a CSR test session successfully
    # rejected a request for a vehicle owned by a company it has no relation
    # to). A plain "User"-role RR session is restricted by RR itself via
    # Eve's auth_field self-ownership check, so RR's own review_market_vehicle_request
    # call below is the real authority — we just forward whatever it decides.
    payload = {"market_vehicle_id": market_vehicle_id, "status": body.status}
    if body.status == "Approved":
        payload["approved_start_date"] = _to_rr_datetime_str(body.approved_start_date)
        payload["approved_end_date"] = _to_rr_datetime_str(body.approved_end_date)

    async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=15) as client:
        resp = await client.post(
            f"{settings.RR_API_BASE}/review_market_vehicle_request",
            json=payload,
            headers=_json_header(token),
        )
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, "the review")
    return {"market_vehicle_id": market_vehicle_id, "status": body.status}
