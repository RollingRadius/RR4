"""RR records screens (side menu "RR records", md/RR_QUICK_ADD_REDESIGN_PLAN.md): read RR web's own records the way RR web's
CSR dashboard does (md/RR_WEB_SCREENS_ALL_OPTIONS.md section 1). Read-only here; LP and RR-ops only, through the org's RR session.

Step 2 (2026-12-10): the Vehicles list with RR web's Find filters, and one vehicle's details (also what Clone copies).
Differences from RR web's screen, on purpose (RR web bugs, section 1.1): the filters stay while paging; verification offers
RR's real values (Verified / Not Verified / Pending; RR web offers "Rejected", which never matches); the owner is shown.
"""
import json
import logging
import re
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.v1.rr_sync import _clean_rc_query, _extract_phone, _require_rr_session_role, _resolve_org_rr_token
from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User

logger = logging.getLogger(__name__)
router = APIRouter()

_OBJECT_ID = re.compile(r"^[0-9a-f]{24}$")
_RC = "Registration Certificate"
_VEHICLE_EMBED = {
    "engine.model": 1, "created_by": 1, "created_by_company": 1,
    "travel_locations.city": 1, "travel_locations.state": 1,
}


def _object_id(value: str | None, field: str) -> str | None:
    """RR ids are 24 hex characters; anything else is refused before it reaches RR's query."""
    if not value:
        return None
    if not _OBJECT_ID.match(value):
        raise HTTPException(status_code=422, detail=f"{field} is not a valid RR id")
    return value


def _rc_contains_regex(rc: str) -> str:
    """RC "contains" pattern (RR web's Find matches any part; people often type the last 4 digits). `rc` is cleaned to
    A-Z0-9 and RR may store spaces or dashes between characters, so allow those."""
    return r"[\s\-]*".join(rc)


