"""After the uploads are in the document tables: every trip holds its OWN Stage 1 photos in trip_documents (user,
2026-12-04/05; md/RR_PULL_AND_SAVE_RULES.md). Their numbers stay in the trip's own `trips` columns. Local dev databases only; the test
server runs it through scripts/test_server_uploads_to_db.py.

    python -m scripts.arrange_trip_papers                        show what would be done, write nothing
    python -m scripts.arrange_trip_papers --apply --undo-dir D   do it (an undo file is saved first)
    python -m scripts.arrange_trip_papers --verify               check every trip
    python -m scripts.arrange_trip_papers --undo FILE            put the links back

1. A trip that still links a file shared per driver / truck / owner (moved before this rule) gets its own copy of it: only its
   link changes (also where it stands in the "already sent" marks). Prod's trips have their own files: nothing to do there.
No number, date, sync status or updated_at of a trip changes, no stored file is deleted and nothing is sent to RR.
Safe to run again.
"""
import argparse
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
import app.models.organization_branding  # noqa: F401
from app.core.document_map import DRIVER, OWNER, UPLOAD_COLUMN_NAMES, UPLOAD_COLUMNS, VEHICLE, is_dev_database_url
from app.models.document import DriverDocument, OwnerDocument, TripDocument, VehicleDocument
from app.models.trip import Trip
from app.services import stage1_document_service as s1
from scripts.uploads_dry_run import DEFAULT_URL

LINK_COLUMNS = set(UPLOAD_COLUMN_NAMES) | {"rr_synced_doc_urls"}
SHARED = {DRIVER: DriverDocument, VEHICLE: VehicleDocument, OWNER: OwnerDocument}     # where the move of November put the files
PHOTO_COLUMNS = {c.column: c for c in UPLOAD_COLUMNS if c.stage == 1 and c.table in SHARED}


def trips_print(db, skip=()) -> str:
    """A checksum of the trips table without `skip`."""
    names = [c.name for c in Trip.__table__.columns if c.name not in skip]
    row = ", ".join(f"coalesce(t.{n}::text, '~')" for n in names)
    # concat_ws takes at most 100 arguments: the columns are put together as an array
    return db.execute(text(f"SELECT md5(coalesce(string_agg(md5(array_to_string(ARRAY[{row}], '|')), '' ORDER BY t.id), '')) "
                           f"FROM trips t")).scalar()


def links(db) -> dict:
    names = sorted(LINK_COLUMNS)
    return {str(r.id): {n: getattr(r, n) for n in names} for r in db.query(Trip.id, *(getattr(Trip, n) for n in names))}


def changed_links(before: dict, after: dict) -> dict:
    """{trip id: [old values, new values]} of the links that differ."""
    out = {}
    for trip_id, old in before.items():
        names = [n for n in old if old[n] != after[trip_id][n]]
        if names:
            out[trip_id] = [{n: old[n] for n in names}, {n: after[trip_id][n] for n in names}]
    return out


def undo(db, path) -> int:
    """Put the links back on the trips where they still are what this script made them."""
    now, done = links(db), 0
    for trip_id, (old, new) in json.loads(Path(path).read_text(encoding="utf-8")).items():
        if trip_id in now and all(now[trip_id][n] == v for n, v in new.items()):
            db.execute(Trip.__table__.update().where(Trip.id == trip_id).values(**old, updated_at=Trip.__table__.c.updated_at))
            done += 1
    db.commit()
    return done


