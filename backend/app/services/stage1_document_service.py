"""Stage 1 papers: each trip keeps its OWN photos (user, 2026-12-04/05; md/RR_PULL_AND_SAVE_RULES.md). Their numbers and
valid-till dates are in the trip's own `trips` columns.

They are stored in trip_documents (doc type "<paper>_<side>", slot 0) and linked from the trip's own columns. Saving on one
trip never changes another trip. A replaced photo is replaced IN PLACE - no older copies are kept, only a history entry
(who, when, the old file's fingerprint) in document_history (user, 2026-12-08: RR web is the source; a paper is changed here and
synced, or changed on RR web and pulled). A paper no longer on the trip (old driver after a reassign, old owner after a booking
cancel) is removed the same way (drop_unlinked).
A photo taken from RR web by the pull is stored the same way. The driver_ / vehicle_ / owner_documents tables are our own
data, not used here. The caller commits.
"""

import uuid
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.core.document_map import DRIVER, UPLOAD_COLUMNS
from app.models.document import DriverDocument, OwnerDocument, TripDocument, VehicleDocument
from app.models.trip import Trip
from app.services import rr_change_marks
from app.services.upload_storage import StoredUpload, fill_document_row, remove_disk_copy, replacement_entry

UPLOAD_BY_COLUMN = {c.column: c for c in UPLOAD_COLUMNS}
STAGE_1_COLUMNS = [c.column for c in UPLOAD_COLUMNS if c.stage == 1]
DRIVER_COLUMNS = [c for c in UPLOAD_COLUMNS if c.stage == 1 and c.table == DRIVER]
# The sync's "already sent" key and the trip's cached RR file id for each licence/Aadhaar trip column.
DRIVER_SYNC_MARKS = {
    "s1_driving_license_url": ("Driving Licence::front", "rr_dl_file_id"),
    "s1_driving_license_back_url": ("Driving Licence::back", "rr_dl_back_file_id"),
    "s1_aadhaar_url": ("Aadhaar Card::front", "rr_aadhaar_file_id"),
    "s1_aadhaar_back_url": ("Aadhaar Card::back", "rr_aadhaar_back_file_id"),
}
# trip column -> (this trip's "already sent" key, trip cache attribute of the RR file id or None)
OWNER_SYNC_MARKS = {
    "s1_pan": ("Owner PAN::front", "rr_pan_file_id"),
    "s1_tax_declaration": ("Owner Tax Declaration::front", "rr_tax_declaration_file_id"),
    "s1_cancelled_cheque": ("Owner Cheque::front", None),
}
# ── the trip's own papers ───────────────────────────────────────────────────────

def stored_row(db: Session, url: Optional[str]):
    """The stored document behind a link (any document table), or None."""
    if not url:
        return None
    for model in (TripDocument, DriverDocument, VehicleDocument, OwnerDocument):
        row = db.query(model).filter(model.url_path == url).first()
        if row is not None:
            return row
    return None


def _own_row(db: Session, trip: Trip, doc_type: str, side: str) -> Optional[TripDocument]:
    """The trip's row of one side of a paper (replaced in place when a new file comes)."""
    return db.query(TripDocument).filter(TripDocument.trip_id == trip.id, TripDocument.slot == 0,
                                         TripDocument.doc_type == f"{doc_type}_{side}").first()


STAGE_1_UPLOADS = [c for c in UPLOAD_COLUMNS if c.stage == 1]
STAGE_1_DOC_TYPES = {f"{c.doc_type}_{c.side}" for c in STAGE_1_UPLOADS}


