"""
Trips API
Endpoints for managing trips — accessible by both fleet_manager and load_owner roles.
"""

import re
import random
import string
from typing import Optional, List, Union
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

import json
import uuid as _uuid_module
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.core.rr_time import from_form
from app.database import get_db, SessionLocal
from app.dependencies import get_current_user
from app.models import User, UserOrganization
from app.models.trip import Trip
from app.models.role import Role
from app.models.driver import Driver
from app.models.tracking import DriverLocation
from app.services import fcm_service, rr_change_marks
from app.services.gap_trail_service import TrailPing, build_trail_gaps, gaps_tracked_elsewhere
from app.services.rr_booking_service import check_booking_amount
from app.services.stage1_document_service import refresh_stage1_numbers, save_stage1_document
from app.services.trip_document_service import save_loading_slip, save_trip_document, save_trip_document_list
from app.services.upload_storage import describe_upload, write_disk_copy

router = APIRouter()


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _apply_attributions(trip, touched_keys, current_user, role_key: str) -> None:
    """Persist per-field attributions on the trip row.

    LP worker → sets field_key → username for every touched field.
    LP owner / super_admin → removes attribution for every touched field
                             (they're correcting work, so no worker credit shown).
    """
    keys = list(touched_keys) if not isinstance(touched_keys, list) else touched_keys
    if not keys:
        return
    existing = dict(trip.field_attributions or {})
    if role_key in ('logistic_partner', 'super_admin'):
        for key in keys:
            existing.pop(key, None)
    else:
        for key in keys:
            existing[key] = current_user.username
    trip.field_attributions = existing


def _draft_flush_attributions(trip, current_user, role_key: str) -> None:
    """Before clearing draft_data on submit, flush its attributions into field_attributions."""
    draft = trip.draft_data
    if not draft or not isinstance(draft, dict):
        return
    draft_attrs = draft.get('attributions', {})
    if draft_attrs:
        _apply_attributions(trip, list(draft_attrs.keys()), current_user, role_key)


def _get_user_org(current_user: User, db: Session) -> UserOrganization:
    user_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == current_user.id,
        UserOrganization.status == 'active'
    ).first()
    if not user_org:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User must be in an active organization"
        )
    return user_org


def _get_role_key(user_org: UserOrganization, db: Session) -> str:
    role = db.query(Role).filter(Role.id == user_org.role_id).first()
    return role.role_key if role else ''


def _parse_uuid(value: Optional[str]):
    """Return a UUID object from a string, or None if blank/invalid."""
    if not value:
        return None
    try:
        return _uuid_module.UUID(value)
    except (ValueError, AttributeError):
        return None


def _driver_has_open_trip(db: Session, driver_id, exclude_trip_id=None) -> bool:
    """True if `driver_id` already has another trip that's ongoing and not yet
    past Stage 5 (POD) — i.e. still needs tracking. Used to stop a driver being
    double-booked onto two open trips at once."""
    driver_uuid = _parse_uuid(driver_id) if isinstance(driver_id, str) else driver_id
    if not driver_uuid:
        return False
    query = db.query(Trip).filter(
        Trip.driver_id == driver_uuid,
        Trip.status == 'ongoing',
        ~Trip.is_stage5_complete,
        ~Trip.driver_tracking_stopped,
    )
    if exclude_trip_id:
        exclude_uuid = _parse_uuid(exclude_trip_id) if isinstance(exclude_trip_id, str) else exclude_trip_id
        query = query.filter(Trip.id != exclude_uuid)
    return query.first() is not None


def _generate_trip_number(db: Session) -> str:
    """Generate a unique RR-XXXXX trip number."""
    for _ in range(10):
        suffix = ''.join(random.choices(string.digits, k=5))
        trip_number = f"RR-{suffix}"
        if not db.query(Trip).filter(Trip.trip_number == trip_number).first():
            return trip_number
    raise HTTPException(status_code=500, detail="Could not generate unique trip number")


# ─── Schemas ─────────────────────────────────────────────────────────────────

class TripCreate(BaseModel):
    bilty_number: Optional[str] = None
    origin: str
    origin_sub: Optional[str] = None
    destination: str
    destination_sub: Optional[str] = None
    load_item: str
    weight: Optional[str] = None
    trip_amount: Optional[float] = None
    invoice_number: Optional[str] = None
    vehicle_id: Optional[str] = None
    driver_id: Optional[str] = None
    load_owner_org_id: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    # RR sync fields
    origin_rr_city_id: Optional[str] = None
    destination_rr_city_id: Optional[str] = None
    material_rr_id: Optional[str] = None
    weight_value: Optional[float] = None
    weight_unit: Optional[str] = None
    invoice_value: Optional[float] = None
    # RR party fields
    consignor_rr_company_id: Optional[str] = None
    consignee_rr_company_id: Optional[str] = None
    rr_ops_user_id: Optional[str] = None
    vehicle_body_type: Optional[str] = None
    # RR consignor/consignee details
    consignor_name:  Optional[str] = None
    consignor_gstin: Optional[str] = None
    consignee_name:  Optional[str] = None
    consignee_gstin: Optional[str] = None
    # Pickup address
    pickup_address_line1: Optional[str] = None
    pickup_address_line2: Optional[str] = None
    pickup_pin:           Optional[str] = None
    pickup_no_entry_zone: Optional[bool] = None
    # Unload address
    unload_address_line1: Optional[str] = None
    unload_address_line2: Optional[str] = None
    unload_pin:           Optional[str] = None
    unload_no_entry_zone: Optional[bool] = None
    depot_code:           Optional[str] = None
    # Parcel info
    parcel_description: Optional[str]  = None
    part_load:          Optional[bool] = None
    # Vehicle requirements
    axle_type:        Optional[str]   = None
    number_of_wheels: Optional[int]   = None
    expected_freight: Optional[float] = None
    # Vehicle number — manually entered reg. number (e.g. UP32AB1234), for display/storage
    vehicle_number: Optional[str] = None
    # Directly selected RR vehicle ObjectId from the vehicle picker; skips lookup at sync time
    rr_vehicle_id: Optional[str] = None
    # Driver's RR user ObjectId (from vehicle crew); skips driver lookup at sync time
    rr_driver_id: Optional[str] = None
    # Vehicle provider — either supply the resolved RR ObjectId directly,
    # or supply transporter_phone to auto-resolve via GET /users/get_user_by_phone
    transporter_rr_company_id: Optional[str] = None
    # ...or the truck owner when he is a PERSON with no company (RR user id; RR web books him with participant_user_id)
    transporter_rr_user_id:    Optional[str] = Field(None, min_length=24, max_length=24)
    transporter_phone:         Optional[str] = None
    # LP offline bid / offer price for vehicle provider (used as booking_amount in RR create_trip)
    booking_amount: Optional[float] = None
    # + New Trip on an earlier date: RR's trip-level back date (RR web's "Date of parcel creation", max = now;
    # create_trip back_entry_date). Empty = now. User 2026-12-01.
    rr_back_entry_date: Optional[datetime] = None
    # If provided, immediately sync to RR (POST /trips + POST /parcels)
    rr_token: Optional[str] = None

    @field_validator("booking_amount")
    @classmethod
    def _booking_amount_as_rr_web(cls, v):
        return check_booking_amount(v)

    @field_validator("rr_back_entry_date")
    @classmethod
    def _back_date_not_in_future(cls, v):
        if v is not None:
            now = datetime.now(timezone.utc)
            if (v if v.tzinfo else v.replace(tzinfo=timezone.utc)) > now:
                raise ValueError("The trip date can't be in the future, as in RR web.")
        return v


class TripUpdate(BaseModel):
    bilty_number: Optional[str] = None
    origin: Optional[str] = None
    origin_sub: Optional[str] = None
    destination: Optional[str] = None
    destination_sub: Optional[str] = None
    load_item: Optional[str] = None
    weight: Optional[str] = None
    trip_amount: Optional[float] = None
    invoice_number: Optional[str] = None
    vehicle_id: Optional[str] = None
    driver_id: Optional[str] = None
    status: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    # RR sync fields
    origin_rr_city_id: Optional[str] = None
    destination_rr_city_id: Optional[str] = None
    material_rr_id: Optional[str] = None
    weight_value: Optional[float] = None
    weight_unit: Optional[str] = None
    invoice_value: Optional[float] = None
    # RR party fields
    consignor_rr_company_id: Optional[str] = None
    consignee_rr_company_id: Optional[str] = None
    rr_ops_user_id: Optional[str] = None
    vehicle_body_type: Optional[str] = None
    # RR consignor/consignee details
    consignor_name:  Optional[str] = None
    consignor_gstin: Optional[str] = None
    consignee_name:  Optional[str] = None
    consignee_gstin: Optional[str] = None
    # Pickup address
    pickup_address_line1: Optional[str] = None
    pickup_address_line2: Optional[str] = None
    pickup_pin:           Optional[str] = None
    pickup_no_entry_zone: Optional[bool] = None
    # Unload address
    unload_address_line1: Optional[str] = None
    unload_address_line2: Optional[str] = None
    unload_pin:           Optional[str] = None
    unload_no_entry_zone: Optional[bool] = None
    depot_code:           Optional[str] = None
    # Parcel info
    parcel_description: Optional[str]  = None
    part_load:          Optional[bool] = None
    # Vehicle requirements
    axle_type:        Optional[str]   = None
    number_of_wheels: Optional[int]   = None
    expected_freight: Optional[float] = None


def _like_escape(text: str) -> str:
    """Escape LIKE wildcards so a typed '%' or '_' is matched literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/trips")
def list_trips(
    status_filter: Optional[str] = Query(None, alias="status"),
    rr_only: bool = Query(False),
    rr_web: bool = Query(False),
    q: Optional[str] = Query(None, max_length=60),
    bilty: Optional[str] = Query(None, max_length=60),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    List trips visible to the current user.
    - fleet_manager: sees all trips for their organisation
    - load_owner:  sees trips where load_owner_org_id == their org
    """
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    query = db.query(Trip)
    driver = None

    if role_key in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
        query = query.filter(Trip.organization_id == user_org.organization_id)
    elif role_key == 'load_owner':
        query = query.filter(Trip.load_owner_org_id == user_org.organization_id)
    elif role_key in ('driver', 'independent_user'):
        # LP-added drivers get role_key='driver' (driver_service.py), but a
        # self-registered driver's UserOrganization row is created with
        # role_key='independent_user' (profile_service.py's driver signup
        # path deliberately reuses that role) — so this branch must key off
        # having a linked Driver record, not role_key alone, or self-
        # registered drivers would silently fall into the generic org-wide
        # `else` below and see zero trips (Trip.organization_id == None
        # never matches). A plain independent_user with no Driver row still
        # correctly falls through to that same `else`.
        driver = db.query(Driver).filter(Driver.user_id == current_user.id).first()
        if driver:
            query = query.filter(Trip.driver_id == driver.id)
        else:
            query = query.filter(Trip.organization_id == user_org.organization_id)
    else:
        query = query.filter(Trip.organization_id == user_org.organization_id)

    if status_filter:
        statuses = [s.strip() for s in status_filter.split(',') if s.strip()]
        if len(statuses) == 1:
            query = query.filter(Trip.status == statuses[0])
        elif len(statuses) > 1:
            query = query.filter(Trip.status.in_(statuses))

    # Records is an explicit LP/RR-ops archive action (long-press → Move to
    # Records → confirm) via POST .../move-to-records, never automatic —
    # finishing Stage 5 sync must NOT by itself move a trip here. Reaching
    # "fully synced" (current_stage >= 5 and rr_sync_status == 'pod_synced')
    # used to be treated as equivalent to archived, which silently dropped a
    # trip out of the fleet-status list and into Records the moment either
    # sync button finished Stage 5 — moved_to_records_at is the only signal
    # that should gate this.
    if rr_only:
        query = query.filter(
            Trip.rr_trip_id.isnot(None),
            Trip.rr_trip_id != '',
            Trip.moved_to_records_at.isnot(None),
        )

    if rr_web:
        # Fleet status: stays here regardless of sync completeness — only an
        # explicit Move to Records removes it from this list. consignor_name
        # is a free-text display field independent of consignor_rr_company_id
        # (the field RR's own create_trip actually needs) — gating visibility
        # on it let a fully valid, RR-booked trip go permanently invisible
        # here just because that text box was left blank (incident: trip
        # rlplwmz4063 / RR-03625, 2026-08-27).
        query = query.filter(
            Trip.moved_to_records_at.is_(None),
        )

    # Dashboard search boxes: case-insensitive "contains" on either trip number, or on the Stage 4
    # bilty number. Done here so a search reaches trips older than the page the app loaded.
    if q and q.strip():
        term = f"%{_like_escape(q.strip())}%"
        query = query.filter(or_(
            Trip.trip_number.ilike(term, escape="\\"),
            Trip.rr_trip_number.ilike(term, escape="\\"),
        ))
    if bilty and bilty.strip():
        query = query.filter(Trip.s4_bilty_number.ilike(f"%{_like_escape(bilty.strip())}%", escape="\\"))

    total = query.count()
    # The dashboards also list cancelled trips (marked Cancelled, user 2026-11-24); their header counts active ones.
    active_total = query.filter(Trip.status != 'cancelled').count() if status_filter and 'cancelled' in status_filter else total
    trips = query.order_by(Trip.created_at.desc()).offset(offset).limit(limit).all()

    # Piggyback the "turn on location" follow-up reminder on this endpoint —
    # it's the same 30s poll syncDriverTrackingToActiveTrip already rides
    # (driver_dashboard_screen.dart), and there's no scheduler in this
    # codebase to do it any other way. maybe_send_location_reminder
    # rate-limits itself, so this is safe to check on every call.
    if driver:
        active_trip = next(
            (t for t in trips
             if t.status == 'ongoing' and not t.is_stage5_complete and not t.driver_tracking_stopped),
            None
        )
        if active_trip:
            from app.services.driver_link_service import maybe_send_location_reminder
            maybe_send_location_reminder(driver, active_trip, db)

    return {
        "total": total,
        "active_total": active_total,
        "trips": _enrich_bulk(trips, db),
    }