def give_trips_their_own(db, column, row) -> int:
    """Trips saved before the rule still link a shared file: each of them gets its own copy of it; only their link changes, nothing is marked as changed. Returns how many."""
    if not row.url_path:
        return 0
    col, old_url = PHOTO_COLUMNS[column], row.url_path
    trips = db.query(Trip).filter(getattr(Trip, column) == old_url).all()
    for trip in trips:
        name = f"{col.doc_type}_{col.side}_{uuid.uuid4().hex}{Path(old_url).suffix}"
        url = f"/uploads/trips/{trip.id}/{name}"
        own = db.query(TripDocument).filter(TripDocument.trip_id == trip.id, TripDocument.slot == 0,
                                            TripDocument.doc_type == f"{col.doc_type}_{col.side}").first()
        # The trip's own row is replaced in place (no older copies, user 2026-12-08); its old file is still on the disk.
        if own is None:
            own = TripDocument(id=uuid.uuid4(), trip_id=trip.id, doc_type=f"{col.doc_type}_{col.side}", slot=0, stage=1)
            db.add(own)
        for f in ("content", "content_type", "size_bytes", "sha256", "file_name", "uploaded_by", "uploader_username", "uploader_role",
                  "uploader_ref", "uploader_org_id", "uploaded_via", "uploaded_at", "rr_file_id", "rr_synced_sha256"):
            setattr(own, f, getattr(row, f))
        own.url_path = url
        db.flush()
        values = {column: url, "updated_at": Trip.__table__.c.updated_at}
        if trip.rr_synced_doc_urls:
            values["rr_synced_doc_urls"] = {k: (url if v == old_url else v) for k, v in trip.rr_synced_doc_urls.items()}
        db.execute(Trip.__table__.update().where(Trip.id == trip.id).values(**values))
        db.refresh(trip, [column, "rr_synced_doc_urls"])
    return len(trips)


def arrange(db) -> dict:
    copies = 0
    for column, col in PHOTO_COLUMNS.items():
        for row in db.query(SHARED[col.table]).filter_by(doc_type=col.doc_type, side=col.side).all():
            copies += give_trips_their_own(db, column, row)

    def count(*conditions):
        return db.query(TripDocument).filter(TripDocument.stage == 1, TripDocument.slot == 0, *conditions).count()
    return {"own copies made of shared files": copies, "Stage 1 papers of trips": count(),
}


def problems(db) -> list:
    """Every Stage 1 link of every trip that its own stored papers do not hold."""
    own = {(r.trip_id, r.doc_type): r.url_path for r in db.query(TripDocument.trip_id, TripDocument.doc_type, TripDocument.url_path)
           .filter(TripDocument.stage == 1, TripDocument.slot == 0)}
    out = []
    for trip in db.query(Trip).order_by(Trip.created_at).all():
        for column, col in PHOTO_COLUMNS.items():
            link = getattr(trip, column)
            if link and own.get((trip.id, f"{col.doc_type}_{col.side}")) != link:
                out.append(f"{trip.trip_number} {column}: the file is not the trip's own")
    return out


def run(url: str, *, apply: bool, verify: bool, undo_dir: str = ".", undo_file: str | None = None) -> int:
    engine = create_engine(url)
    db = sessionmaker(bind=engine, autoflush=False)()
    try:
        if undo_file:
            print(f"Links put back on {undo(db, undo_file)} trips.")
            return 0
        if not verify:
            before, links_before = trips_print(db, LINK_COLUMNS), links(db)
            for label, n in arrange(db).items():
                print(f"  {label:38} {n:6}")
            if trips_print(db, LINK_COLUMNS) != before:
                db.rollback()
                print("STOPPED: more than the file links of a trip would change. Nothing written.", file=sys.stderr)
                return 1
            changed = changed_links(links_before, links(db))
            print(f"  {'trips whose links change':38} {len(changed):6}")
            if not apply:
                db.rollback()
                print("Nothing written (add --apply to write it, --verify to check).")
                return 0
            path = Path(undo_dir) / f"trip_papers_undo_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(changed, indent=1), encoding="utf-8")
            db.commit()
            print(f"Written. Undo file: {path}")
        left = problems(db)
        print(f"Papers not held by the trip itself: {len(left)}")
        for line in left[:20]:
            print(f"  {line}")
        return 1 if left else 0
    finally:
        db.close()
        engine.dispose()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("DATABASE_URL", DEFAULT_URL))
    parser.add_argument("--undo-dir", default=".")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--undo", metavar="FILE")
    args = parser.parse_args(argv)
    if not is_dev_database_url(args.url):
        print("REFUSED: this script only works on the local dev databases "
              "(localhost:5434, fleet_db_dev or fleet_db_prodcopy).", file=sys.stderr)
        return 2
    return run(args.url, apply=args.apply, verify=args.verify, undo_dir=args.undo_dir, undo_file=args.undo)


if __name__ == "__main__":
    sys.exit(main())