def drop_unlinked(db: Session, trip: Trip, user=None, role_key: Optional[str] = None,
                  reason: str = "no longer on the trip") -> int:
    """Remove the trip's Stage 1 files the trip no longer links (the old driver's papers after a reassign, the old truck's /
    owner's after a booking cancel, older copies kept before 2026-12-08), each with a history entry. Returns how many."""
    db.flush()
    linked = {getattr(trip, c.column, None) for c in STAGE_1_UPLOADS} - {None}
    rows = db.query(TripDocument).filter(TripDocument.trip_id == trip.id, TripDocument.stage == 1,
                                         TripDocument.doc_type.in_(STAGE_1_DOC_TYPES),
                                         TripDocument.url_path.isnot(None)).all()
    dropped = 0
    for row in rows:
        if row.url_path in linked:
            continue
        db.add(replacement_entry(
            kind='trip', document_id=row.id, owner_ref=str(trip.id), doc_type=row.doc_type,
            old_sha256=row.sha256, old_size_bytes=row.size_bytes, old_uploaded_by=row.uploaded_by,
            old_uploader_username=row.uploader_username, old_uploaded_at=row.uploaded_at,
            replaced_by=getattr(user, "id", None), replaced_by_username=getattr(user, "username", None),
            replaced_by_role=role_key, reason=reason))
        db.delete(row)
        dropped += 1
    if dropped:
        db.flush()
    return dropped


def save_stage1_document(db: Session, *, trip: Trip, column: str, url_path: str, file_name: str,
                         upload: StoredUpload, user, role_key: str, org_id,
                         uploaded_via: str = 'app', rr_file_id=None) -> bool:
    """Store the file uploaded for one Stage 1 column of this trip, and link it. False when the trip already holds exactly
    this file (nothing changes, the trip keeps its link)."""
    col = UPLOAD_BY_COLUMN[column]
    db.flush()             # the app's sessions do not autoflush
    old = stored_row(db, getattr(trip, column))
    if old is not None and old.sha256 == upload.sha256:
        remove_disk_copy(Path(settings.UPLOAD_DIR) / "trips" / str(trip.id) / Path(url_path).name)
        return False
    row = _own_row(db, trip, col.doc_type, col.side)
    if row is not None and row.url_path:
        db.add(replacement_entry(
            kind='trip', document_id=row.id, owner_ref=str(trip.id), doc_type=row.doc_type,
            old_sha256=row.sha256, old_size_bytes=row.size_bytes, old_uploaded_by=row.uploaded_by,
            old_uploader_username=row.uploader_username, old_uploaded_at=row.uploaded_at,
            replaced_by=user.id, replaced_by_username=user.username, replaced_by_role=role_key))
    if row is None:
        row = TripDocument(id=uuid.uuid4(), trip_id=trip.id, doc_type=f"{col.doc_type}_{col.side}", slot=0, stage=1)
        db.add(row)
    fill_document_row(row, url_path=url_path, file_name=file_name, upload=upload, user=user, role_key=role_key,
                      org_id=org_id, uploaded_via=uploaded_via, rr_file_id=rr_file_id)
    setattr(trip, column, url_path)
    db.flush()
    return True


def clear_driver_documents(trip: Trip) -> None:
    """Reassign (user, 2026-11-17): the OLD driver's licence and Aadhaar (front and back) and their numbers are
    taken off the trip, so the trip never shows the wrong driver's documents (F3). Their stored files are removed at the next
    look at RR web (drop_unlinked, history kept). The new
    driver's details come from RR web through the Stage 1 pre-fill and are saved when Stage 1 is submitted. Their
    "already sent" marks go too (the caller clears the cached RR file ids). The caller commits."""
    synced = dict(trip.rr_synced_doc_urls or {})
    for col in DRIVER_COLUMNS:
        setattr(trip, col.column, None)
        synced.pop(DRIVER_SYNC_MARKS[col.column][0], None)
    for number_column in {c.number_column for c in DRIVER_COLUMNS}:
        setattr(trip, number_column, None)
    trip.rr_synced_doc_urls = synced
    # ...and the old driver's "changed" marks and "reached RR" record: they kept the NEW driver's papers from being
    # pulled (fc11, 2026-11-25).
    rr_change_marks.forget_s1_parts(trip, ["driver"])