async def _rr_get(path: str, token: str, params: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=20) as client:
            resp = await client.get(f"{settings.RR_API_BASE}/{path}", params=params or {},
                                    headers={"Authorization": f"Bearer {token}"})
    except Exception as exc:
        logger.error(f"RR records read error ({path}): {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR web - try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="This record is not in RR web")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"RR web could not be read ({resp.status_code})")
    return resp.json()


def _ref(obj, *fields) -> dict | None:
    """An embedded RR record as {id, name, ...}; None when RR did not embed it (deleted or missing)."""
    if not isinstance(obj, dict):
        return None
    out = {"id": str(obj.get("_id") or ""), "name": obj.get("name") or ""}
    for f in fields:
        out[f] = _extract_phone(obj.get(f)) if f == "phone" else obj.get(f)
    return out


def _file_id(photo) -> str:
    """A photo reference as stored (an id) or embedded (a files record)."""
    return str(photo.get("_id") if isinstance(photo, dict) else photo or "")


def _rc_of(v: dict) -> str:
    for ident in v.get("identities") or []:
        if ident.get("id_name") == _RC:
            return ident.get("number") or ""
    return ""


def _travel(v: dict) -> list[dict]:
    rows = []
    for t in v.get("travel_locations") or []:
        rows.append({
            "location_type": t.get("location_type"),
            "location_purpose": t.get("location_purpose"),
            "city": _ref(t.get("city")),
            "state": _ref(t.get("state")),
        })
    return rows


def _row(v: dict) -> dict:
    """One vehicle as a list row."""
    body = v.get("body") or {}
    owner = _ref(v.get("created_by"), "phone")
    company = _ref(v.get("created_by_company"))
    places = []
    for t in _travel(v):
        place = t["city"] if t["location_type"] == "City" else t["state"]
        if place and place["name"] and place["name"] not in places:
            places.append(place["name"])
    return {
        "vehicle_id": str(v.get("_id") or ""),
        "rc_number": _rc_of(v),
        "model": (_ref((v.get("engine") or {}).get("model")) or {}).get("name") or "",
        "body_type": body.get("body_type"),
        "number_of_wheels": body.get("number_of_wheels"),
        "carrying_capacity": body.get("carrying_capacity"),
        "capacity_unit": body.get("capacity_unit"),
        "owner": owner,
        "company": company,
        "travel_places": places,
        "verification": v.get("verification") or "",
        "created_at": v.get("_created"),
    }


@router.get("/records/vehicles", summary="RR web's Vehicles list with its Find filters (newest first, paged)")
async def list_rr_vehicles(
    rc: str = Query("", description="Any part of the RC number"),
    state_id: str | None = Query(None, description="Travel state (RR id)"),
    city_id: str | None = Query(None, description="Travel city (RR id)"),
    company_id: str | None = Query(None, description="Owner company (RR id)"),
    owner_user_id: str | None = Query(None, description="Owner person (RR id) - ours; RR web filters by company only"),
    verification: Literal["Verified", "Not Verified", "Pending"] | None = Query(None),
    page: int = Query(1, ge=1, le=500),
    per_page: int = Query(20, ge=5, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    rc = _clean_rc_query(rc)
    where: list[dict] = []
    if rc:
        if len(rc) < 2:
            return {"items": [], "page": page, "per_page": per_page, "total": 0, "has_more": False}
        where.append({"identities": {"$elemMatch": {"id_name": _RC, "number": {"$regex": _rc_contains_regex(rc), "$options": "i"}}}})
    for field, value, name in (("travel_locations.state", state_id, "state_id"), ("travel_locations.city", city_id, "city_id"),
                               ("created_by_company", company_id, "company_id"), ("created_by", owner_user_id, "owner_user_id")):
        if _object_id(value, name):
            where.append({field: {"$eq": value}})
    if verification:
        where.append({"verification": {"$eq": verification}})

    token = await _resolve_org_rr_token("", db, current_user)
    params = {
        "page": page, "max_results": per_page,
        "sort": json.dumps([("_created", -1)]),
        "embedded": json.dumps(_VEHICLE_EMBED),
    }
    if where:
        params["where"] = json.dumps({"$and": where})
    body = await _rr_get("vehicles", token, params)
    items = [_row(v) for v in body.get("_items") or []]
    total = (body.get("_meta") or {}).get("total")
    has_more = (page * per_page < total) if isinstance(total, int) else len(items) == per_page
    return {"items": items, "page": page, "per_page": per_page, "total": total, "has_more": has_more}


@router.get("/records/vehicles/{vehicle_id}", summary="One RR web vehicle: every section RR web's Edit shows")
async def get_rr_vehicle(
    vehicle_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    _object_id(vehicle_id, "vehicle_id")
    token = await _resolve_org_rr_token("", db, current_user)
    embed = {**_VEHICLE_EMBED, "crew.worker": 1, "insurance.insured_by_company": 1}
    v = await _rr_get(f"vehicles/{vehicle_id}", token, {"embedded": json.dumps(embed)})
    engine = v.get("engine") or {}
    body = v.get("body") or {}
    ins = v.get("insurance") or {}
    return {
        **_row(v),
        "engine": {
            "model": _ref(engine.get("model")),
            "engine_number": engine.get("engine_number"),
            "make_year": engine.get("make_year"),
        },
        "body": {k: body.get(k) for k in ("body_type", "number_of_wheels", "axle_type", "carrying_capacity", "capacity_unit",
                                          "body_length_in_feet", "body_height_in_feet")},
        "travel_locations": _travel(v),
        "papers": [{"id_name": i.get("id_name"), "number": i.get("number"),
                    "photo_count": len([p for p in i.get("photos") or [] if p.get("photo")]),
                    "photos": [{"file_id": _file_id(p.get("photo")), "side": p.get("side")} for p in i.get("photos") or [] if p.get("photo")]}
                   for i in v.get("identities") or []],
        "insurance": None if not ins else {
            "policy_number": ins.get("policy_number"),
            "insured_by": _ref(ins.get("insured_by_company")),
            "expiry_date": ins.get("expiry_date"),
            "main_declared_value": ins.get("main_declared_value"),
            "currency": ins.get("currency"),
            "photo_count": len(ins.get("photos") or []),
            "photo_ids": [_file_id(p.get("photo")) for p in ins.get("photos") or [] if p.get("photo")],
        },
        "crew": [{"person": _ref(c.get("worker"), "phone"), "position": c.get("position"), "assigned_at": c.get("assigned_at")}
                 for c in v.get("crew") or []],
        "gallery_count": len(v.get("photos") or []),
        "gallery_ids": [_file_id(p.get("photo")) for p in v.get("photos") or [] if p.get("photo")],
        "source": v.get("source"),
        "updated_at": v.get("_updated"),
    }


# ═══════════════════════════════ Vehicle Edit (step 3) ═══════════════════════════════════════════════════════════════
# RR web's Edit Vehicle, section by section (md/RR_WEB_SCREENS_ALL_OPTIONS.md 1.4; edit-vehicle.component.ts,
# verify-vehicle, vehicle-engine, vehicle-body, company-identities). Every save: read the truck fresh from RR web (its
# current _etag and lists), build the section as RR web builds it, PATCH vehicles/{id} with If-Match and `_id` in the body
# (RR's hooks need it), photos first to RR's /files as RR web does. RR then writes vehicles + vehicles_versions +
# user_interactions and rebuilds vehicle_indexes itself. NOTHING is written to our database.
# On purpose, unlike RR web's screen (its bugs, section 1.4): body numbers go as numbers and the wheels are always sent
# (RR resets missing wheels to 6); one fresh etag per save (no 412 from a stale page); insurance photos are sent as ids.

from datetime import date as _date, datetime as _dt, time as _time, timedelta as _td, timezone as _tz

from fastapi import File, Form, UploadFile
from pydantic import BaseModel, Field

from app.api.v1.rr_sync import _rr_refusal

_IST = _tz(_td(hours=5, minutes=30))
_MAX_FILE = 5 * 1024 * 1024                                   # RR web's own limit for these uploads
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg"}
_PAPER_TYPES = _IMAGE_TYPES | {"image/gif", "application/pdf", "application/msword",
                               "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
_WHEELS = (4, 6, 8, 10, 12, 14, 16, 18, 22)
_PURPOSES = Literal["Head Office", "Operational Location", "Branch", "Warehouse", "Other"]
_PAPER_LIMITS = {"Registration Certificate": (9, 10), "PUC Certificate": (1, 20), "Permit": (1, 20), "Fitness Certificate": (16, 16)}


def _now_iso() -> str:
    return _dt.now(_tz.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _expiry_as_rr_web(d: _date) -> str:
    """RR web's insurance date: the picked day + 1 at local (India) midnight, in UTC - e.g. 10 Dec -> 2026-12-10T18:30:00."""
    return _dt.combine(d + _td(days=1), _time(0, 0), _IST).astimezone(_tz.utc).strftime("%Y-%m-%dT%H:%M:%S")


async def _edit_context(vehicle_id: str, current_user: User, db: Session) -> tuple[str, dict]:
    _require_rr_session_role(current_user, db)
    _object_id(vehicle_id, "vehicle_id")
    token = await _resolve_org_rr_token("", db, current_user)
    return token, await _rr_get(f"vehicles/{vehicle_id}", token)


async def _save(vehicle_id: str, token: str, now: dict, section: dict, action: str, current_user: User, db: Session) -> dict:
    """PATCH the section as RR web does, then return the truck as the details screen shows it."""
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            resp = await client.patch(f"{settings.RR_API_BASE}/vehicles/{vehicle_id}", json={**section, "_id": vehicle_id},
                                      headers={"Authorization": f"Bearer {token}", "If-Match": now.get("_etag") or ""})
    except Exception as exc:
        logger.error(f"RR vehicle edit error ({action}): {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR web - nothing was saved, try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code == 412:
        raise HTTPException(status_code=422, detail="This vehicle was changed in RR web a moment ago - open it again and repeat the change")
    if resp.status_code not in (200, 201):
        raise _rr_refusal(resp, action)
    return await get_rr_vehicle(vehicle_id, current_user=current_user, db=db)


async def _upload(token: str, f: UploadFile, allowed: set[str]) -> str:
    """One file to RR's /files, the way RR web uploads it (multipart field `file`); its RR id."""
    content = await f.read()
    ctype = (f.content_type or "").lower()
    if ctype not in allowed:
        raise HTTPException(status_code=422, detail=f"{f.filename}: this file type is not accepted here")
    if not content or len(content) > _MAX_FILE:
        raise HTTPException(status_code=422, detail=f"{f.filename}: the file must be smaller than 5 MB")
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=60) as client:
            resp = await client.post(f"{settings.RR_API_BASE}/files", files={"file": (f.filename or "file", content, ctype)},
                                     headers={"Authorization": f"Bearer {token}"})
    except Exception as exc:
        logger.error(f"RR file upload error: {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR web - nothing was saved, try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code not in (200, 201) or not (resp.json() or {}).get("_id"):
        raise _rr_refusal(resp, "the file")
    return resp.json()["_id"]


def _ids(raw: str | None, field: str) -> list[str]:
    """A JSON list of RR file ids sent in a form field."""
    try:
        values = json.loads(raw or "[]")
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{field} must be a list")
    if not isinstance(values, list):
        raise HTTPException(status_code=422, detail=f"{field} must be a list")
    return [_object_id(str(v), field) for v in values]


class VerificationEdit(BaseModel):
    verification: Literal["Verified", "Not Verified", "Pending"]


class EngineEdit(BaseModel):
    model_id: str
    engine_number: str = Field(min_length=1, max_length=11)
    make_year: int | None = Field(None, ge=1900, le=_dt.now().year)


class BodyEdit(BaseModel):
    body_type: str | None = Field(None, max_length=60)
    number_of_wheels: int | None = None
    axle_type: Literal["Single", "Double", "Triple", "Multiple"] | None = None
    carrying_capacity: int = Field(ge=100, le=70000)
    capacity_unit: Literal["KG", "Litres"]
    body_length_in_feet: int = Field(ge=4, le=64)
    body_height_in_feet: int = Field(ge=4, le=30)


class TravelRow(BaseModel):
    location_type: Literal["City", "State"]
    location_purpose: _PURPOSES
    city_id: str | None = None
    state_id: str | None = None


class TravelEdit(BaseModel):
    rows: list[TravelRow] = Field(max_length=30)


class CrewRow(BaseModel):
    worker_id: str
    position: Literal["Driver", "Helper"]


class CrewEdit(BaseModel):
    rows: list[CrewRow] = Field(max_length=20)


@router.patch("/records/vehicles/{vehicle_id}/verification", summary="Edit Vehicle: verification (RR web's Verify)")
async def edit_vehicle_verification(vehicle_id: str, body: VerificationEdit, current_user: User = Depends(get_current_user),
                                    db: Session = Depends(get_db)):
    token, now = await _edit_context(vehicle_id, current_user, db)
    return await _save(vehicle_id, token, now, {"verification": body.verification}, "the verification", current_user, db)


@router.patch("/records/vehicles/{vehicle_id}/engine", summary="Edit Vehicle: engine (model, engine number, make year)")
async def edit_vehicle_engine(vehicle_id: str, body: EngineEdit, current_user: User = Depends(get_current_user),
                              db: Session = Depends(get_db)):
    _object_id(body.model_id, "model_id")
    token, now = await _edit_context(vehicle_id, current_user, db)
    engine = {"model": body.model_id, "engine_number": body.engine_number.strip(), "make_year": body.make_year}
    return await _save(vehicle_id, token, now, {"engine": engine}, "the engine", current_user, db)


@router.patch("/records/vehicles/{vehicle_id}/body", summary="Edit Vehicle: body")
async def edit_vehicle_body(vehicle_id: str, body: BodyEdit, current_user: User = Depends(get_current_user),
                            db: Session = Depends(get_db)):
    if body.number_of_wheels is not None and body.number_of_wheels not in _WHEELS:
        raise HTTPException(status_code=422, detail=f"Wheels must be one of {', '.join(map(str, _WHEELS))}")
    token, now = await _edit_context(vehicle_id, current_user, db)
    wheels = body.number_of_wheels if body.number_of_wheels is not None else (now.get("body") or {}).get("number_of_wheels")
    section = {k: v for k, v in {
        "body_type": (body.body_type or "").strip() or None, "axle_type": body.axle_type, "number_of_wheels": wheels,
    }.items() if v is not None}                                 # RR web leaves empty type / axle / wheels out
    section.update(carrying_capacity=body.carrying_capacity, capacity_unit=body.capacity_unit,
                   body_length_in_feet=body.body_length_in_feet, body_height_in_feet=body.body_height_in_feet)
    return await _save(vehicle_id, token, now, {"body": section}, "the body", current_user, db)


@router.put("/records/vehicles/{vehicle_id}/travel-locations", summary="Edit Vehicle: travel locations (whole list)")
async def edit_vehicle_travel(vehicle_id: str, body: TravelEdit, current_user: User = Depends(get_current_user),
                              db: Session = Depends(get_db)):
    rows = []
    for r in body.rows:
        place = r.city_id if r.location_type == "City" else r.state_id
        if not place:
            raise HTTPException(status_code=422, detail=f"Pick the {r.location_type.lower()} of every travel location")
        _object_id(place, "city_id" if r.location_type == "City" else "state_id")
        rows.append({"location_type": r.location_type, "location_purpose": r.location_purpose,
                     ("city" if r.location_type == "City" else "state"): place})
    token, now = await _edit_context(vehicle_id, current_user, db)
    return await _save(vehicle_id, token, now, {"travel_locations": rows}, "the travel locations", current_user, db)


@router.put("/records/vehicles/{vehicle_id}/crew", summary="Edit Vehicle: crew (whole list; driver / helper)")
async def edit_vehicle_crew(vehicle_id: str, body: CrewEdit, current_user: User = Depends(get_current_user),
                            db: Session = Depends(get_db)):
    for r in body.rows:
        _object_id(r.worker_id, "worker_id")
    token, now = await _edit_context(vehicle_id, current_user, db)
    kept = {(str(c.get("worker")), c.get("position")): c.get("assigned_at") for c in now.get("crew") or []}
    stamp = _now_iso()
    crew = [{"worker": r.worker_id, "position": r.position, "assigned_at": kept.get((r.worker_id, r.position)) or stamp}
            for r in body.rows]                                  # an unchanged member keeps his assigned time
    return await _save(vehicle_id, token, now, {"crew": crew}, "the crew", current_user, db)


@router.post("/records/vehicles/{vehicle_id}/gallery", summary="Edit Vehicle: gallery photos (keep + add, up to 6)")
async def edit_vehicle_gallery(vehicle_id: str, keep_ids: str = Form("[]"), files: list[UploadFile] = File(default=[]),
                               current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    keep = _ids(keep_ids, "keep_ids")
    if len(keep) + len(files) > 6:
        raise HTTPException(status_code=422, detail="A vehicle can have up to 6 photos")
    token, now = await _edit_context(vehicle_id, current_user, db)
    current = {_file_id(p.get("photo")) for p in now.get("photos") or []}
    if not set(keep) <= current:
        raise HTTPException(status_code=422, detail="A kept photo is no longer on this vehicle - open it again")
    new = [await _upload(token, f, _IMAGE_TYPES) for f in files]
    return await _save(vehicle_id, token, now, {"photos": [{"photo": i} for i in keep + new]}, "the photos", current_user, db)


@router.post("/records/vehicles/{vehicle_id}/papers", summary="Edit Vehicle: add or edit one paper (RC / PUC / Permit / Fitness)")
async def edit_vehicle_paper(
    vehicle_id: str,
    id_name: Literal["Registration Certificate", "PUC Certificate", "Permit", "Fitness Certificate"] = Form(...),
    number: str = Form(...),
    index: int | None = Form(None, description="The paper to edit (its place in the list); empty = add a paper"),
    front_keep_id: str | None = Form(None), back_keep_id: str | None = Form(None),
    front: UploadFile | None = File(None), back: UploadFile | None = File(None),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    number = number.strip().upper()
    low, high = _PAPER_LIMITS[id_name]
    if not low <= len(number) <= high:
        raise HTTPException(status_code=422, detail=f"{id_name} number must be {low if low == high else f'{low} to {high}'} characters")
    for v, f in ((front_keep_id, "front_keep_id"), (back_keep_id, "back_keep_id")):
        _object_id(v, f)
    token, now = await _edit_context(vehicle_id, current_user, db)
    papers = list(now.get("identities") or [])
    if index is None:
        if id_name != "Permit" and any(p.get("id_name") == id_name for p in papers):
            raise HTTPException(status_code=422, detail=f"This vehicle already has a {id_name} - edit it instead")
        if front is None:
            raise HTTPException(status_code=422, detail="Add the front side photo")
        entry: dict = {}
    else:
        if not 0 <= index < len(papers):
            raise HTTPException(status_code=422, detail="This paper is no longer on the vehicle - open it again")
        if id_name != "Permit" and any(p.get("id_name") == id_name for i, p in enumerate(papers) if i != index):
            raise HTTPException(status_code=422, detail=f"This vehicle already has a {id_name}")
        entry = dict(papers[index])                            # RR web edits in place: other fields (expiry date ...) stay
        old = {p.get("side") or "Front": _file_id(p.get("photo")) for p in entry.get("photos") or [] if p.get("photo")}
        for keep, side in ((front_keep_id, "Front"), (back_keep_id, "Back")):
            if keep and keep != old.get(side):
                raise HTTPException(status_code=422, detail="A kept photo is no longer on this paper - open it again")
    if id_name == "Registration Certificate":                  # RR's own RC rules, checked BEFORE any file goes up
        if number.isalpha() or number.isdigit():
            raise HTTPException(status_code=422, detail="Invalid RC number")
        same = await _rr_get("vehicles", token, {"where": json.dumps({"$and": [
            {"_id": {"$ne": vehicle_id}},
            {"identities": {"$elemMatch": {"id_name": "Registration Certificate",
                                           "number": {"$regex": f"^{re.escape(number)}$", "$options": "i"}}}}]}),
            "max_results": 1, "projection": json.dumps({"_id": 1})})
        if same.get("_items"):
            raise HTTPException(status_code=422, detail="Another vehicle in RR already has this RC number")
    front_id = await _upload(token, front, _PAPER_TYPES) if front is not None else front_keep_id
    back_id = await _upload(token, back, _PAPER_TYPES) if back is not None else back_keep_id
    if not front_id:
        raise HTTPException(status_code=422, detail="Add the front side photo")
    entry.update(id_name=id_name, number=number,
                 photos=[{"photo": front_id, "side": "Front"}] + ([{"photo": back_id, "side": "Back"}] if back_id else []))
    if index is None:
        papers.append(entry)
    else:
        papers[index] = entry
    return await _save(vehicle_id, token, now, {"identities": papers}, "the paper", current_user, db)


@router.post("/records/vehicles/{vehicle_id}/insurance", summary="Edit Vehicle: insurance (new files replace the old ones)")
async def edit_vehicle_insurance(
    vehicle_id: str,
    policy_number: str = Form(..., min_length=1, max_length=60),
    insured_by_company_id: str = Form(...),
    expiry_date: _date = Form(..., description="The day the policy ends (YYYY-MM-DD), today or later"),
    main_declared_value: float = Form(..., ge=0),
    currency: Literal["INR"] = Form("INR", description="INR only (user 2026-12-11)"),
    files: list[UploadFile] = File(default=[]),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    _object_id(insured_by_company_id, "insured_by_company_id")
    if expiry_date < _dt.now(_IST).date():
        raise HTTPException(status_code=422, detail="The insurance end date cannot be in the past")
    if len(files) > 10:
        raise HTTPException(status_code=422, detail="Up to 10 insurance files")
    token, now = await _edit_context(vehicle_id, current_user, db)
    if files:
        photos = [{"photo": await _upload(token, f, _PAPER_TYPES)} for f in files]
    else:
        photos = [{"photo": _file_id(p.get("photo"))} for p in (now.get("insurance") or {}).get("photos") or [] if p.get("photo")]
    insurance = {"policy_number": policy_number.strip(), "insured_by_company": insured_by_company_id,
                 "expiry_date": _expiry_as_rr_web(expiry_date), "main_declared_value": main_declared_value,
                 "currency": currency, "photos": photos}
    return await _save(vehicle_id, token, now, {"insurance": insurance}, "the insurance", current_user, db)


@router.delete("/records/vehicles/{vehicle_id}", summary="Delete a vehicle - RR web's Delete (RR refuses it: 'Vehicles can not be deleted')")
async def delete_rr_vehicle(vehicle_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """RR web's Vehicles Delete (md/RR_WEB_SCREENS_ALL_OPTIONS.md 1.5): "Are You Sure?" (in the app) -> DELETE vehicles/{id}.
    RR's hook refuses every vehicle delete (400 "Vehicles can not be deleted", nothing written); its answer is passed on."""
    token, now = await _edit_context(vehicle_id, current_user, db)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            resp = await client.delete(f"{settings.RR_API_BASE}/vehicles/{vehicle_id}",
                                       headers={"Authorization": f"Bearer {token}", "If-Match": now.get("_etag") or ""})
    except Exception as exc:
        logger.error(f"RR vehicle delete error: {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR web - nothing was deleted, try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code in (200, 204):
        return {"vehicle_id": vehicle_id, "deleted": True}
    try:
        body = resp.json()
    except ValueError:
        body = {}
    msg = (body.get("_error") or {}).get("message") if isinstance(body.get("_error"), dict) else body.get("_error")
    msg = msg or body.get("message") or body.get("statusText") or (resp.text or "")[:200]
    raise HTTPException(status_code=422, detail=f"RR refused the delete: {msg}")


# ── Companies (RR web's Companies list, md/RR_WEB_SCREENS_ALL_OPTIONS.md 2.1, user 2026-12-10) ─────────────────────────────
# RR web (rrbc-web dashboard/crud/list companies + rest-api findUsingPattern): GET get_all_companies?page&max_results=10
# &sort=[("_created",-1)]&where={"$or":[name / business_type / company_functions starting with the text]}&embedded=...
# &match=<the same $or, or {}>. RR's get_all_companies (rrbc-api companies/app.py) uses `match`, sorts newest first itself,
# also matches the owner's phone (it reads the first $or value), and returns each company with its places + workers + _etag.
_COMPANY_SEARCH_FIELDS = ("name", "business_type", "company_functions")
_REGEX_SPECIAL = re.compile(r"([.*+?^${}()|\[\]\\])")
_COMPANY_EMBED = "{\"created_by\":1,\"csr\":1,\"operation_locations.workers.worker\":1,\"operation_locations.state\":1,\"operation_locations.city\":1}"


def _person(p) -> dict | None:
    if not isinstance(p, dict) or not p.get("_id"):
        return None
    return {"user_id": str(p["_id"]), "name": p.get("name") or "",
            "phone": (p.get("phone") or {}).get("number") or "", "username": p.get("username") or ""}


def _company_row(c: dict) -> dict:
    places, workers, head_city, owner = [], [], None, None
    for loc in c.get("operation_locations") or []:
        city, state = loc.get("city") or {}, loc.get("state") or {}
        if city.get("name"):
            places.append(city["name"])                 # RR web's "Operation Locations": city, then state, of every place
        if state.get("name"):
            places.append(state["name"])
        if loc.get("location_purpose") == "Head Office" and city.get("_id") and not head_city:
            head_city = {"city_id": str(city["_id"]), "name": city.get("name") or ""}
        for w in loc.get("workers") or []:
            person = _person(w.get("worker"))
            if person:
                workers.append({**person, "position": w.get("position") or "", "is_primary": bool(w.get("is_primary"))})
                if w.get("is_primary") and not owner:
                    owner = person
    return {
        "company_id": str(c.get("_id") or ""), "etag": c.get("_etag") or "", "name": c.get("name") or "",
        "business_type": c.get("business_type") or "", "source": c.get("source") or "", "created": c.get("_created"),
        "places": places, "workers": workers, "created_by": _person(c.get("created_by")), "csr": _person(c.get("csr")),
        "owner": owner or _person(c.get("created_by")), "head_office_city": head_city,
    }


@router.get("/records/companies", summary="RR web's Companies list (newest first, 10 a page, search like RR web's)")
async def list_rr_companies(
    q: str = Query("", description="Start of the name / business type / company function, or part of the owner's phone"),
    page: int = Query(1, ge=1, le=1000),
    per_page: int = Query(10, ge=5, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_rr_session_role(current_user, db)
    q = (q or "").strip()[:60]
    token = await _resolve_org_rr_token("", db, current_user)
    params = {"page": page, "max_results": per_page, "sort": '[("_created",-1)]', "embedded": _COMPANY_EMBED, "match": "{}"}
    if q:
        # RR web puts the typed text into the pattern as it is; escaped here so "(" or "+" cannot break RR's query
        text = _REGEX_SPECIAL.sub(lambda m: "\\" + m.group(1), q)   # only regex specials escaped; spaces stay as typed
        cond = [{f: {"$regex": f"^{text}", "$options": "-i"}} for f in _COMPANY_SEARCH_FIELDS]
        params["where"] = params["match"] = json.dumps({"$or": cond})
    body = await _rr_get("get_all_companies", token, params)
    items = [_company_row(c) for c in body.get("_items") or []]
    total = (body.get("_meta") or {}).get("total")
    has_more = (page * per_page < total) if isinstance(total, int) else len(items) == per_page
    return {"items": items, "page": page, "per_page": per_page, "total": total, "has_more": has_more}


@router.delete("/records/companies/{company_id}", summary="Delete a company - RR web's Delete (soft delete in RR web)")
async def delete_rr_company(
    company_id: str,
    etag: str = Query(..., min_length=1, description="The company's _etag from the list (RR web sends the row's)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """RR web's Companies Delete: "Are you sure?" (in the app) -> DELETE companies/{id} with If-Match = the row's _etag.
    RR allows it for a CSR or the company's primary owner and soft-deletes: companies._deleted = true + a companies_versions
    record; the company's places and workers stay as they are (checked on RR web test 2026-12-10)."""
    _require_rr_session_role(current_user, db)
    _object_id(company_id, "company_id")
    token = await _resolve_org_rr_token("", db, current_user)
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            resp = await client.delete(f"{settings.RR_API_BASE}/companies/{company_id}",
                                       headers={"Authorization": f"Bearer {token}", "If-Match": etag})
    except Exception as exc:
        logger.error(f"RR company delete error: {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR web - nothing was deleted, try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code in (200, 204):
        return {"company_id": company_id, "deleted": True}
    if resp.status_code == 412:
        raise HTTPException(status_code=422, detail="This company was changed in RR web a moment ago - reload the list and try again")
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="This company is not in RR web (already deleted?)")
    try:
        body = resp.json()
    except ValueError:
        body = {}
    err = body.get("_error")
    msg = (err.get("message") if isinstance(err, dict) else err) or body.get("message") or body.get("statusText") or (resp.text or "")[:200]
    raise HTTPException(status_code=422, detail=f"RR refused the delete: {msg}")


# ── Company Edit (RR web's view-company page, md/RR_WEB_SCREENS_ALL_OPTIONS.md 2.4, user 2026-12-10) ─────────────────────────
def _place(loc: dict) -> dict:
    def ref(x):
        return {"id": str(x.get("_id")), "name": x.get("name") or ""} if isinstance(x, dict) and x.get("_id") else None
    return {
        "location_id": str(loc.get("_id") or ""), "etag": loc.get("_etag") or "",
        "location_purpose": loc.get("location_purpose") or "", "location_type": loc.get("location_type") or "",
        "city": ref(loc.get("city")), "state": ref(loc.get("state")), "country": ref(loc.get("country")),
        "address_line_1": loc.get("address_line_1") or "", "pin": loc.get("pin") or "",
        "roles": loc.get("operation_location_roles") or [],
        "workers": [{"worker_record_id": str(w.get("_id") or ""), "etag": w.get("_etag") or "", "position": w.get("position") or "",
                     "is_primary": bool(w.get("is_primary")), "person": _person(w.get("worker"))}
                    for w in loc.get("workers") or []],
    }


def _company_details(c: dict) -> dict:
    counter = c.get("book_counter") or {}
    return {
        "company_id": str(c.get("_id") or ""), "etag": c.get("_etag") or "", "name": c.get("name") or "",
        "email": c.get("email") or "", "website_address": c.get("website_address") or "",
        "business_type": c.get("business_type") or "", "company_functions": c.get("company_functions") or "",
        "source": c.get("source") or "", "created": c.get("_created"), "logo_id": _file_id(c.get("logo")) or None,
        "public_profile_url": c.get("public_profile_url") or "",
        "identities": c.get("identities") or [],
        "places": [_place(loc) for loc in c.get("operation_locations") or []],
        "phone_numbers": c.get("phone_numbers") or [],
        "book_counter": {k: counter.get(k) for k in ("bilty", "challan", "invoice")},
        "surge_charge_rate": c.get("surge_charge_rate"),
        "created_by": _person(c.get("created_by")), "csr": _person(c.get("csr")),
        "company_roles": c.get("company_roles") or [],          # RR: CSR / CSR Supervisor (caller's roles) + "PrimaryOwner"
    }


async def _company_record(company_id: str, token: str) -> dict:
    """RR web's Edit page load: GET get_company_record?company_id= (RR also writes a user_interactions "Visited", as for
    RR web). RR answers 200 with {"_status": "ERR"} when there is no such company."""
    body = await _rr_get("get_company_record", token, {"company_id": company_id})
    if not body or body.get("_status") == "ERR" or not body.get("_id"):
        raise HTTPException(status_code=404, detail="This company is not in RR web (deleted?)")
    return body


@router.get("/records/companies/{company_id}", summary="One RR web company: every card RR web's Edit company page shows")
async def get_rr_company(company_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_rr_session_role(current_user, db)
    _object_id(company_id, "company_id")
    token = await _resolve_org_rr_token("", db, current_user)
    return _company_details(await _company_record(company_id, token))


# --- saves (calls as RR web sends them; md + rrbc-web view-company / company-identities / operation-location / worker) ---
from app.api.v1.rr_sync import _COMPANY_NAME_TAKEN, _rr_company_with_name  # noqa: E402

_LOGO_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp"}
_COMPANY_ID_TYPES = ("GST", "PAN", "FSSAI", "Tax Declaration Slip")
_BUSINESS_TYPES = Literal["Parcel Sender - Consignor", "Parcel Sender Agent - Consignor Commission Agent",
                          "Parcel Receiver - Consignee", "Parcel Receiver Agent - Consignee Commission Agent",
                          "Vehicle Owner", "Vehicle Agent", "Transporter", "Commission Agent", "Driver", "Other"]
_SURGE_TYPES = {"Parcel Sender - Consignor", "Parcel Sender Agent - Consignor Commission Agent"}
_EMAIL = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")         # RR's own (rrbc-api settings.py:8)


async def _rr_write(method: str, path: str, token: str, etag: str | None, body: dict | None, action: str, what: str) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"}
    if etag is not None:
        headers["If-Match"] = etag
    try:
        async with httpx.AsyncClient(verify=settings.RR_SSL_VERIFY, timeout=30) as client:
            resp = await client.request(method, f"{settings.RR_API_BASE}/{path}", json=body, headers=headers)
    except Exception as exc:
        logger.error(f"RR company edit error ({action}): {exc}")
        raise HTTPException(status_code=502, detail="Could not reach RR web - nothing was saved, try again")
    if resp.status_code == 401:
        raise HTTPException(status_code=409, detail="RR login required — ask LP or RR Ops to sign in to RR")
    if resp.status_code == 412:
        raise HTTPException(status_code=422, detail=f"This {what} was changed in RR web a moment ago - open the company again and repeat the change")
    if resp.status_code not in (200, 201, 204):
        raise _rr_refusal(resp, action)
    return resp


async def _company_ctx(company_id: str, current_user: User, db: Session) -> str:
    _require_rr_session_role(current_user, db)
    _object_id(company_id, "company_id")
    return await _resolve_org_rr_token("", db, current_user)


async def _patch_company(company_id: str, token: str, etag: str, section: dict, action: str) -> dict:
    """RR web's updateOneRecord: PATCH companies/{id}, body = the section + _id, If-Match = the company's loaded _etag.
    Then the page reloads get_company_record (so do we)."""
    await _rr_write("PATCH", f"companies/{company_id}", token, etag, {**section, "_id": company_id}, action, "company")
    return _company_details(await _company_record(company_id, token))


class CompanyDetailsEdit(BaseModel):
    etag: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=100)
    website_address: str = Field("", max_length=200)
    email: str = Field("", max_length=200)
    business_type: _BUSINESS_TYPES | None = None
    company_functions: Literal["Insurance Provider", "Engine Maker", "User Company"] | None = None   # one value in RR


@router.patch("/records/companies/{company_id}/details", summary="Edit company: Profile details (name, website, email, type, functions)")
async def edit_company_details(company_id: str, body: CompanyDetailsEdit, current_user: User = Depends(get_current_user),
                               db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    name = " ".join(body.name.split())
    email = body.email.replace(" ", "")
    if email and not _EMAIL.match(email):
        raise HTTPException(status_code=422, detail="Invalid email")
    found = await _rr_company_with_name(name, token)                 # RR web's name check (any case), not the company itself
    if found and str(found.get("_id")) != company_id:
        raise HTTPException(status_code=422, detail=_COMPANY_NAME_TAKEN)
    section = {"name": name, "website_address": body.website_address.replace(" ", ""), "email": email or None,
               "business_type": body.business_type or None}
    if body.company_functions is not None:                           # RR web always sends the current value
        section["company_functions"] = body.company_functions
    return await _patch_company(company_id, token, body.etag, section, "saving the company details")


@router.post("/records/companies/{company_id}/logo", summary="Edit company: logo (POST files, then PATCH companies {logo})")
async def edit_company_logo(company_id: str, etag: str = Form(..., min_length=1), file: UploadFile = File(...),
                            current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    file_id = await _upload(token, file, _LOGO_TYPES)
    return await _patch_company(company_id, token, etag, {"logo": file_id}, "saving the logo")


async def _company_identities(company_id: str, token: str) -> list[dict]:
    """RR web's paper dialog reads the papers unembedded (photos as plain ids) and sends the whole list back."""
    body = await _rr_get("companies", token, {"where": json.dumps({"_id": company_id}), "projection": json.dumps({"identities": 1})})
    items = body.get("_items") or []
    return list((items[0] if items else {}).get("identities") or [])


@router.post("/records/companies/{company_id}/papers", summary="Edit company: add or edit one paper (GST / PAN / FSSAI / Tax Declaration Slip)")
async def edit_company_paper(
    company_id: str,
    etag: str = Form(..., min_length=1),
    id_name: Literal["GST", "PAN", "FSSAI", "Tax Declaration Slip"] = Form(...),
    number: str = Form(..., min_length=1, max_length=20),
    id_holder_name: str = Form("", max_length=200),
    remove_back: bool = Form(False),
    front: UploadFile | None = File(None),
    back: UploadFile | None = File(None),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """RR web's identities dialog: the number upper-cased; each type once (the dialog hides used types); front photo needed
    for a new paper; files first to /files; PATCH companies {identities: whole list}. RR's own number rules are checked
    here first so no file is uploaded for a paper RR would refuse."""
    token = await _company_ctx(company_id, current_user, db)
    number = number.strip().upper()
    rules = {"PAN": (re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", number), "Invalid PAN number (5 letters, 4 digits, 1 letter)"),
             "GST": (len(number) == 15, "GST number length must be 15"),
             "FSSAI": (re.fullmatch(r"\d{14}", number), "FSSAI number must be 14 digits"),
             "Tax Declaration Slip": (len(number) <= 10, "Tax Declaration Slip number can be at most 10 characters")}
    ok, why = rules[id_name]
    if not ok:
        raise HTTPException(status_code=422, detail=why)
    papers = await _company_identities(company_id, token)
    mine = next((p for p in papers if p.get("id_name") == id_name), None)
    if mine is None and front is None:
        raise HTTPException(status_code=422, detail="Front side file is missing")
    photos = {ph.get("side"): ph.get("photo") for ph in (mine or {}).get("photos") or [] if isinstance(ph, dict)}
    if front is not None:
        photos["Front"] = await _upload(token, front, _PAPER_TYPES)
    if back is not None:
        photos["Back"] = await _upload(token, back, _PAPER_TYPES)
    elif remove_back and "Back" in photos:
        photos["Back"] = None                                        # RR web: a removed side becomes {"photo": null}
    item = {"id_name": id_name, "number": number, "id_holder_name": id_holder_name.strip(),
            "photos": [{"photo": photos[s], "side": s} for s in ("Front", "Back") if s in photos]}
    papers = [item if p.get("id_name") == id_name else p for p in papers] if mine else papers + [item]
    return await _patch_company(company_id, token, etag, {"identities": papers}, "saving the paper")


@router.delete("/records/companies/{company_id}/papers/{id_name}", summary="Edit company: delete one paper")
async def delete_company_paper(company_id: str, id_name: str, etag: str = Query(..., min_length=1),
                               current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    papers = await _company_identities(company_id, token)
    left = [p for p in papers if p.get("id_name") != id_name]
    if len(left) == len(papers):
        raise HTTPException(status_code=404, detail="This paper is not on the company")
    return await _patch_company(company_id, token, etag, {"identities": left}, "deleting the paper")


class PlaceEdit(BaseModel):
    location_purpose: Literal["Operational Location", "Head Office", "Branch", "Warehouse", "Other"] = "Operational Location"
    location_type: Literal["City", "State"]
    city_id: str | None = None
    state_id: str | None = None
    address_line_1: str = Field("", max_length=200)
    pin: str = Field("", max_length=7)
    etag: str | None = None                                          # the place's own _etag (edit only)


def _place_body(company_id: str, body: PlaceEdit) -> dict:
    if body.pin and not re.fullmatch(r"[1-9][0-9]{2}\s?[0-9]{3}", body.pin):
        raise HTTPException(status_code=422, detail="Pin code must be 6 digits")
    out = {"location_purpose": body.location_purpose, "location_type": body.location_type,
           "address_line_1": body.address_line_1.strip(), "pin": body.pin.strip(), "company": company_id}
    if body.location_type == "City":
        out.update(city=_object_id(body.city_id, "city_id") or _missing("city"), state=None)
    else:
        out.update(state=_object_id(body.state_id, "state_id") or _missing("state"), city=None)
    return out


def _missing(what: str):
    raise HTTPException(status_code=422, detail=f"Pick the {what} from the list")


@router.post("/records/companies/{company_id}/places", summary="Edit company: add a place (POST operation_locations)")
async def add_company_place(company_id: str, body: PlaceEdit, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    await _rr_write("POST", "operation_locations", token, None, _place_body(company_id, body), "adding the place", "place")
    return _company_details(await _company_record(company_id, token))


@router.patch("/records/companies/{company_id}/places/{location_id}", summary="Edit company: edit a place (PATCH operation_locations)")
async def edit_company_place(company_id: str, location_id: str, body: PlaceEdit, current_user: User = Depends(get_current_user),
                             db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    _object_id(location_id, "location_id")
    if not body.etag:
        raise HTTPException(status_code=422, detail="etag is required")
    await _rr_write("PATCH", f"operation_locations/{location_id}", token, body.etag,
                    {**_place_body(company_id, body), "_id": location_id}, "saving the place", "place")
    return _company_details(await _company_record(company_id, token))


@router.delete("/records/companies/{company_id}/places/{location_id}", summary="Edit company: delete a place (RR: only without workers)")
async def delete_company_place(company_id: str, location_id: str, etag: str = Query(..., min_length=1),
                               current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    _object_id(location_id, "location_id")
    await _rr_write("DELETE", f"operation_locations/{location_id}", token, etag, None, "deleting the place", "place")
    return _company_details(await _company_record(company_id, token))


_POSITIONS = Literal["Owner", "Manager", "Employee", "Driver", "Helper"]


class WorkerAdd(BaseModel):
    phone_or_username: str = Field(min_length=1, max_length=10)      # RR web's box takes at most 10 characters
    position: _POSITIONS = "Employee"


class WorkerEdit(BaseModel):
    etag: str = Field(min_length=1)                                  # the worker record's own _etag
    worker_user_id: str
    position: _POSITIONS


@router.get("/records/people/lookup", summary="RR web's worker person lookup: exact phone, else exact username (any case)")
async def lookup_rr_person(q: str = Query(..., min_length=1, max_length=10), current_user: User = Depends(get_current_user),
                           db: Session = Depends(get_db)):
    _require_rr_session_role(current_user, db)
    token = await _resolve_org_rr_token("", db, current_user)
    body = await _rr_get("users/get_user_by_phone", token, {"phone_number": q.strip(), "username": q.strip()})
    return {"items": [p for p in (_person(u) for u in body.get("_items") or []) if p]}


@router.post("/records/companies/{company_id}/places/{location_id}/workers", summary="Edit company: add a worker (POST workers)")
async def add_company_worker(company_id: str, location_id: str, body: WorkerAdd, current_user: User = Depends(get_current_user),
                             db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    _object_id(location_id, "location_id")
    found = (await _rr_get("users/get_user_by_phone", token, {"phone_number": body.phone_or_username.strip(),
                                                                "username": body.phone_or_username.strip()})).get("_items") or []
    if not found:
        raise HTTPException(status_code=422, detail="No users found.")
    await _rr_write("POST", "workers", token, None, {"worker": str(found[0]["_id"]), "position": body.position,
                                                     "operation_location": location_id}, "adding the worker", "worker")
    return _company_details(await _company_record(company_id, token))


@router.patch("/records/companies/{company_id}/workers/{worker_record_id}", summary="Edit company: change a worker's position")
async def edit_company_worker(company_id: str, worker_record_id: str, body: WorkerEdit, current_user: User = Depends(get_current_user),
                              db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    _object_id(worker_record_id, "worker_record_id")
    await _rr_write("PATCH", f"workers/{worker_record_id}", token, body.etag,
                    {"worker": _object_id(body.worker_user_id, "worker_user_id"), "position": body.position, "_id": worker_record_id},
                    "saving the worker", "worker")
    return _company_details(await _company_record(company_id, token))


@router.delete("/records/companies/{company_id}/workers/{worker_record_id}", summary="Edit company: remove a worker (RR sets date_of_leaving)")
async def delete_company_worker(company_id: str, worker_record_id: str, etag: str = Query(..., min_length=1),
                                current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    _object_id(worker_record_id, "worker_record_id")
    await _rr_write("DELETE", f"workers/{worker_record_id}", token, etag, None, "removing the worker", "worker")
    return _company_details(await _company_record(company_id, token))


class PhoneRow(BaseModel):
    number: str = Field(pattern=r"^\d{10}$")
    for_: Literal["Business Contact", "Company Owner", "Alternative"] = Field(alias="for")


class PhonesEdit(BaseModel):
    etag: str = Field(min_length=1)
    rows: list[PhoneRow] = Field(max_length=20)


@router.put("/records/companies/{company_id}/phone-numbers", summary="Edit company: phone numbers (whole list, +91)")
async def edit_company_phones(company_id: str, body: PhonesEdit, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    rows = [{"country_phone_code": 91, "number": int(r.number), "for": r.for_} for r in body.rows]   # RR's schema: integers
    return await _patch_company(company_id, token, body.etag, {"phone_numbers": rows}, "saving the phone numbers")


class BookCounterEdit(BaseModel):
    etag: str = Field(min_length=1)
    bilty: str | None = Field(None, max_length=10)          # None / left out = was empty already; "" = cleared
    challan: str | None = Field(None, max_length=10)
    invoice: str | None = Field(None, max_length=30)


@router.patch("/records/companies/{company_id}/book-counter", summary="Edit company: book counter (bilty / challan / invoice)")
async def edit_company_book_counter(company_id: str, body: BookCounterEdit, current_user: User = Depends(get_current_user),
                                    db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    # RR web's exact keys ("book_counter.bilty" ...); RR accepts them and keeps book_counter.trip (checked on the local copy)
    # All three are always sent, as RR web does: a cleared box "", one that was empty already null. A counter left out of
    # the save gets RR's schema default ("CHALLAN10000" ...) - seen on RR test 2026-12-12.
    section = {f"book_counter.{k}": v.strip() if (v := getattr(body, k)) is not None else None for k in ("bilty", "challan", "invoice")}
    return await _patch_company(company_id, token, body.etag, section, "saving the book counter")


class SurgeEdit(BaseModel):
    etag: str = Field(min_length=1)
    surge_charge_rate: float | None = Field(None, ge=0)


@router.patch("/records/companies/{company_id}/surge-charge", summary="Edit company: surge charge rate (consignor types only)")
async def edit_company_surge(company_id: str, body: SurgeEdit, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = await _company_ctx(company_id, current_user, db)
    now = await _rr_get(f"companies/{company_id}", token, {"projection": json.dumps({"business_type": 1})})   # plain read, writes nothing
    if now.get("business_type") not in _SURGE_TYPES:
        raise HTTPException(status_code=422, detail="Surge charge is only for consignor companies")
    return await _patch_company(company_id, token, body.etag, {"surge_charge_rate": body.surge_charge_rate}, "saving the surge charge")