@router.get("/trips/transporter/assigned", status_code=200)
def get_transporter_trips_early(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get all trips assigned to the current transporter user."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key != 'transporter':
        raise HTTPException(status_code=403, detail="Transporter access only.")

    trips = db.query(Trip).filter(
        Trip.transporter_user_id == current_user.id,
        Trip.status != 'cancelled',
    ).order_by(Trip.created_at.desc()).all()

    return {"success": True, "trips": _enrich_bulk(trips, db)}


@router.get("/trips/driver-account-check")
async def check_driver_account(
    rr_driver_id: str = Query(...),
    exclude_trip_id: Optional[str] = Query(None, description="Reassign: the trip being changed (not counted as busy)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Pure lookup, no trip touched: does this RR driver have a matching local
    RR4 account (so GPS tracking will be possible once they're assigned), and
    if so, are they already busy on another open trip (so tracking would still
    fail to link even though the account exists)? Used by Create Trip to warn
    the dispatcher inline, right after driver selection — non-blocking, trip
    creation proceeds either way."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin', 'lp_rr_operations'):
        raise HTTPException(status_code=403, detail="Access denied")

    from app.services.rr_org_token_service import get_org_rr_token
    rr_token = await get_org_rr_token(user_org.organization, db)
    if not rr_token:
        return {"has_local_account": None, "driver_busy_elsewhere": None}

    from app.services.driver_link_service import resolve_local_driver
    lookup_ok, matched = await resolve_local_driver(rr_driver_id, rr_token, db)
    if not lookup_ok:
        return {"has_local_account": None, "driver_busy_elsewhere": None}
    if not matched or matched.user_id is None:
        # No RR4 app account (a driver collected from RR has a local record but no app): no tracking possible,
        # so no "busy on another open trip" warning either (user, 2026-11-14).
        return {"has_local_account": False, "driver_busy_elsewhere": None, "busy_trip_number": None}
    from app.services.driver_link_service import other_open_trips
    exclude = _parse_uuid(exclude_trip_id) if exclude_trip_id else None
    busy = other_open_trips(db, matched.id, exclude) if exclude else \
        db.query(Trip).filter(Trip.driver_id == matched.id, Trip.status == 'ongoing', ~Trip.is_stage5_complete,
                              ~Trip.driver_tracking_stopped).all()
    return {"has_local_account": True, "driver_busy_elsewhere": bool(busy),
            "busy_trip_number": busy[0].trip_number if busy else None}


@router.get("/trips/{trip_id}")
def get_trip(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get a single trip by ID (both roles)."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    trip = db.query(Trip).filter(Trip.id == trip_id).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    # Access check
    if role_key in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
        if str(trip.organization_id) != str(user_org.organization_id):
            raise HTTPException(status_code=403, detail="Access denied")
    elif role_key == 'load_owner':
        if str(trip.load_owner_org_id) != str(user_org.organization_id):
            raise HTTPException(status_code=403, detail="Access denied")
    elif role_key in ('driver', 'independent_user'):
        driver = db.query(Driver).filter(Driver.user_id == current_user.id).first()
        if not driver or trip.driver_id != driver.id:
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        if str(trip.organization_id) != str(user_org.organization_id):
            raise HTTPException(status_code=403, detail="Access denied")

    return _enrich(trip, db)


@router.post("/trips", status_code=201)
async def create_trip(
    body: TripCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a trip. Only fleet_manager / super_admin can create trips."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    if role_key not in ('logistic_partner', 'super_admin', 'lp_rr_operations'):
        raise HTTPException(
            status_code=403,
            detail="Only fleet managers can create trips"
        )

    if body.driver_id and _driver_has_open_trip(db, body.driver_id):
        raise HTTPException(status_code=400, detail="Driver already has an open trip")

    trip = Trip(
        trip_number=_generate_trip_number(db),
        bilty_number=body.bilty_number,
        origin=body.origin,
        origin_sub=body.origin_sub,
        destination=body.destination,
        destination_sub=body.destination_sub,
        load_item=body.load_item,
        weight=body.weight,
        trip_amount=body.trip_amount,
        invoice_number=body.invoice_number,
        status='ongoing',
        organization_id=user_org.organization_id,
        load_owner_org_id=body.load_owner_org_id,
        vehicle_id=body.vehicle_id,
        driver_id=body.driver_id,
        created_by=current_user.id,
        start_date=body.start_date,
        end_date=body.end_date,
        origin_rr_city_id=body.origin_rr_city_id,
        destination_rr_city_id=body.destination_rr_city_id,
        material_rr_id=body.material_rr_id,
        weight_value=body.weight_value,
        weight_unit=body.weight_unit,
        invoice_value=body.invoice_value,
        consignor_rr_company_id=body.consignor_rr_company_id or None,
        consignee_rr_company_id=body.consignee_rr_company_id or None,
        rr_ops_user_id=_parse_uuid(body.rr_ops_user_id),
        vehicle_body_type=body.vehicle_body_type or None,
        consignor_name=body.consignor_name or None,
        consignor_gstin=body.consignor_gstin or None,
        consignee_name=body.consignee_name or None,
        consignee_gstin=body.consignee_gstin or None,
        pickup_address_line1=body.pickup_address_line1 or None,
        pickup_address_line2=body.pickup_address_line2 or None,
        pickup_pin=body.pickup_pin or None,
        pickup_no_entry_zone=body.pickup_no_entry_zone,
        unload_address_line1=body.unload_address_line1 or None,
        unload_address_line2=body.unload_address_line2 or None,
        unload_pin=body.unload_pin or None,
        unload_no_entry_zone=body.unload_no_entry_zone,
        depot_code=body.depot_code or None,
        parcel_description=body.parcel_description or None,
        part_load=body.part_load or False,
        vehicle_number=body.vehicle_number.strip().upper() if body.vehicle_number else None,
        rr_vehicle_id=body.rr_vehicle_id or None,
        rr_driver_id=body.rr_driver_id or None,
        axle_type=body.axle_type or None,
        number_of_wheels=body.number_of_wheels,
        expected_freight=body.expected_freight,
        booking_amount=body.booking_amount,
        rr_back_entry_date=body.rr_back_entry_date,
        transporter_rr_company_id=body.transporter_rr_company_id or None,
        # a company wins; the person is kept only for a truck owner with no company
        transporter_rr_user_id=None if body.transporter_rr_company_id else (body.transporter_rr_user_id or None),
    )
    db.add(trip)
    db.commit()
    db.refresh(trip)

    # Direct LP-picked driver assignment (as opposed to the RR-auto-link flow
    # in driver_link_service.link_driver_to_trip, used for RR-sourced trips)
    # was previously completely silent — no "new trip assigned" push, no
    # location-reminder check. Reuse the same notification helpers here so
    # both assignment paths behave identically.
    if trip.driver_id:
        assigned_driver = db.query(Driver).filter(Driver.id == trip.driver_id).first()
        if assigned_driver:
            from app.services.driver_link_service import (
                _notify_driver_assigned, maybe_send_location_reminder,
            )
            _notify_driver_assigned(assigned_driver, trip)
            maybe_send_location_reminder(assigned_driver, trip, db)

    # RR token: use the caller's if supplied, else fall back to the org's own
    # auto-refreshing RR session — so creating a trip never needs a fresh
    # interactive RR login, same as complete-trip/sync/reassign-driver.
    from app.services.rr_org_token_service import get_org_rr_token
    rr_token = body.rr_token or await get_org_rr_token(user_org.organization, db)

    # ── Resolve vehicle_provider_id via transporter phone ─────────────────────
    # If a phone number was supplied and we don't already have the RR company ID,
    # look it up from RR now so it's ready for Stage 0 sync later.
    if body.transporter_phone and not trip.transporter_rr_company_id and not trip.transporter_rr_user_id and rr_token:
        import httpx
        from app.config import settings
        raw = body.transporter_phone.strip().lstrip("+")
        phone_10 = raw[-10:] if len(raw) >= 10 else raw
        if phone_10.isdigit():
            try:
                async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=10) as client:
                    resp = await client.get(
                        f"{settings.RR_API_BASE}/users/get_user_by_phone",
                        params={"phone_number": phone_10, "username": phone_10},
                        headers={"Authorization": f"Bearer {rr_token}"},
                    )
                if resp.status_code == 200:
                    company_id = resp.json().get("company_id")
                    if company_id:
                        trip.transporter_rr_company_id = str(company_id)
                        db.commit()
                        db.refresh(trip)
            except Exception:
                pass  # non-fatal — Stage 0 sync will retry

    # If a token was resolved (caller's or the org's), immediately call POST /create_trip on RR
    if rr_token:
        from app.config import settings
        if settings.RR_SYNC_ENABLED:
            from app.api.v1.rr_sync import _do_create_trip_in_rr
            try:
                await _do_create_trip_in_rr(trip, rr_token, db, user=current_user, role_key=role_key,
                                            org_id=user_org.organization_id)
            except Exception as exc:
                trip.rr_sync_status = "failed"
                trip.rr_sync_error  = str(exc)[:500]
                db.commit()
            db.refresh(trip)

    return _enrich(trip, db)


@router.patch("/trips/{trip_id}")
def update_trip(
    trip_id: str,
    body: TripUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update a trip. Only fleet_manager / super_admin can update trips."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    if role_key not in ('logistic_partner', 'super_admin'):
        raise HTTPException(status_code=403, detail="Only fleet managers can update trips")

    trip = db.query(Trip).filter(
        Trip.id == trip_id,
        Trip.organization_id == user_org.organization_id
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    update_fields = body.model_dump(exclude_unset=True)
    new_driver_id = update_fields.get('driver_id')
    if new_driver_id and str(new_driver_id) != str(trip.driver_id) and \
            _driver_has_open_trip(db, new_driver_id, exclude_trip_id=trip.id):
        raise HTTPException(status_code=400, detail="Driver already has an open trip")

    old_driver_id = trip.driver_id

    for field, value in update_fields.items():
        if field == 'rr_ops_user_id':
            setattr(trip, field, _parse_uuid(value))
        else:
            setattr(trip, field, value)

    db.commit()
    db.refresh(trip)

    # Same as create_trip: a direct LP driver reassignment was previously
    # silent — no push, no location-reminder check. Only fire on a genuine
    # change, not every unrelated PATCH to this trip. Also fires the same
    # silent instant-refresh nudge link_driver_to_trip's auto-link path
    # already sends (driver_link_service.py) — the two paths must behave
    # identically, since a driver shouldn't wait ~30s to see a manually
    # assigned trip just because it wasn't RR-web's auto-link that did it.
    if 'driver_id' in update_fields and str(trip.driver_id) != str(old_driver_id):
        from app.services.driver_link_service import (
            _notify_driver_assigned, _nudge_driver_refresh, maybe_send_location_reminder,
        )
        if trip.driver_id:
            assigned_driver = db.query(Driver).filter(Driver.id == trip.driver_id).first()
            if assigned_driver:
                _notify_driver_assigned(assigned_driver, trip)
                _nudge_driver_refresh(assigned_driver, trip)
                maybe_send_location_reminder(assigned_driver, trip, db)
        if old_driver_id:
            old_driver = db.query(Driver).filter(Driver.id == old_driver_id).first()
            if old_driver:
                _nudge_driver_refresh(old_driver, trip)

    return _enrich(trip, db)


@router.get("/trips/{trip_id}/vehicle-location")
def get_trip_vehicle_location(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Get the current GPS location of the vehicle assigned to this trip.
    Both fleet_manager and load_owner can call this to locate the trip on a map.
    """
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    trip = db.query(Trip).filter(Trip.id == trip_id).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    # Access check
    org_id_str = str(user_org.organization_id)
    if role_key == 'load_owner':
        if str(trip.load_owner_org_id) != org_id_str:
            raise HTTPException(status_code=403, detail="Access denied")
    elif role_key in ('driver', 'independent_user'):
        # A driver (self-registered ones have no organization at all — see
        # the same driver/independent_user duality handled in list_trips)
        # can only ever look up their OWN linked trip, never an org match.
        driver = db.query(Driver).filter(Driver.user_id == current_user.id).first()
        if not driver or trip.driver_id != driver.id:
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        if str(trip.organization_id) != org_id_str:
            raise HTTPException(status_code=403, detail="Access denied")

    # No local Driver linked to this trip yet (never registered on RR4, or
    # not yet phone-matched) — graceful "not available", not an error. Most
    # trips created via the RR-picker flow never set the local vehicle_id
    # FK either, so this must key off driver_id, not vehicle_id.
    driver_id = str(trip.driver_id) if trip.driver_id else None
    if not driver_id:
        return {
            "trip_id": trip_id,
            "trip_number": trip.trip_number,
            "vehicle_id": str(trip.vehicle_id) if trip.vehicle_id else None,
            "driver_id": None,
            "has_location": False,
            "message": "No driver linked to this trip yet",
        }

    # LP/RR-ops manually released this driver from this specific trip early
    # (see POST /trips/{trip_id}/stop-tracking) — blank this trip's own map,
    # even though the driver may still be actively tracked on whatever new
    # trip they've since been assigned to (a different Trip row).
    if trip.driver_tracking_stopped:
        return {
            "trip_id": trip_id,
            "trip_number": trip.trip_number,
            "vehicle_id": str(trip.vehicle_id) if trip.vehicle_id else None,
            "driver_id": driver_id,
            "has_location": False,
            "message": "Tracking stopped for this trip",
        }

    # Get the driver's location status — distinguishes *why* a driver isn't
    # trackable (no app account / tracking disabled / never shared) instead
    # of one generic "no location" message. Shared with the standalone Track
    # sidebar search (see app/api/v1/tracking.py's _driver_location_status).
    from app.api.v1.tracking import _driver_location_status
    driver = db.query(Driver).filter(Driver.id == trip.driver_id).first()
    if not driver:
        return {
            "trip_id": trip_id,
            "trip_number": trip.trip_number,
            "vehicle_id": str(trip.vehicle_id) if trip.vehicle_id else None,
            "driver_id": driver_id,
            "has_location": False,
            "message": "No driver linked to this trip yet",
        }

    loc_status = _driver_location_status(driver, db)
    return {
        "trip_id": trip_id,
        "trip_number": trip.trip_number,
        "vehicle_id": str(trip.vehicle_id) if trip.vehicle_id else None,
        "driver_id": driver_id,
        "has_location": loc_status["has_location"],
        "latitude": loc_status["latitude"],
        "longitude": loc_status["longitude"],
        "speed": loc_status["speed"],
        "heading": loc_status["heading"],
        "timestamp": loc_status["timestamp"],
        "message": loc_status["message"],
    }


@router.get("/trips/{trip_id}/driver-trail")
def get_trip_driver_trail(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Get the driver's actual travelled path for this trip — every GPS ping
    tagged with this trip's ID (see tracking_service.py's
    _resolve_active_trip_id), oldest to newest. Naturally starts at trip
    assignment and stops accumulating once the driver is no longer linked
    to this trip (stage 5 complete, or driver_tracking_stopped) — see
    POST .../stop-tracking / .../resume-tracking.
    """
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    trip = db.query(Trip).filter(Trip.id == trip_id).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    # Same access check as vehicle-location.
    org_id_str = str(user_org.organization_id)
    if role_key == 'load_owner':
        if str(trip.load_owner_org_id) != org_id_str:
            raise HTTPException(status_code=403, detail="Access denied")
    elif role_key in ('driver', 'independent_user'):
        driver = db.query(Driver).filter(Driver.user_id == current_user.id).first()
        if not driver or trip.driver_id != driver.id:
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        if str(trip.organization_id) != org_id_str:
            raise HTTPException(status_code=403, detail="Access denied")

    trip_uuid = trip.id
    points = (
        db.query(DriverLocation)
        .filter(DriverLocation.trip_id == trip_uuid)
        .order_by(DriverLocation.timestamp.asc())
        .all()
    )
    trail = [
        {
            "latitude": float(p.latitude),
            "longitude": float(p.longitude),
            "timestamp": p.timestamp,
        }
        for p in points
    ]
    pings = [
        TrailPing(p.id, p.driver_id, float(p.latitude), float(p.longitude), p.timestamp)
        for p in points
    ]
    elsewhere = gaps_tracked_elsewhere(db, pings)

    # Release this request's DB connection before any outside routing call.
    db.close()
    return {
        "trip_id": trip_id,
        "points": trail,
        "gaps": build_trail_gaps(trip_uuid, pings, elsewhere),
    }


# ─── Stage Schemas ────────────────────────────────────────────────────────────

# Stage1Payload replaced by Form + File params in the endpoint below.


# Stage2Payload removed — Stage 2 now uses multipart/form-data (consistent with S1 and S3).
# Stage3Payload is replaced by Form fields + UploadFile in the endpoint below.
# Helper to coerce form string → bool
def _form_bool(v: str) -> bool:
    return v.lower() in ('true', '1', 'yes')


# ─── Stage Endpoints ──────────────────────────────────────────────────────────

def _refuse_stage_save(trip: Trip) -> None:
    """No stage is saved on a cancelled trip, or while its truck booking is cancelled (no truck / driver / owner on
    the trip: papers would be filed under nobody). md/RR_BOOKING_CANCEL_RULES.md"""
    if trip.status == 'cancelled':
        raise HTTPException(status_code=423, detail="This trip is cancelled - stages can no longer be saved")
    if trip.booking_status == 'booking_cancelled':
        raise HTTPException(status_code=423, detail="The truck booking was cancelled - book another truck first")


def _get_fleet_trip(trip_id: str, user_org, db: Session) -> Trip:
    """Fetch a trip that belongs to the current fleet org. Raises 404/403."""
    from datetime import datetime
    import uuid as _uuid
    try:
        uid = _uuid.UUID(trip_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid trip ID")
    trip = db.query(Trip).filter(Trip.id == uid).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    if str(trip.organization_id) != str(user_org.organization_id):
        raise HTTPException(status_code=403, detail="Access denied")
    return trip


class S1RequiredUpdate(BaseModel):
    required: bool


@router.patch("/trips/{trip_id}/s1-required", status_code=200)
def set_s1_required(
    trip_id: str,
    body: S1RequiredUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """LP/RR-ops toggle whether Field Executives must fill Stage 1 for this
    trip — a live switch, not a one-time decision, so it can be flipped at any
    point while the trip is active. Never restricts LP/RR-ops themselves."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'lp_rr_operations', 'super_admin'):
        raise HTTPException(status_code=403, detail="LP / RR-ops only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    trip.s1_required = body.required
    db.commit()
    db.refresh(trip)
    return {"success": True, "trip": _enrich(trip, db)}


@router.post("/trips/{trip_id}/stop-tracking", status_code=200)
def stop_driver_tracking(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """LP/RR-ops manually release the assigned driver from this specific
    trip early (before POD) — frees them for a new trip assignment
    (_driver_has_open_trip) and blanks this trip's own live-location map
    (get_trip_vehicle_location), without touching the trip's own status/
    stage data. See POST .../resume-tracking to undo this on a trip that
    turned out to still be active."""
    from datetime import datetime, timezone

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'lp_rr_operations', 'super_admin'):
        raise HTTPException(status_code=403, detail="LP / RR-ops only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    trip.driver_tracking_stopped = True
    trip.driver_tracking_stopped_at = datetime.now(timezone.utc)
    trip.driver_tracking_stopped_by = current_user.id
    db.commit()
    db.refresh(trip)
    return {"success": True, "trip": _enrich(trip, db)}


@router.post("/trips/{trip_id}/resume-tracking", status_code=200)
def resume_driver_tracking(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Undo an earlier POST .../stop-tracking on this trip — e.g. it was hit
    by mistake, or on a trip that turned out to still be ongoing (incident:
    RR-93487, stopped 2026-09-14 while still at Stage 4, permanently
    blacking out the driver's live location with no way back). Clears the
    stop flag so the driver's app will resume posting locations for this
    trip next time it re-syncs (see syncDriverTrackingToActiveTrip)."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'lp_rr_operations', 'super_admin'):
        raise HTTPException(status_code=403, detail="LP / RR-ops only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    if trip.driver_id and _driver_has_open_trip(db, trip.driver_id, exclude_trip_id=trip.id):
        raise HTTPException(status_code=400, detail="Driver already has an open trip")
    trip.driver_tracking_stopped = False
    trip.driver_tracking_stopped_at = None
    trip.driver_tracking_stopped_by = None
    db.commit()
    db.refresh(trip)
    return {"success": True, "trip": _enrich(trip, db)}


@router.post("/trips/{trip_id}/move-to-records", status_code=200)
def move_trip_to_records(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """LP/RR-ops explicit archive action — independent of sync progress, no
    gating on stage completeness or sync status (intentional, so abandoned/
    cancelled trips can be archived too). One-directional for now, no
    "move back out of Records" action. Shared state — the moved trip shows
    as moved to Records for FE too, not per-role."""
    from datetime import datetime, timezone

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'lp_rr_operations', 'super_admin'):
        raise HTTPException(status_code=403, detail="LP / RR-ops only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    if trip.moved_to_records_at is None:
        trip.moved_to_records_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(trip)
    return {"success": True, "trip": _enrich(trip, db)}


_PAN_FORMAT = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")   # RR's is_pan_valid
# Driving licence: the forms BOTH RR web and RR's API accept - 15 characters without a space (RR's API adds the space
# itself before checking) or with the series letter (16) - and RR web's state codes (shared-validation.service.ts).
_DL_FORMAT = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z]?(19|20)[0-9]{2}[0-9]{7}$")
_RR_DL_STATE_CODES = {
    "AD", "AR", "AS", "AP", "BR", "CG", "DL", "DD", "DN", "GA", "GJ", "HR", "HP", "JK", "JH", "KA", "KL", "LD", "MP",
    "MH", "MN", "ML", "MZ", "NL", "OD", "PY", "PB", "RJ", "SK", "TN", "TS", "TR", "UP", "UK", "UA", "WB", "AN", "CH",
    "LA", "OT",
}
_AADHAAR_FORMAT = re.compile(r"^[2-9][0-9]{11}$")         # RR web's validateAadhaar (RR's API: 12 digits)


def _check_identity_numbers(trip: "Trip", driving_license: Optional[str], aadhaar: Optional[str]) -> None:
    """Licence and Aadhaar numbers in the format RR web and RR's API accept (2026-11-21). Checked only when the number
    changed, so a number pulled from RR in another accepted style (e.g. with a space) still saves unchanged."""
    def norm(v):
        return re.sub(r"[\s/\-]", "", (v or "")).upper()
    dl = norm(driving_license)
    if dl and dl != norm(trip.s1_driving_license):
        if not _DL_FORMAT.match(dl) or dl[:2] not in _RR_DL_STATE_CODES:
            raise HTTPException(status_code=422, detail=(
                "Driving licence number format is not accepted by RR - e.g. RJ1420230012345 "
                "(state code + RTO + year + 7 digits) or with a series letter, e.g. UP32A20180012345"))
    aa = re.sub(r"\s", "", aadhaar or "")
    if aa and aa != re.sub(r"\s", "", trip.s1_aadhaar or "") and not _AADHAAR_FORMAT.match(aa):
        raise HTTPException(status_code=422, detail="Aadhaar number must be 12 digits and cannot start with 0 or 1")


def _check_helper(trip: "Trip", rr_user_id: Optional[str]) -> None:
    """The Helper is a person in RR, and not the trip's driver."""
    if not rr_user_id:
        return
    if not re.fullmatch(r"[0-9a-f]{24}", rr_user_id):
        raise HTTPException(status_code=422, detail="Pick the helper from the search results")
    if rr_user_id == trip.rr_driver_id:
        raise HTTPException(status_code=422, detail="The helper can't be the trip's driver")


def _check_owner_doc_fields(pan_number: Optional[str], tax_expiry: Optional[str], *, new_pan: bool, new_tax: bool):
    """(PAN number in RR's format, tax declaration valid-till date) from the Stage 1 form, or 422.
    A new PAN photo needs its number and a new tax declaration its valid-till date (RR web needs both)."""
    pan = (pan_number or "").strip().upper() or None
    if pan and not _PAN_FORMAT.match(pan):
        raise HTTPException(status_code=422, detail="PAN number must be 10 characters like ABCDE1234F")
    if new_pan and not pan:
        raise HTTPException(status_code=422, detail="Enter the PAN number with the PAN photo")
    expiry = None
    if (tax_expiry or "").strip():
        try:
            expiry = from_form(tax_expiry)   # date + time in UTC (the app sends what was picked in India time)
        except ValueError:
            raise HTTPException(status_code=422, detail="Tax declaration valid-till must be a date and time")
    if new_tax and not expiry:
        raise HTTPException(status_code=422, detail="Enter the tax declaration valid-till date with the tax declaration")
    return pan, expiry


@router.post("/trips/{trip_id}/stage/1", status_code=200)
async def submit_stage1(
    trip_id: str,
    # Required text fields
    driver_name:          str           = Form(...),
    driver_phone:         str           = Form(...),
    driving_license:      str           = Form(...),
    aadhaar:              Optional[str] = Form(None),
    # Optional document uploads
    driving_license_doc:      Optional[UploadFile] = File(None),
    driving_license_doc_back: Optional[UploadFile] = File(None),
    aadhaar_doc:              Optional[UploadFile] = File(None),
    aadhaar_doc_back:         Optional[UploadFile] = File(None),
    rc_doc:               Optional[UploadFile] = File(None),
    rc_doc_back:          Optional[UploadFile] = File(None),
    insurance_doc:        Optional[UploadFile] = File(None),
    pollution_doc:        Optional[UploadFile] = File(None),
    fitness_doc:          Optional[UploadFile] = File(None),
    permit_doc:           Optional[UploadFile] = File(None),
    pan_doc:              Optional[UploadFile] = File(None),
    tax_declaration_doc:  Optional[UploadFile] = File(None),
    cancelled_cheque_doc: Optional[UploadFile] = File(None),
    # Number fields for vehicle docs — mirror driving_license/aadhaar above
    rc_number:            Optional[str] = Form(None),
    puc_number:           Optional[str] = Form(None),
    fitness_number:       Optional[str] = Form(None),
    permit_number:        Optional[str] = Form(None),
    insurance_number:     Optional[str] = Form(None),
    # Truck owner's PAN number (needed with a new PAN photo) and tax declaration valid-till date
    # (YYYY-MM-DD, needed with a new tax declaration) - RR web keeps both on the booking owner
    pan_number:              Optional[str] = Form(None),
    tax_declaration_expiry:  Optional[str] = Form(None),
    # The truck's Helper (khalassi), an RR user. helper_changed says the form carries him (an empty id = removed);
    # left out = unchanged (an empty form value can't be told from a missing one).
    helper_changed:          bool          = Form(False),
    helper_rr_user_id:       Optional[str] = Form(None),
    helper_name:             Optional[str] = Form(None),
    helper_phone:            Optional[str] = Form(None),
    current_user: User = Depends(get_current_user),
):
    """Stage 1 — Truck Detail Registration. Accepts multipart/form-data."""
    from datetime import datetime, timezone
    from app.config import settings

    pan_number, tax_expiry = _check_owner_doc_fields(
        pan_number, tax_declaration_expiry,
        new_pan=bool(pan_doc and pan_doc.filename),
        new_tax=bool(tax_declaration_doc and tax_declaration_doc.filename),
    )

    # Phase 1 — quick checks on a short-lived session, closed before file I/O
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
            raise HTTPException(status_code=403, detail="Fleet managers only")

        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        _check_identity_numbers(trip, driving_license, aadhaar)
        if helper_changed:
            _check_helper(trip, helper_rr_user_id)

        # Stage lock: first worker to submit owns this stage; owners can always re-edit
        if trip.s1_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s1_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 1 has already been completed by another worker.")
    finally:
        db.close()

    # Phase 2 — slow file I/O, no DB session held
    # Helper: save an uploaded file and return its URL path.
    # Returns None (leave existing) if no new file was uploaded.
    stage1_uploads = {}   # url -> (file name, StoredUpload), stored in the database in phase 3

    async def _save_doc(upload: Optional[UploadFile], prefix: str) -> Optional[str]:
        if upload is None or not upload.filename:
            return None
        ext = Path(upload.filename).suffix or '.jpg'
        trip_dir = Path(settings.UPLOAD_DIR) / "trips" / trip_id
        filename = f"{prefix}_{_uuid_module.uuid4().hex}{ext}"
        content = await upload.read()
        url = f"/uploads/trips/{trip_id}/{filename}"
        stage1_uploads[url] = (filename, describe_upload(content, upload.filename, upload.content_type))
        write_disk_copy(trip_dir / filename, content)
        return url

    new_dl           = await _save_doc(driving_license_doc,       "dl")
    new_dl_back      = await _save_doc(driving_license_doc_back,  "dl_back")
    new_aadhaar      = await _save_doc(aadhaar_doc,               "aadhaar")
    new_aadhaar_back = await _save_doc(aadhaar_doc_back,          "aadhaar_back")
    new_rc      = await _save_doc(rc_doc,               "rc")
    new_rc_back = await _save_doc(rc_doc_back,          "rc_back")
    new_ins     = await _save_doc(insurance_doc,        "insurance")
    new_pol     = await _save_doc(pollution_doc,        "pollution")
    new_fit     = await _save_doc(fitness_doc,          "fitness")
    new_permit  = await _save_doc(permit_doc,           "permit")
    new_pan     = await _save_doc(pan_doc,              "pan")
    new_tax     = await _save_doc(tax_declaration_doc,  "tax_decl")
    new_chq     = await _save_doc(cancelled_cheque_doc, "cheque")

    # Phase 3 — quick write on a fresh session, opened only now
    db = SessionLocal()
    try:
        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        before = rr_change_marks.snapshot(trip)

        # Re-check stage lock in case another worker claimed it mid-upload
        if trip.s1_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s1_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 1 has already been completed by another worker.")

        trip.s1_driver_name     = driver_name
        trip.s1_driver_phone    = driver_phone
        trip.s1_driving_license = driving_license
        if aadhaar:
            trip.s1_aadhaar     = aadhaar
        if rc_number:        trip.s1_rc_number        = rc_number
        if puc_number:       trip.s1_puc_number       = puc_number
        if fitness_number:   trip.s1_fitness_number   = fitness_number
        if permit_number:    trip.s1_permit_number    = permit_number
        if insurance_number: trip.s1_insurance_number = insurance_number
        if pan_number:       trip.s1_pan_number       = pan_number
        if tax_expiry:       trip.s1_tax_declaration_expiry = tax_expiry
        if helper_changed:
            trip.s1_helper_rr_user_id = helper_rr_user_id or None
            trip.s1_helper_name  = ((helper_name or "").strip()[:100] or None) if helper_rr_user_id else None
            trip.s1_helper_phone = ((helper_phone or "").strip()[:20] or None) if helper_rr_user_id else None

        if new_dl           is not None: trip.s1_driving_license_url      = new_dl
        if new_dl_back      is not None: trip.s1_driving_license_back_url = new_dl_back
        if new_aadhaar      is not None: trip.s1_aadhaar_url              = new_aadhaar
        if new_aadhaar_back is not None: trip.s1_aadhaar_back_url         = new_aadhaar_back
        if new_rc      is not None: trip.s1_rc                  = new_rc
        if new_rc_back is not None: trip.s1_rc_back             = new_rc_back
        if new_ins     is not None: trip.s1_insurance           = new_ins
        if new_pol     is not None: trip.s1_pollution           = new_pol
        if new_fit     is not None: trip.s1_fitness             = new_fit
        if new_permit  is not None: trip.s1_permit              = new_permit
        if new_pan     is not None: trip.s1_pan                 = new_pan
        if new_tax     is not None: trip.s1_tax_declaration     = new_tax
        if new_chq     is not None: trip.s1_cancelled_cheque    = new_chq

        # Store each uploaded file once, on its owner (driver, vehicle, vehicle owner), in the database
        for column, url in (
            ('s1_driving_license_url', new_dl), ('s1_driving_license_back_url', new_dl_back),
            ('s1_aadhaar_url', new_aadhaar), ('s1_aadhaar_back_url', new_aadhaar_back),
            ('s1_rc', new_rc), ('s1_rc_back', new_rc_back), ('s1_insurance', new_ins),
            ('s1_pollution', new_pol), ('s1_fitness', new_fit), ('s1_permit', new_permit),
            ('s1_pan', new_pan), ('s1_tax_declaration', new_tax), ('s1_cancelled_cheque', new_chq),
        ):
            if url is not None:
                file_name, stored_upload = stage1_uploads[url]
                save_stage1_document(db, trip=trip, column=column, url_path=url, file_name=file_name,
                                     upload=stored_upload, user=current_user, role_key=role_key,
                                     org_id=user_org.organization_id)
        refresh_stage1_numbers(db, trip)

        was_already_submitted = trip.current_stage >= 1

        # Flush draft attributions into persistent field_attributions before clearing draft
        _draft_flush_attributions(trip, current_user, role_key)
        # Also auto-attribute any files uploaded right now
        just_uploaded = [
            k for k, v in [
                ('dl_doc',                new_dl),
                ('dl_back_doc',           new_dl_back),
                ('aadhaar_doc',           new_aadhaar),
                ('aadhaar_back_doc',      new_aadhaar_back),
                ('rc_doc',                new_rc),
                ('rc_back_doc',           new_rc_back),
                ('insurance_doc',         new_ins),
                ('pollution_doc',         new_pol),
                ('fitness_doc',           new_fit),
                ('permit_doc',            new_permit),
                ('pan_doc',               new_pan),
                ('tax_declaration_doc',   new_tax),
                ('cancelled_cheque_doc',  new_chq),
            ] if v is not None
        ]
        if just_uploaded:
            _apply_attributions(trip, just_uploaded, current_user, role_key)

        trip.s1_submitted_by = current_user.id
        trip.s1_claimed_by   = None  # release claim on submit
        trip.s1_claimed_at   = None
        trip.s1_submitted_at = datetime.now(timezone.utc)
        # Advance to stage 1 if not already past it; never regress
        if trip.current_stage < 1:
            trip.current_stage = 1
        trip.draft_data = None  # clear draft on submit
        rr_change_marks.record_changes(trip, before)   # only what changed here goes to RR on the next sync

        db.commit()
        db.refresh(trip)

        # FCM: notify LO org on first Stage 1 submission
        if not was_already_submitted and trip.load_owner_org_id:
            try:
                fcm_service.send_to_org_users(
                    trip.load_owner_org_id,
                    "Stage 1 Complete — Driver Registered",
                    f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nDriver {trip.s1_driver_name} registered and documents verified.",
                    {"type": "stage1_done", "trip_id": str(trip.id)},
                    db,
                )
            except Exception:
                pass

        msg = "Stage 1 updated." if was_already_submitted else "Stage 1 saved. Proceed to compliance check."
        return {"success": True, "message": msg, "trip": _enrich(trip, db)}
    finally:
        db.close()


@router.post("/trips/{trip_id}/stage/2", status_code=200)
async def submit_stage2(
    trip_id: str,
    specs_verified:              str           = Form(...),
    docs_verified:               str           = Form(...),
    driver_docs_valid:           str           = Form(...),
    entry_permission:            str           = Form(...),
    dharam_kanta_location:       Optional[str] = Form(None),
    empty_weight_before_loading: Optional[str] = Form(None),
    empty_weight_unit:           Optional[str] = Form(None),
    loading_slip:                Optional[UploadFile] = File(None),
    current_user: User = Depends(get_current_user),
):
    """Stage 2 — Pre-Arrival Compliance Check + optional Loading Slip upload.
    Accepts multipart/form-data (consistent with Stage 1 and Stage 3)."""
    from datetime import datetime, timezone
    from app.config import settings

    # Phase 1 — quick checks on a short-lived session, closed before file I/O
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
            raise HTTPException(status_code=403, detail="Fleet managers only")

        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        if trip.current_stage < 1 and trip.s1_required:
            raise HTTPException(status_code=409, detail="Complete Stage 1 first")

        # Stage lock: first worker to submit owns this stage; owners can always re-edit
        if trip.s2_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s2_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 2 has already been completed by another worker.")

        ep = _form_bool(entry_permission)
        if not ep:
            raise HTTPException(status_code=400, detail="Entry permission must be issued to proceed")
    finally:
        db.close()

    # Phase 2 — slow file I/O, no DB session held
    loading_slip_url = None
    if loading_slip and loading_slip.filename:
        ext = Path(loading_slip.filename).suffix or '.jpg'
        trip_dir = Path(settings.UPLOAD_DIR) / "trips" / trip_id
        filename = f"loading_slip_{_uuid_module.uuid4().hex}{ext}"
        content = await loading_slip.read()
        loading_slip_upload = describe_upload(content, loading_slip.filename, loading_slip.content_type)
        write_disk_copy(trip_dir / filename, content)
        loading_slip_url = f"/uploads/trips/{trip_id}/{filename}"

    # Phase 3 — quick write on a fresh session, opened only now
    db = SessionLocal()
    try:
        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        before = rr_change_marks.snapshot(trip)

        # Re-check stage lock in case another worker claimed it mid-upload
        if trip.s2_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s2_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 2 has already been completed by another worker.")

        was_already_submitted = trip.current_stage >= 2

        if loading_slip_url:
            trip.s2_loading_slip_url = loading_slip_url
            save_loading_slip(db, trip=trip, doc_type='loading_slip', url_path=loading_slip_url,
                              file_name=Path(loading_slip_url).name, upload=loading_slip_upload,
                              user=current_user, role_key=role_key, org_id=user_org.organization_id)
            _apply_attributions(trip, ['loading_slip'], current_user, role_key)

        # Flush draft attributions before clearing
        _draft_flush_attributions(trip, current_user, role_key)

        trip.s2_specs_verified    = _form_bool(specs_verified)
        trip.s2_docs_verified     = _form_bool(docs_verified)
        trip.s2_driver_docs_valid = _form_bool(driver_docs_valid)
        trip.s2_entry_permission  = ep
        trip.s2_submitted_by      = current_user.id
        trip.s2_claimed_by        = None
        trip.s2_claimed_at        = None
        trip.s2_verified_at       = datetime.now(timezone.utc)

        # Persist dharam kanta data so it survives draft clearance
        dk_loc = (dharam_kanta_location or '').strip() or None
        trip.s2_dharam_kanta_loc = dk_loc
        if dk_loc == 'outside' and empty_weight_before_loading:
            trip.s2_empty_weight_kg   = empty_weight_before_loading.strip()
            trip.s2_empty_weight_unit = (empty_weight_unit or 'kg').strip()
        else:
            trip.s2_empty_weight_kg   = None
            trip.s2_empty_weight_unit = None

        if trip.current_stage < 2:
            trip.current_stage = 2
        trip.draft_data = None
        rr_change_marks.record_changes(trip, before)   # only what changed here goes to RR on the next sync

        db.commit()
        db.refresh(trip)

        # FCM: notify LO org on first Stage 2 submission
        if not was_already_submitted and trip.load_owner_org_id:
            try:
                fcm_service.send_to_org_users(
                    trip.load_owner_org_id,
                    "Stage 2 Complete — Compliance Cleared",
                    f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nCompliance check passed. Truck cleared for entry.",
                    {"type": "stage2_done", "trip_id": str(trip.id)},
                    db,
                )
            except Exception:
                pass

        msg = "Stage 2 updated." if was_already_submitted else "Entry permission issued. Coordinate truck arrival."
        return {"success": True, "message": msg, "trip": _enrich(trip, db)}
    finally:
        db.close()


@router.post("/trips/{trip_id}/stage/3", status_code=200)
async def submit_stage3(
    trip_id: str,
    driver_parked:           str = Form(...),
    docs_submitted:          str = Form(...),
    security_verified:       str = Form(...),
    driver_exited_cabin:     str = Form(...),
    wheel_stoppers:          str = Form(...),
    safety_gear:             str = Form(...),
    empty_truck_weight_kg:   Optional[str] = Form(None),
    empty_truck_weight_unit: Optional[str] = Form('kg'),
    loaded_truck_weight_kg:  Optional[str] = Form(None),
    loaded_truck_weight_unit: Optional[str] = Form('kg'),
    loaded_weight_slip:      Optional[UploadFile] = File(None),
    eway_bill:               Optional[UploadFile] = File(None),
    eway_bill_number:        Optional[str] = Form(None),
    eway_bill_issue_date:    Optional[str] = Form(None),
    eway_bill_expiry_date:   Optional[str] = Form(None),
    invoice_number:          Optional[str] = Form(None),
    actual_invoice_value:    Optional[str] = Form(None),
    material_docs:           Optional[List[UploadFile]] = File(None),
    vehicle_reach_datetime:  str = Form(...),
    current_user: User = Depends(get_current_user),
):
    """Stage 3 — Truck Arrival at Factory. Completes the trip intake.
    Accepts multipart/form-data so the e-way bill and material documents can be uploaded."""
    from datetime import datetime, timezone
    from app.config import settings

    # Phase 1 — quick checks on a short-lived session, closed before file I/O
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
            raise HTTPException(status_code=403, detail="Fleet managers only")

        try:
            parsed_vehicle_reach_dt = datetime.fromisoformat(vehicle_reach_datetime)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date/time format for vehicle reach")

        parsed_eway_issue_dt = None
        parsed_eway_expiry_dt = None
        try:
            if eway_bill_issue_date:
                parsed_eway_issue_dt = datetime.fromisoformat(eway_bill_issue_date)
            if eway_bill_expiry_date:
                parsed_eway_expiry_dt = datetime.fromisoformat(eway_bill_expiry_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date/time format for e-way bill issue or expiry date")

        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        if trip.current_stage < 2:
            raise HTTPException(status_code=409, detail="Complete Stage 2 first")

        # Stage lock: first worker to submit owns this stage; owners can always re-edit
        if trip.s3_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s3_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 3 has already been completed by another worker.")
    finally:
        db.close()

    # Phase 2 — slow file I/O, no DB session held
    # Save loaded weight slip file
    trip_dir = Path(settings.UPLOAD_DIR) / "trips" / trip_id
    loaded_weight_slip_url = None
    if loaded_weight_slip and loaded_weight_slip.filename:
        ext = Path(loaded_weight_slip.filename).suffix or '.jpg'
        filename = f"weight_slip_{_uuid_module.uuid4().hex}{ext}"
        content = await loaded_weight_slip.read()
        weight_slip_upload = describe_upload(content, loaded_weight_slip.filename, loaded_weight_slip.content_type)
        write_disk_copy(trip_dir / filename, content)
        loaded_weight_slip_url = f"/uploads/trips/{trip_id}/{filename}"

    # Save e-way bill file
    eway_bill_url = None
    if eway_bill and eway_bill.filename:
        ext = Path(eway_bill.filename).suffix or '.jpg'
        filename = f"eway_bill_{_uuid_module.uuid4().hex}{ext}"
        content = await eway_bill.read()
        eway_bill_upload = describe_upload(content, eway_bill.filename, eway_bill.content_type)
        write_disk_copy(trip_dir / filename, content)
        eway_bill_url = f"/uploads/trips/{trip_id}/{filename}"

    # Save material doc files
    material_urls = []
    material_items = []   # (url, file name, upload) in order, one trip_documents slot each
    if material_docs:
        for doc in material_docs:
            if doc and doc.filename:
                ext = Path(doc.filename).suffix or '.jpg'
                filename = f"material_{_uuid_module.uuid4().hex}{ext}"
                content = await doc.read()
                material_upload = describe_upload(content, doc.filename, doc.content_type)
                write_disk_copy(trip_dir / filename, content)
                material_urls.append(f"/uploads/trips/{trip_id}/{filename}")
                material_items.append((material_urls[-1], filename, material_upload))

    # Phase 3 — quick write on a fresh session, opened only now
    db = SessionLocal()
    try:
        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        before = rr_change_marks.snapshot(trip)

        # Re-check stage lock in case another worker claimed it mid-upload
        if trip.s3_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s3_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 3 has already been completed by another worker.")

        was_already_submitted = trip.current_stage >= 3

        # Flush draft attributions + auto-attribute newly uploaded files
        _draft_flush_attributions(trip, current_user, role_key)
        s3_uploaded = []
        if loaded_weight_slip_url:
            s3_uploaded.append('loaded_weight_slip')
        if eway_bill_url:
            s3_uploaded.append('eway_bill_doc')
        if material_urls:
            s3_uploaded.append('material_docs')
        if s3_uploaded:
            _apply_attributions(trip, s3_uploaded, current_user, role_key)

        trip.s3_driver_parked            = _form_bool(driver_parked)
        trip.s3_docs_submitted           = _form_bool(docs_submitted)
        trip.s3_security_verified        = _form_bool(security_verified)
        trip.s3_driver_exited_cabin      = _form_bool(driver_exited_cabin)
        trip.s3_wheel_stoppers           = _form_bool(wheel_stoppers)
        trip.s3_safety_gear              = _form_bool(safety_gear)
        trip.s3_empty_truck_weight_kg    = empty_truck_weight_kg
        trip.s3_empty_truck_weight_unit  = empty_truck_weight_unit or 'kg'
        trip.s3_loaded_truck_weight_kg   = loaded_truck_weight_kg
        trip.s3_loaded_truck_weight_unit = loaded_truck_weight_unit or 'kg'
        stored = {"trip_id": trip_id, "stage": 3, "user": current_user, "role_key": role_key,
                  "org_id": user_org.organization_id}
        if loaded_weight_slip_url:
            trip.s3_loaded_weight_slip_url = loaded_weight_slip_url
            save_trip_document(db, doc_type='loaded_weight_slip', url_path=loaded_weight_slip_url,
                               file_name=Path(loaded_weight_slip_url).name, upload=weight_slip_upload, **stored)
        if eway_bill_url:
            trip.s3_eway_bill_url = eway_bill_url
            save_trip_document(db, doc_type='eway_bill', url_path=eway_bill_url,
                               file_name=Path(eway_bill_url).name, upload=eway_bill_upload, **stored)
        if eway_bill_number:
            trip.s3_eway_bill_number = eway_bill_number
        if invoice_number:
            trip.s3_invoice_number = invoice_number.strip()
        if actual_invoice_value:
            try:
                parsed_invoice_value = Decimal(actual_invoice_value)
            except (InvalidOperation, ValueError):
                parsed_invoice_value = None
            # Column is Numeric(12, 2) — reject rather than let a value this large
            # crash the commit with a raw 500 (confirmed live: psycopg2
            # NumericValueOutOfRange on an 11-digit invoice value).
            if parsed_invoice_value is not None and abs(parsed_invoice_value) >= Decimal("10000000000"):
                raise HTTPException(status_code=400, detail="Invoice value is too large (max 10 digits before the decimal point).")
            if parsed_invoice_value is not None:
                trip.s3_actual_invoice_value = parsed_invoice_value
        if parsed_eway_issue_dt:
            trip.s3_eway_bill_issue_date = parsed_eway_issue_dt
        if parsed_eway_expiry_dt:
            trip.s3_eway_bill_expiry_date = parsed_eway_expiry_dt
        if material_urls:
            trip.s3_material_doc_urls = json.dumps(material_urls)
            save_trip_document_list(db, doc_type='material_doc', items=material_items, **stored)
        trip.s3_vehicle_reach_datetime   = parsed_vehicle_reach_dt
        trip.s3_submitted_by             = current_user.id
        trip.s3_claimed_by               = None  # release claim on submit
        trip.s3_claimed_at               = None
        trip.s3_completed_at             = datetime.now(timezone.utc)
        if trip.current_stage < 3:
            trip.current_stage = 3
        trip.status                      = 'ongoing'
        trip.draft_data                  = None  # clear draft on submit
        rr_change_marks.record_changes(trip, before)   # only what changed here goes to RR on the next sync

        db.commit()
        db.refresh(trip)

        # FCM: notify LO org on first Stage 3 submission
        if not was_already_submitted and trip.load_owner_org_id:
            try:
                fcm_service.send_to_org_users(
                    trip.load_owner_org_id,
                    "Stage 3 Complete — Truck Loaded",
                    f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nTruck loaded and shipment is now in transit.",
                    {"type": "stage3_done", "trip_id": str(trip.id)},
                    db,
                )
            except Exception:
                pass

        msg = "Stage 3 updated." if was_already_submitted else "Truck intake complete. Trip is now active."
        return {"success": True, "message": msg, "trip": _enrich(trip, db)}
    finally:
        db.close()


@router.post("/trips/{trip_id}/truck-report", status_code=200)
async def forward_truck_report(
    trip_id: str,
    images: List[UploadFile] = File(...),
    phone_number: str = Form(...),
    current_user: User = Depends(get_current_user),
):
    """Forward Stage 3 truck exterior photos to trucks-app (FreightDesk) for
    OCR-based plate/company identification. Fire-and-forget: RR4 sends the
    photos and trip context, then stores nothing about the submission or its
    result — trucks-app owns everything downstream (OCR, review, storage).

    Submitted anonymously (no Authorization header) so that `reported_by`
    below is actually honored — trucks-app ignores it when a Bearer token is
    sent, attributing to the logged-in account instead."""
    import httpx

    # Phase 1 — auth/role check + trip field snapshot on a short-lived session
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
            raise HTTPException(status_code=403, detail="Fleet managers only")

        if not (1 <= len(images) <= 5):
            raise HTTPException(status_code=400, detail="Send 1 to 5 images")
        if not phone_number.strip():
            raise HTTPException(status_code=400, detail="phone_number is required")

        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        fields = {
            'phone_number': phone_number.strip(),
            'reported_by': f"RR4 - {trip.trip_number}",
        }
        if trip.vehicle_number:
            fields['vehicle_number'] = trip.vehicle_number
        if trip.vehicle_body_type:
            fields['body_type'] = trip.vehicle_body_type
        if trip.load_item:
            fields['material_type'] = trip.load_item
        if trip.s1_driver_name:
            fields['driver_name'] = trip.s1_driver_name
        if trip.number_of_wheels:
            fields['number_of_wheels'] = str(trip.number_of_wheels)
        if trip.axle_type:
            fields['axle_type'] = trip.axle_type
    finally:
        db.close()

    # Phase 2 — slow network I/O to trucks-app, no DB session held
    files = []
    for img in images:
        content = await img.read()
        files.append(('images', (img.filename or 'photo.jpg', content, img.content_type or 'image/jpeg')))

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{settings.FREIGHTDESK_API_BASE}/api/trucks/report",
                data=fields,
                files=files,
            )
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Could not reach trucks-app: {e}")

    if resp.status_code not in (200, 202):
        raise HTTPException(status_code=502, detail=f"trucks-app rejected the report: {resp.text}")

    return {"success": True, "message": "Truck photos sent for identification."}


class Stage4Payload(BaseModel):
    truck_moved:       bool
    security_verified: bool
    bilty_checked:     bool
    weight_checked:    bool
    material_checked:  bool
    vehicle_exit_datetime: str


@router.post("/trips/{trip_id}/stage/4", status_code=200)
def submit_stage4(
    trip_id: str,
    body: Stage4Payload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Stage 4 — Truck Exit From Factory. Records exit checklist; advances currentStage to 4."""
    from datetime import datetime, timezone

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
        raise HTTPException(status_code=403, detail="Fleet managers only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    _refuse_stage_save(trip)
    if trip.current_stage < 3:
        raise HTTPException(status_code=409, detail="Complete Stage 3 first")

    # Stage lock: first worker to submit owns this stage; owners can always re-edit
    if trip.s4_submitted_by is not None and role_key == 'logistic_partner_worker':
        if str(trip.s4_submitted_by) != str(current_user.id):
            raise HTTPException(status_code=409, detail="Stage 4 has already been completed by another worker.")

    try:
        parsed_vehicle_exit_dt = datetime.fromisoformat(body.vehicle_exit_datetime)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date/time format for vehicle exit")

    was_already_submitted = trip.current_stage >= 4
    before = rr_change_marks.snapshot(trip)

    _draft_flush_attributions(trip, current_user, role_key)

    trip.s4_truck_moved       = body.truck_moved
    trip.s4_security_verified = body.security_verified
    trip.s4_bilty_checked     = body.bilty_checked
    trip.s4_weight_checked    = body.weight_checked
    trip.s4_material_checked  = body.material_checked
    trip.s4_vehicle_exit_datetime = parsed_vehicle_exit_dt
    trip.s4_submitted_by      = current_user.id
    trip.s4_claimed_by        = None  # release claim on submit
    trip.s4_claimed_at        = None
    trip.s4_completed_at      = datetime.now(timezone.utc)
    if trip.current_stage < 4:
        trip.current_stage = 4
    trip.draft_data           = None  # clear draft on submit
    rr_change_marks.record_changes(trip, before)   # only what changed here goes to RR on the next sync

    db.commit()
    db.refresh(trip)


    msg = "Stage 4 updated." if was_already_submitted else "Truck exit recorded. You can now notify the load owner."
    return {"success": True, "message": msg, "trip": _enrich(trip, db)}


class DraftPayload(BaseModel):
    stage: Union[int, str]   # int for stages 1-3, 'loading_slip' for the mini-stage
    data: dict
    saved_at: Optional[str] = None
    # Keys the current user actually touched this session (True = "this user changed this field").
    # Backend resolves them to current_user.username and merges with existing per-field attributions.
    attributions: Optional[dict] = None


@router.post("/trips/{trip_id}/stage/4/diesel", status_code=200)
async def submit_stage4_diesel(
    trip_id: str,
    receipt: Optional[UploadFile] = File(None),
    bilty_number: Optional[str] = Form(None),
    bilty_doc: Optional[UploadFile] = File(None),
    bilty_date: Optional[str] = Form(None),
    material_verification_sheet: Optional[UploadFile] = File(None),
    current_user: User = Depends(get_current_user),
):
    """Stage 4 Diesel — Upload diesel receipt after truck exits factory, plus optional
    Bilty Number + manual Bilty upload (synced to RR's parcels.documents.bilty /
    documents.manual_bilty), and an optional Material Verification Sheet upload
    (RR4-only for now — not synced to RR yet). Does not advance currentStage."""
    import re
    from datetime import datetime
    from app.config import settings

    # Phase 1 — quick checks on a short-lived session, closed before file I/O
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
            raise HTTPException(status_code=403, detail="Fleet managers only")

        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        if trip.current_stage < 4:
            raise HTTPException(status_code=409, detail="Complete exit checklist first")

        if not receipt and not trip.s4_diesel_receipt_url:
            raise HTTPException(status_code=400, detail="Diesel receipt is required")

        if bilty_number and not re.fullmatch(r"\d{4}", bilty_number.strip()):
            raise HTTPException(status_code=400, detail="Bilty Number must be exactly 4 digits")

        parsed_bilty_date = None
        if bilty_date:
            try:
                parsed_bilty_date = datetime.fromisoformat(bilty_date)
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid date/time format for bilty date")

        if parsed_bilty_date is not None:
            # RR refuses a bilty date before its trip was created or in the future (get_and_update_bilty_number);
            # refuse it here already, so it never fails at sync time (user, 2026-11-14). Only a new or changed date is
            # checked - an older stored one never blocks saving the rest of Stage 4.
            from datetime import timedelta

            def _as_utc(dt):
                return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
            new_date = _as_utc(parsed_bilty_date)
            if trip.s4_bilty_date is None or new_date != _as_utc(trip.s4_bilty_date):
                floor = trip.rr_trip_created_at or trip.created_at
                if floor is not None and new_date < _as_utc(floor):
                    raise HTTPException(status_code=400, detail=(
                        "Bilty date cannot be before the trip was created "
                        f"({_as_utc(floor).strftime('%d-%m-%Y %H:%M')} UTC)"))
                if new_date > datetime.now(timezone.utc) + timedelta(minutes=5):
                    raise HTTPException(status_code=400, detail="Bilty date cannot be in the future")

        if trip.s4_bilty_synced:
            # RR assigns the bilty number once per parcel (get_and_update_bilty_number): after the first sync it can
            # never change there, so it cannot change here either (the app locks the fields too) - user, 2026-11-14.
            def _utc(dt):
                return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
            number_changed = bool(bilty_number) and bilty_number.strip() != (trip.s4_bilty_number or "")
            date_changed = parsed_bilty_date is not None and (
                trip.s4_bilty_date is None or _utc(parsed_bilty_date) != _utc(trip.s4_bilty_date))
            if number_changed or date_changed:
                raise HTTPException(status_code=409,
                                    detail="Bilty number and date are already synced to RR and cannot be changed")
    finally:
        db.close()

    # Phase 2 — slow file I/O, no DB session held
    trip_dir = Path(settings.UPLOAD_DIR) / "trips" / trip_id

    receipt_url = None
    if receipt and receipt.filename:
        ext = Path(receipt.filename).suffix or '.jpg'
        filename = f"diesel_receipt_{_uuid_module.uuid4().hex}{ext}"
        content = await receipt.read()
        receipt_upload = describe_upload(content, receipt.filename, receipt.content_type)
        write_disk_copy(trip_dir / filename, content)
        receipt_url = f"/uploads/trips/{trip_id}/{filename}"

    bilty_url = None
    if bilty_doc and bilty_doc.filename:
        ext = Path(bilty_doc.filename).suffix or '.jpg'
        bilty_filename = f"bilty_{_uuid_module.uuid4().hex}{ext}"
        bilty_content = await bilty_doc.read()
        bilty_upload = describe_upload(bilty_content, bilty_doc.filename, bilty_doc.content_type)
        write_disk_copy(trip_dir / bilty_filename, bilty_content)
        bilty_url = f"/uploads/trips/{trip_id}/{bilty_filename}"

    material_verification_url = None
    if material_verification_sheet and material_verification_sheet.filename:
        ext = Path(material_verification_sheet.filename).suffix or '.jpg'
        mv_filename = f"material_verification_{_uuid_module.uuid4().hex}{ext}"
        mv_content = await material_verification_sheet.read()
        mv_upload = describe_upload(mv_content, material_verification_sheet.filename,
                                    material_verification_sheet.content_type)
        write_disk_copy(trip_dir / mv_filename, mv_content)
        material_verification_url = f"/uploads/trips/{trip_id}/{mv_filename}"

    # Phase 3 — quick write on a fresh session, opened only now
    db = SessionLocal()
    try:
        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        before = rr_change_marks.snapshot(trip)
        stored = {"trip_id": trip_id, "stage": 4, "user": current_user, "role_key": role_key,
                  "org_id": user_org.organization_id}
        if receipt_url:
            trip.s4_diesel_receipt_url = receipt_url
            save_trip_document(db, doc_type='diesel_receipt', url_path=receipt_url,
                               file_name=Path(receipt_url).name, upload=receipt_upload, **stored)
        if bilty_number:
            trip.s4_bilty_number = bilty_number.strip()
        if bilty_url:
            trip.s4_bilty_url = bilty_url
            save_trip_document(db, doc_type='bilty', url_path=bilty_url,
                               file_name=Path(bilty_url).name, upload=bilty_upload, **stored)
        if parsed_bilty_date:
            trip.s4_bilty_date = parsed_bilty_date
        if material_verification_url:
            trip.s4_material_verification_url = material_verification_url
            save_trip_document(db, doc_type='material_verification', url_path=material_verification_url,
                               file_name=Path(material_verification_url).name, upload=mv_upload, **stored)
        _apply_attributions(trip, ['diesel_receipt', 'bilty_number', 'bilty_doc', 'material_verification_sheet'], current_user, role_key)
        rr_change_marks.record_changes(trip, before)   # only what changed here goes to RR on the next sync
        db.commit()
        db.refresh(trip)
        return {"success": True, "message": "Diesel receipt uploaded.", "trip": _enrich(trip, db)}
    finally:
        db.close()


@router.post("/trips/{trip_id}/stage/5", status_code=200)
async def submit_stage5(
    trip_id: str,
    pod: Optional[UploadFile] = File(None),
    halting_charge: Optional[str] = Form(None),
    vehicle_reach_datetime:   str = Form(...),
    unloading_end_datetime:   str = Form(...),
    current_user: User = Depends(get_current_user),
):
    """Stage 5 — Unloading. Proof of Delivery document + optional halting charge. Advances currentStage to 5."""
    from datetime import datetime, timezone
    from app.config import settings
    import decimal

    # Phase 1 — quick checks on a short-lived session, closed before file I/O
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker', 'lp_rr_operations'):
            raise HTTPException(status_code=403, detail="Fleet managers only")

        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        if trip.current_stage < 4:
            raise HTTPException(status_code=409, detail="Complete Stage 4 first")
        if not trip.s4_diesel_receipt_url:
            raise HTTPException(status_code=409, detail="Upload diesel receipt in Stage 4 first")

        # Stage lock: first worker to submit owns this stage; owners can always re-edit
        if trip.s5_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s5_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 5 has already been completed by another worker.")

        if not pod and not trip.s5_pod_url:
            raise HTTPException(status_code=422, detail="Proof of Delivery photo is required")

        try:
            parsed_vehicle_reach_dt   = datetime.fromisoformat(vehicle_reach_datetime)
            parsed_unloading_end_dt   = datetime.fromisoformat(unloading_end_datetime)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date/time format for unloading timestamps")
    finally:
        db.close()

    # Phase 2 — slow file I/O, no DB session held
    pod_url = None
    if pod and pod.filename:
        trip_dir = Path(settings.UPLOAD_DIR) / "trips" / trip_id
        ext = Path(pod.filename).suffix or '.jpg'
        filename = f"pod_{_uuid_module.uuid4().hex}{ext}"
        content = await pod.read()
        pod_upload = describe_upload(content, pod.filename, pod.content_type)
        write_disk_copy(trip_dir / filename, content)
        pod_url = f"/uploads/trips/{trip_id}/{filename}"

    # Phase 3 — quick write on a fresh session, opened only now
    db = SessionLocal()
    try:
        trip = _get_fleet_trip(trip_id, user_org, db)
        _refuse_stage_save(trip)
        before = rr_change_marks.snapshot(trip)

        # Re-check stage lock in case another worker claimed it mid-upload
        if trip.s5_submitted_by is not None and role_key == 'logistic_partner_worker':
            if str(trip.s5_submitted_by) != str(current_user.id):
                raise HTTPException(status_code=409, detail="Stage 5 has already been completed by another worker.")

        was_already_submitted = trip.current_stage >= 5

        # Flush draft attributions + auto-attribute the POD upload
        _draft_flush_attributions(trip, current_user, role_key)
        if pod_url:
            _apply_attributions(trip, ['pod_doc'], current_user, role_key)
            trip.s5_pod_url = pod_url
            save_trip_document(db, trip_id=trip_id, doc_type='pod', stage=5, url_path=pod_url,
                               file_name=Path(pod_url).name, upload=pod_upload, user=current_user,
                               role_key=role_key, org_id=user_org.organization_id)
        if halting_charge and halting_charge.strip():
            try:
                trip.s5_halting_charge = decimal.Decimal(halting_charge.strip())
            except decimal.InvalidOperation:
                pass
        trip.s5_vehicle_reach_datetime   = parsed_vehicle_reach_dt
        trip.s5_unloading_end_datetime   = parsed_unloading_end_dt
        trip.s5_submitted_by = current_user.id
        # Only stamp on the first submission — later edits (halting charge fix,
        # corrected timestamp, etc.) must not push this forward, since it's the
        # signal that stops the driver's GPS tracking for this trip (see
        # Trip.is_stage5_complete) and any report relying on "when was the
        # driver actually done" would otherwise be wrong.
        if trip.s5_completed_at is None:
            trip.s5_completed_at = datetime.now(timezone.utc)
        trip.draft_data      = None
        if trip.current_stage < 5:
            trip.current_stage = 5
        rr_change_marks.record_changes(trip, before)   # only what changed here goes to RR on the next sync

        db.commit()
        db.refresh(trip)

        msg = "Unloading stage updated." if was_already_submitted else "Unloading stage completed."
        return {"success": True, "message": msg, "trip": _enrich(trip, db)}
    finally:
        db.close()


@router.post("/trips/{trip_id}/loading-slip", status_code=200)
async def upload_loading_slip_local(
    trip_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """
    LP Worker uploads a loading slip for an RR web trip.
    Saves the file locally only — no RR interaction, no rr_token required.
    Sets rr_loading_slip_url on the trip.
    """
    import uuid as _uuid_mod
    from pathlib import Path

    # Phase 1 — quick checks on a short-lived session, closed before file I/O
    db = SessionLocal()
    try:
        user_org = _get_user_org(current_user, db)
        role_key = _get_role_key(user_org, db)
        trip = db.query(Trip).filter(
            Trip.id == trip_id,
            Trip.organization_id == user_org.organization_id,
        ).first()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        if not trip.origin_rr_city_id:
            raise HTTPException(status_code=409, detail="Not an RR web trip")
    finally:
        db.close()

    # Phase 2 — slow file I/O, no DB session held
    file_bytes = await file.read()
    ext = Path(file.filename or "slip.jpg").suffix or ".jpg"

    trip_dir = Path(settings.UPLOAD_DIR) / "trips" / trip_id
    local_name = f"loading_slip_{_uuid_mod.uuid4().hex[:8]}{ext}"
    slip_upload = describe_upload(file_bytes, file.filename or local_name, file.content_type)
    write_disk_copy(trip_dir / local_name, file_bytes)
    local_url = f"/uploads/trips/{trip_id}/{local_name}"

    # Phase 3 — quick write on a fresh session, opened only now
    db = SessionLocal()
    try:
        trip = db.query(Trip).filter(
            Trip.id == trip_id,
            Trip.organization_id == user_org.organization_id,
        ).first()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        trip.rr_loading_slip_url = local_url
        save_loading_slip(db, trip=trip, doc_type='rr_loading_slip', url_path=local_url,
                          file_name=local_name, upload=slip_upload, user=current_user, role_key=role_key,
                          org_id=user_org.organization_id)
        db.commit()
        return {"success": True, "local_url": local_url, "trip": trip.to_dict()}
    finally:
        db.close()


@router.patch("/trips/{trip_id}/draft", status_code=200)
def save_draft(
    trip_id: str,
    body: DraftPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save partial stage form data as a draft. Does not advance the stage."""
    from datetime import datetime, timezone

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    trip = _get_fleet_trip(trip_id, user_org, db)
    _refuse_stage_save(trip)   # no stage draft either on a cancelled trip / booking (user, 2026-11-24)

    # Merge per-field attributions in draft (field_key → resolved username)
    existing_draft = trip.draft_data or {}
    existing_attributions = (
        existing_draft.get('attributions', {})
        if isinstance(existing_draft, dict)
        else {}
    )
    merged_attributions = dict(existing_attributions)
    if body.attributions:
        if role_key in ('logistic_partner', 'super_admin'):
            # Owner overrides: remove attribution for touched fields in draft too
            for field_key in body.attributions:
                merged_attributions.pop(field_key, None)
        else:
            for field_key in body.attributions:
                merged_attributions[field_key] = current_user.username

    trip.draft_data = {
        "stage": body.stage,
        "data": body.data,
        "attributions": merged_attributions,
        "saved_at": body.saved_at or datetime.now(timezone.utc).isoformat(),
    }

    # Also persist to the dedicated field_attributions column immediately so the
    # attributions survive stage submission (which clears draft_data).
    if body.attributions:
        _apply_attributions(trip, list(body.attributions.keys()), current_user, role_key)

    db.commit()
    return {"success": True}


@router.post("/trips/{trip_id}/claim-stage/{stage}", status_code=200)
def claim_stage(
    trip_id: str,
    stage: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Claim system disabled — any worker can access any stage freely."""
    return {"success": True}


@router.delete("/trips/{trip_id}/claim-stage/{stage}", status_code=200)
def release_stage_claim(
    trip_id: str,
    stage: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Claim system disabled — no-op."""
    return {"success": True}


@router.post("/trips/{trip_id}/notify-stage4", status_code=200)
async def notify_stage4(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Send a real-time notification + persist it for the load owner org."""
    import uuid as _uuid_mod
    from datetime import datetime, timezone

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker'):
        raise HTTPException(status_code=403, detail="Fleet managers only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    if trip.current_stage < 4:
        raise HTTPException(status_code=409, detail="Complete Stage 4 first before notifying")

    if not trip.load_owner_org_id:
        raise HTTPException(status_code=400, detail="No load owner organisation linked to this trip")

    recipient_org_id = str(trip.load_owner_org_id)
    title = "Truck has exited the factory"
    body  = (
        f"Your shipment {trip.trip_number} ({trip.origin} → {trip.destination}) "
        "truck has completed factory exit. All documents were verified."
    )

    # Persist notification
    from app.models.notification import Notification
    notif = Notification(
        recipient_org_id=trip.load_owner_org_id,
        trip_id=trip.id,
        type="stage4_exit",
        title=title,
        body=body,
    )
    db.add(notif)

    trip.s4_notified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(notif)

    # Push real-time message over WebSocket (best-effort)
    from app.services.ws_manager import manager
    message = {
        "type":        "stage4_exit",
        "id":          str(notif.id),
        "trip_id":     str(trip.id),
        "trip_number": trip.trip_number,
        "origin":      trip.origin,
        "destination": trip.destination,
        "title":       title,
        "body":        body,
        "is_read":     False,
        "created_at":  notif.created_at.isoformat() if notif.created_at else None,
    }
    await manager.send_to_org(recipient_org_id, message)

    # FCM: notify LO org on Stage 4 exit
    try:
        fcm_service.send_to_org_users(
            trip.load_owner_org_id,
            "Stage 4 Complete — Truck Exited",
            f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nTruck has exited the facility.",
            {"type": "stage4_exit", "trip_id": str(trip.id)},
            db,
        )
    except Exception:
        pass

    connected = manager.connected_count(recipient_org_id)
    return {
        "success": True,
        "message": "Notification sent.",
        "realtime_clients": connected,
        "notification": notif.to_dict(),
    }


@router.post("/trips/{trip_id}/notify-lp", status_code=200)
async def notify_lp(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Notify the LP company's own workers/owner that Stage 4 is complete."""
    import uuid as _uuid_mod
    from datetime import datetime, timezone

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin', 'logistic_partner_worker'):
        raise HTTPException(status_code=403, detail="Fleet managers only")

    trip = _get_fleet_trip(trip_id, user_org, db)
    if trip.current_stage < 4:
        raise HTTPException(status_code=409, detail="Complete Stage 4 first before notifying")

    recipient_org_id = str(trip.organization_id)
    title = "Trip Stage 4 Complete"
    body = (
        f"Trip {trip.trip_number} ({trip.origin} → {trip.destination}) "
        "has completed all factory exit procedures. The truck is now on its way."
    )

    from app.models.notification import Notification
    notif = Notification(
        recipient_org_id=trip.organization_id,
        recipient_role='logistic_partner',   # only LP owner sees this, not LP workers
        trip_id=trip.id,
        type="trip_complete",
        title=title,
        body=body,
    )
    db.add(notif)
    db.commit()
    db.refresh(notif)

    from app.services.ws_manager import manager
    message = {
        "type":        "trip_complete",
        "id":          str(notif.id),
        "trip_id":     str(trip.id),
        "trip_number": trip.trip_number,
        "origin":      trip.origin,
        "destination": trip.destination,
        "title":       title,
        "body":        body,
        "is_read":     False,
        "created_at":  notif.created_at.isoformat() if notif.created_at else None,
    }
    # Push only to LP owner connections — workers are excluded
    await manager.send_to_org_role(recipient_org_id, 'logistic_partner', message)

    # FCM: notify LP org that trip is complete
    try:
        fcm_service.send_to_org_users(
            trip.organization_id,
            "Trip Marked Complete",
            f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nMarked as complete.",
            {"type": "trip_complete", "trip_id": str(trip.id)},
            db,
        )
    except Exception:
        pass

    return {
        "success": True,
        "message": "LP owner notified.",
        "realtime_clients": manager.connected_count(recipient_org_id),
        "notification": notif.to_dict(),
    }


@router.patch("/trips/{trip_id}/cancel")
async def cancel_trip(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Cancel a trip (soft-cancel: status → 'cancelled', record kept in DB).
    - load_owner: can cancel trips belonging to their org.
    - logistic_partner / super_admin: can cancel trips in their org.
    When a load_owner cancels, the LP org receives a push notification.
    """
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)

    import uuid as _uuid_mod
    try:
        trip_uuid = _uuid_mod.UUID(trip_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid trip ID format")
    trip = db.query(Trip).filter(Trip.id == trip_uuid).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")

    # Access check
    if role_key in ('logistic_partner', 'super_admin'):
        if str(trip.organization_id) != str(user_org.organization_id):
            raise HTTPException(status_code=403, detail="Access denied")
    elif role_key == 'load_owner':
        if str(trip.load_owner_org_id) != str(user_org.organization_id):
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        raise HTTPException(status_code=403, detail="Access denied")

    if trip.status == 'cancelled':
        raise HTTPException(status_code=409, detail="Trip is already cancelled.")
    if trip.status == 'completed':
        raise HTTPException(status_code=409, detail="Completed trips cannot be cancelled.")
    if trip.rr_trip_id:
        # This cancel is local only; a trip in RR web is cancelled through RR (POST /api/rr/cancel-trip) by LP /
        # RR-ops, so RR and our app never disagree (user, 2026-11-20).
        raise HTTPException(status_code=423, detail=(
            "This trip is in RR web - ask the fleet manager (LP / RR Ops) to cancel it from the trip's menu."
            if role_key == 'load_owner' else
            "This trip is in RR web - use Cancel trip in the trip's menu (cancels it in RR too)."))

    trip.status = 'cancelled'

    # Also cancel the linked load requirement (it's tied to this trip)
    if getattr(trip, 'load_requirement_id', None):
        from app.models.load_requirement import LoadRequirement
        linked_load = db.query(LoadRequirement).filter(
            LoadRequirement.id == trip.load_requirement_id,
            LoadRequirement.status == 'assigned',
        ).first()
        if linked_load:
            linked_load.status = 'cancelled'

    db.commit()

    # ── Notify the LP org when a load_owner cancels ───────────────────────────
    if role_key == 'load_owner' and trip.organization_id:
        from app.models.notification import Notification
        from app.services.ws_manager import manager

        # Identify who cancelled (load owner org name if available)
        from app.models.company import Organization
        lo_org = db.query(Organization).filter(Organization.id == user_org.organization_id).first()
        canceller = lo_org.company_name if lo_org else "Load Owner"

        title = "Trip Cancelled"
        body = (
            f"Trip {trip.trip_number} ({trip.origin} → {trip.destination}) "
            f"has been cancelled by {canceller}."
        )
        notif = Notification(
            recipient_org_id=trip.organization_id,
            trip_id=trip.id,
            type="trip_cancelled",
            title=title,
            body=body,
        )
        db.add(notif)
        db.commit()
        db.refresh(notif)

        message = {
            "type":        "trip_cancelled",
            "id":          str(notif.id),
            "trip_id":     str(trip.id),
            "trip_number": trip.trip_number,
            "origin":      trip.origin,
            "destination": trip.destination,
            "title":       title,
            "body":        body,
            "is_read":     False,
            "created_at":  notif.created_at.isoformat() if notif.created_at else None,
        }
        await manager.send_to_org(str(trip.organization_id), message)

        # FCM: notify LP org of cancellation
        try:
            fcm_service.send_to_org_users(
                trip.organization_id,
                "Trip Cancelled",
                f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nCancelled by the load owner.",
                {"type": "trip_cancelled", "trip_id": str(trip.id)},
                db,
            )
        except Exception:
            pass

        # Notification + FCM: notify the assigned transporter directly
        if trip.transporter_user_id:
            from app.models.notification import Notification as _Notification
            t_title = "Trip Cancelled"
            t_body = (
                f"Trip {trip.trip_number} ({trip.origin} → {trip.destination}) "
                f"has been cancelled by the load owner."
            )
            t_notif = _Notification(
                recipient_user_id=trip.transporter_user_id,
                trip_id=trip.id,
                type="trip_cancelled",
                title=t_title,
                body=t_body,
            )
            db.add(t_notif)
            db.commit()
            db.refresh(t_notif)

            # WebSocket push to transporter
            t_ws_msg = {
                "type":        "trip_cancelled",
                "id":          str(t_notif.id),
                "trip_id":     str(trip.id),
                "trip_number": trip.trip_number,
                "origin":      trip.origin,
                "destination": trip.destination,
                "title":       t_title,
                "body":        t_body,
                "is_read":     False,
                "created_at":  t_notif.created_at.isoformat() if t_notif.created_at else None,
            }
            try:
                await manager.send_to_org(f"user:{str(trip.transporter_user_id)}", t_ws_msg)
            except Exception:
                pass

            # FCM push
            try:
                transporter_user = db.query(User).filter(User.id == trip.transporter_user_id).first()
                if transporter_user and transporter_user.fcm_token:
                    fcm_service.send_to_token(
                        transporter_user.fcm_token,
                        t_title,
                        t_body,
                        {"type": "trip_cancelled", "trip_id": str(trip.id)},
                    )
            except Exception:
                pass

    db.refresh(trip)
    return {"success": True, "message": "Trip cancelled successfully.", "trip": _enrich(trip, db)}


@router.post("/trips/{trip_id}/complete", status_code=200)
async def complete_trip(
    trip_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark a trip as completed (LP owner only). Notifies the load owner."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin'):
        raise HTTPException(status_code=403, detail="Only the logistic partner can mark a trip as completed")

    trip = _get_fleet_trip(trip_id, user_org, db)

    if trip.status == 'completed':
        raise HTTPException(status_code=409, detail="Trip is already completed.")
    if trip.status == 'cancelled':
        raise HTTPException(status_code=409, detail="Cancelled trips cannot be completed.")
    if (trip.current_stage or 0) < 5:
        raise HTTPException(status_code=400, detail="Trip can only be completed after all 5 stages are done.")

    trip.status = 'completed'
    db.commit()

    # Notify load owner if linked
    if trip.load_owner_org_id:
        from app.models.notification import Notification
        from app.services.ws_manager import manager
        from datetime import datetime, timezone

        title = "Trip Completed"
        body = (
            f"Your shipment {trip.trip_number} ({trip.origin} → {trip.destination}) "
            "has been marked as completed by the logistic partner."
        )
        notif = Notification(
            recipient_org_id=trip.load_owner_org_id,
            trip_id=trip.id,
            type="trip_complete",
            title=title,
            body=body,
        )
        db.add(notif)
        db.commit()
        db.refresh(notif)

        message = {
            "type":        "trip_complete",
            "id":          str(notif.id),
            "trip_id":     str(trip.id),
            "trip_number": trip.trip_number,
            "origin":      trip.origin,
            "destination": trip.destination,
            "title":       title,
            "body":        body,
            "is_read":     False,
            "created_at":  notif.created_at.isoformat() if notif.created_at else None,
        }
        await manager.send_to_org(str(trip.load_owner_org_id), message)

        # FCM: notify LO org that trip is completed
        try:
            fcm_service.send_to_org_users(
                trip.load_owner_org_id,
                "Trip Completed",
                f"Trip {trip.trip_number} | {trip.origin} → {trip.destination}\nYour shipment has been completed by the fleet partner.",
                {"type": "trip_complete", "trip_id": str(trip.id)},
                db,
            )
        except Exception:
            pass

    db.refresh(trip)
    return {"success": True, "message": "Trip marked as completed.", "trip": _enrich(trip, db)}


# ─── Transporter Endpoints ────────────────────────────────────────────────────

class AssignTransporterPayload(BaseModel):
    transporter_user_id: str


@router.post("/trips/{trip_id}/assign-transporter", status_code=200)
def assign_transporter(
    trip_id: str,
    payload: AssignTransporterPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """LP assigns a transporter user to upload the loading slip for a trip."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin'):
        raise HTTPException(status_code=403, detail="Only the logistic partner can assign a transporter.")

    trip = _get_fleet_trip(trip_id, user_org, db)
    if trip.current_stage < 2:
        raise HTTPException(status_code=409, detail="Trip must reach Stage 2 before assigning a transporter.")

    # Verify the target user exists and has transporter role
    import uuid as _uuid_mod
    try:
        t_uid = _uuid_mod.UUID(payload.transporter_user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid transporter user ID.")

    transporter_user = db.query(User).filter(User.id == t_uid).first()
    if not transporter_user:
        raise HTTPException(status_code=404, detail="Transporter user not found.")

    transporter_org = db.query(UserOrganization).filter(
        UserOrganization.user_id == t_uid,
        UserOrganization.status == 'active'
    ).first()
    if not transporter_org:
        raise HTTPException(status_code=400, detail="Transporter does not have an active profile.")

    t_role_key = _get_role_key(transporter_org, db)
    if t_role_key != 'transporter':
        raise HTTPException(status_code=400, detail="The selected user is not a registered transporter.")

    trip.transporter_user_id = t_uid

    # Resolve vehicle_provider_id for complete-trip: use transporter org's rr_company_id
    # if set, else default to Rolling Radius LP id.
    from app.models.company import Organization
    _RR_DEFAULT = "62d66794e54f47829a886a1d"
    transporter_rr_company_id = _RR_DEFAULT
    if transporter_org and transporter_org.organization_id:
        t_org = db.query(Organization).filter(
            Organization.id == transporter_org.organization_id
        ).first()
        if t_org and t_org.rr_company_id:
            transporter_rr_company_id = t_org.rr_company_id
    trip.transporter_rr_company_id = transporter_rr_company_id

    db.commit()
    db.refresh(trip)
    return {"success": True, "message": f"Transporter {transporter_user.full_name} assigned.", "trip": _enrich(trip, db)}


@router.get("/trips/transporter/assigned", status_code=200)
def get_transporter_trips(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get all trips assigned to the current transporter user."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key != 'transporter':
        raise HTTPException(status_code=403, detail="Transporter access only.")

    trips = db.query(Trip).filter(
        Trip.transporter_user_id == current_user.id,
        Trip.status != 'cancelled',
    ).order_by(Trip.created_at.desc()).all()

    return {"success": True, "trips": _enrich_bulk(trips, db)}


@router.post("/trips/{trip_id}/transporter-loading-slip", status_code=200)
async def transporter_upload_loading_slip(
    trip_id: str,
    slip: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Transporter uploads the loading slip for their assigned trip."""
    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key != 'transporter':
        raise HTTPException(status_code=403, detail="Transporter access only.")

    import uuid as _uuid_mod
    try:
        uid = _uuid_mod.UUID(trip_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid trip ID.")

    trip = db.query(Trip).filter(Trip.id == uid).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")

    if str(trip.transporter_user_id) != str(current_user.id):
        raise HTTPException(status_code=403, detail="This trip is not assigned to you.")

    if trip.current_stage < 2:
        raise HTTPException(status_code=409, detail="Trip is not yet at the loading slip stage.")

    if trip.s2_loading_slip_url or trip.rr_loading_slip_url:
        raise HTTPException(status_code=409, detail="Loading slip has already been uploaded.")

    upload_dir = Path(f"uploads/trips/{trip_id}")
    ext = Path(slip.filename).suffix if slip.filename else '.jpg'
    filename = f"loading_slip_{_uuid_module.uuid4().hex}{ext}"
    file_path = upload_dir / filename
    content = await slip.read()
    slip_upload = describe_upload(content, slip.filename, slip.content_type)
    write_disk_copy(file_path, content)

    trip.s2_loading_slip_url = f"/uploads/trips/{trip_id}/{filename}"
    save_loading_slip(db, trip=trip, doc_type='loading_slip', url_path=trip.s2_loading_slip_url,
                      file_name=filename, upload=slip_upload, user=current_user, role_key=role_key,
                      org_id=user_org.organization_id, uploaded_via='transporter')
    db.commit()
    db.refresh(trip)

    return {"success": True, "message": "Loading slip uploaded successfully.", "trip": _enrich(trip, db)}


# ─── Transporter Search (used by LP to find transporters) ────────────────────

@router.get("/transporters/search", status_code=200)
def search_transporters(
    q: str = Query(..., min_length=2),
    limit: int = Query(10, le=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """LP searches for registered transporters by name or company."""
    from sqlalchemy import or_, func
    from app.models.company import Organization

    user_org = _get_user_org(current_user, db)
    role_key = _get_role_key(user_org, db)
    if role_key not in ('logistic_partner', 'super_admin'):
        raise HTTPException(status_code=403, detail="Only logistic partners can search transporters.")

    rows = (
        db.query(
            User.id.label('user_id'),
            User.full_name.label('full_name'),
            User.phone.label('phone'),
            Organization.company_name.label('company_name'),
            Organization.city.label('city'),
        )
        .join(UserOrganization, UserOrganization.user_id == User.id)
        .join(Role, Role.id == UserOrganization.role_id)
        .outerjoin(Organization, Organization.id == UserOrganization.organization_id)
        .filter(
            UserOrganization.status == 'active',
            Role.role_key == 'transporter',
            or_(
                User.full_name.ilike(f'%{q}%'),
                User.phone.ilike(f'%{q}%'),
                Organization.company_name.ilike(f'%{q}%'),
            )
        )
        .limit(limit)
        .all()
    )

    return {
        "success": True,
        "transporters": [
            {
                "user_id": str(r.user_id),
                "full_name": r.full_name,
                "phone": r.phone,
                "company_name": r.company_name,
                "city": r.city or '',
            }
            for r in rows
        ]
    }


# ─── Internal enrichment ─────────────────────────────────────────────────────

def _enrich_bulk(trips: list, db: Session) -> list:
    """Batch-enrich a list of trips — 4 queries total regardless of trip count."""
    if not trips:
        return []

    from app.models.company import Organization
    from app.models.vehicle import Vehicle
    from app.models.driver import Driver

    # Collect unique IDs
    vehicle_ids = {t.vehicle_id for t in trips if t.vehicle_id}
    driver_ids  = {t.driver_id  for t in trips if t.driver_id}
    org_ids     = {t.organization_id for t in trips if t.organization_id} | \
                  {t.load_owner_org_id for t in trips if t.load_owner_org_id}

    # Collect submitted_by user IDs for stage attribution
    submitter_ids = set()
    for t in trips:
        for attr in ['s1_submitted_by', 's2_submitted_by', 's3_submitted_by', 's4_submitted_by', 's5_submitted_by']:
            uid = getattr(t, attr, None)
            if uid:
                submitter_ids.add(uid)

    # Single query per type
    vehicles  = {v.id: v for v in db.query(Vehicle).filter(Vehicle.id.in_(vehicle_ids)).all()} if vehicle_ids else {}
    drivers   = {d.id: d for d in db.query(Driver).filter(Driver.id.in_(driver_ids)).all()}   if driver_ids  else {}
    orgs      = {o.id: o for o in db.query(Organization).filter(Organization.id.in_(org_ids)).all()} if org_ids else {}
    submitters = {u.id: u for u in db.query(User).filter(User.id.in_(submitter_ids)).all()} if submitter_ids else {}

    result = []
    for trip in trips:
        data = trip.to_dict()
        # Strip draft_data from list responses — it can contain large base64 blobs
        # (e.g. Aadhaar / DL images) that bloat the payload significantly.
        # draft_data is only needed when resuming a single draft form.
        data.pop("draft_data", None)
        v = vehicles.get(trip.vehicle_id)
        data["vehicle_plate"] = v.vehicle_number if v else None
        data["vehicle_model"] = v.model if v else None
        d = drivers.get(trip.driver_id)
        data["driver_name"] = d.full_name if d else None
        lp_org = orgs.get(trip.organization_id)
        data["lp_org_name"] = lp_org.company_name if lp_org else None
        lo_org = orgs.get(trip.load_owner_org_id)
        data["load_owner_org_name"] = lo_org.company_name if lo_org else None
        # Stage submitter usernames
        for i, attr in enumerate(['s1_submitted_by', 's2_submitted_by', 's3_submitted_by', 's4_submitted_by', 's5_submitted_by'], 1):
            uid = getattr(trip, attr, None)
            u = submitters.get(uid) if uid else None
            data[f's{i}_submitted_by_username'] = u.username if u else None
        result.append(data)

    return result


def _enrich(trip: Trip, db: Session) -> dict:
    """Add vehicle plate, driver name, and org names to trip dict."""
    from app.models.company import Organization

    data = trip.to_dict()

    # Vehicle plate
    if trip.vehicle_id:
        try:
            from app.models.vehicle import Vehicle
            v = db.query(Vehicle).filter(Vehicle.id == trip.vehicle_id).first()
            data["vehicle_plate"] = v.vehicle_number if v else None
            data["vehicle_model"] = v.model if v else None
        except Exception:
            data["vehicle_plate"] = None
            data["vehicle_model"] = None

    # Driver name
    if trip.driver_id:
        try:
            from app.models.driver import Driver
            d = db.query(Driver).filter(Driver.id == trip.driver_id).first()
            data["driver_name"] = d.full_name if d else None
        except Exception:
            data["driver_name"] = None

    # LP org name (the trip's own organisation)
    try:
        lp_org = db.query(Organization).filter(Organization.id == trip.organization_id).first()
        data["lp_org_name"] = lp_org.company_name if lp_org else None
    except Exception:
        data["lp_org_name"] = None

    # Load owner org name
    if trip.load_owner_org_id:
        try:
            lo_org = db.query(Organization).filter(Organization.id == trip.load_owner_org_id).first()
            data["load_owner_org_name"] = lo_org.company_name if lo_org else None
        except Exception:
            data["load_owner_org_name"] = None
    else:
        data["load_owner_org_name"] = None

    # Transporter name
    if trip.transporter_user_id:
        try:
            t_user = db.query(User).filter(User.id == trip.transporter_user_id).first()
            data["transporter_name"] = t_user.full_name if t_user else None
            data["transporter_phone"] = t_user.phone if t_user else None
        except Exception:
            data["transporter_name"] = None
            data["transporter_phone"] = None
    else:
        data["transporter_name"] = None
        data["transporter_phone"] = None

    # Stage submitter usernames
    submitter_ids = [
        getattr(trip, f's{i}_submitted_by', None)
        for i in range(1, 6)
    ]
    unique_ids = {uid for uid in submitter_ids if uid}
    if unique_ids:
        users_map = {u.id: u for u in db.query(User).filter(User.id.in_(unique_ids)).all()}
    else:
        users_map = {}
    for i, uid in enumerate(submitter_ids, 1):
        u = users_map.get(uid) if uid else None
        data[f's{i}_submitted_by_username'] = u.username if u else None

    return data
