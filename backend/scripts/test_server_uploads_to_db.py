"""Test server (fc11) only: put fc11's uploaded files from its disk into the right places of fc11's RR4 test database.

Runs ONLY inside the fc11 backend container (database host 'postgres' = our RR4 test database, and the backend's
RR_API_BASE = RR web TEST, used only as a "this is the test server" fingerprint - RR web is never called and RR web
test's database (Mongo) is never touched; this script only speaks to Postgres). Anywhere else it refuses.

Two steps, each with a dry run first (nothing is written without --apply):
  1  copy    - every upload file on the disk -> trip_documents, under its own trip. --verify checks the database against
               the disk. (fc11's files were moved on 2026-11-18, stored once per driver / truck / owner; only step 2 is
               left to do there.)
  2  arrange - every trip gets its own Stage 1 papers with their numbers and dates (scripts/arrange_trip_papers.py). An
               undo file is saved to --backup-dir BEFORE the links change (required); --undo FILE puts them back.
Files on disk and stored files are never deleted.

  docker exec -it fleet_backend python -m scripts.test_server_uploads_to_db arrange          # dry run
  docker exec -it fleet_backend python -m scripts.test_server_uploads_to_db arrange --apply --backup-dir /app/backups
  docker exec -it fleet_backend python -m scripts.test_server_uploads_to_db arrange --verify
"""
import argparse
import os
import sys
from urllib.parse import urlparse

import psycopg2

from scripts.arrange_trip_papers import run as arrange
from scripts.copy_uploads_to_db import apply_others, apply_plan, summarize, verify
from scripts.uploads_dry_run import DEFAULT_UPLOADS_DIR
from scripts.uploads_plan import build_plan, load_sources

TEST_SERVER_RR_API = "https://35.244.19.78:8042"      # fc11's backend talks to RR web TEST; prod talks to rollingradius.com


def is_test_server(url: str) -> bool:
    """True only inside the fc11 backend container: RR4's Postgres on host 'postgres' and RR web TEST configured."""
    rr = os.environ.get("RR_API_BASE", "").rstrip("/")
    return ((urlparse(url).hostname or "").lower() == "postgres"
            and rr == TEST_SERVER_RR_API
            and "rollingradius.com" not in rr)


def copy_step(url: str, uploads_dir: str, apply: bool, check: bool) -> int:
    trips, users, others = load_sources(url)
    plan = build_plan(trips)
    summarize(plan)
    if not (apply or check):
        print("\nNothing written (add --apply to copy, --verify to check).")
        return 0
    conn = psycopg2.connect(url)
    try:
        if apply:
            print("\nCopying...")
            stats = apply_plan(conn, plan, uploads_dir, users)
            stats.update(apply_others(conn, others, uploads_dir))
            for key in sorted(stats):
                print(f"  {key}: {stats[key]}")
            print("Run 'copy --verify' to check the result.")
            return 0
        print("\nVerifying...")
        problems = verify(conn, plan, others, uploads_dir)
        print("\nOK: the database matches the disk and the plan." if not problems else "\nPROBLEMS:")
        for problem in problems:
            print(f"  {problem}")
        return 1 if problems else 0
    finally:
        conn.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["copy", "arrange"])
    parser.add_argument("--url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--uploads-dir", default=str(DEFAULT_UPLOADS_DIR))
    parser.add_argument("--backup-dir")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--undo", metavar="FILE", help="arrange only: put the trip links back from an undo file")
    args = parser.parse_args(argv)

    if not is_test_server(args.url):
        print(f"REFUSED: this script runs only on the test server - inside the fc11 backend container "
              f"(database host 'postgres', RR_API_BASE {TEST_SERVER_RR_API}).", file=sys.stderr)
        return 2
    print("TEST SERVER (fc11): our RR4 test database (Postgres). RR web test is not touched.")
    if args.step == "copy":
        if args.undo:
            print("REFUSED: --undo is for the arrange step.", file=sys.stderr)
            return 2
        return copy_step(args.url, args.uploads_dir, args.apply, args.verify)
    if args.apply and not args.backup_dir:
        print("REFUSED: --backup-dir is required for 'arrange --apply' (the undo file is saved there first).", file=sys.stderr)
        return 2
    return arrange(args.url, apply=args.apply, verify=args.verify, undo_dir=args.backup_dir or ".", undo_file=args.undo)


if __name__ == "__main__":
    sys.exit(main())
