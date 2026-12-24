"""Import a backed-up, current-schema SQLite database into an empty PostgreSQL database."""
import argparse
from getpass import getpass
import os
from pathlib import Path
import sqlite3
from database import DatabaseConfig, db


class MigrationValidationError(ValueError):
    """Safe, user-facing migration validation message."""


TABLES = {
    "users": ("uid","name","class","phone","email"),
    "attempts": ("token","uid","round","score","seconds","ids","completed_at"),
    "ledger": ("uid","event","points"),
    "gifts": ("token","uid","gift","cost","stamp"),
    "video_history": ("uid","video_id","stamp"),
}


def import_sqlite(source_path, target_config):
    """Read the old DB without modifying it; fail if destination contains user data."""
    # Read-only mode plus a single snapshot keeps a live source consistent.
    source = sqlite3.connect(Path(source_path).resolve().as_uri()+"?mode=ro",uri=True)
    try:
        source.execute("BEGIN")
        if source.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise MigrationValidationError("SQLite backup failed integrity check.")
        try:
            migrated = source.execute("SELECT 1 FROM migrations WHERE name='scoring_v2'").fetchone()
        except sqlite3.OperationalError:
            migrated = None
        if not migrated:
            raise MigrationValidationError("Old SQLite schema. Upgrade a backup copy with the current app before importing.")
        for table, columns in TABLES.items():
            existing={r[1] for r in source.execute(f"PRAGMA table_info({table})")}
            if not set(columns).issubset(existing):
                raise MigrationValidationError(f"Missing columns in {table}. Upgrade the backup copy first.")
        with db(target_config) as dest:
            if dest.postgres:
                dest.execute("LOCK TABLE users, attempts, ledger, gifts, video_history IN ACCESS EXCLUSIVE MODE")
            if any(dest.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES):
                raise MigrationValidationError("Destination already contains user data. Refusing to overwrite or merge.")
            counts={}
            for table, columns in TABLES.items():
                fields=",".join(columns)
                count=0
                for row in source.execute(f"SELECT {fields} FROM {table} ORDER BY rowid"):
                    dest.execute(f"INSERT INTO {table}({fields}) VALUES({','.join('?' for _ in columns)})",tuple(row))
                    count+=1
                counts[table]=count
            # Verify counts inside the same transaction; any error rolls back the import.
            for table,count in counts.items():
                if dest.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]!=count:
                    raise RuntimeError("Import verification failed.")
        return counts
    finally:
        source.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",help="Path to local SQLite backup (not in GitHub)")
    args=parser.parse_args()
    url=os.getenv("THEN_DATABASE_URL") or getpass("PostgreSQL connection URL (hidden): ")
    try:
        config=DatabaseConfig(url=url,require_postgres=True)
    except ValueError:
        print("Invalid PostgreSQL configuration. Use a valid TLS connection URL.")
        raise SystemExit(1)
    try:
        counts=import_sqlite(args.source,config)
    except MigrationValidationError as exc:
        print(f"Import stopped: {exc}")
        raise SystemExit(1)
    except Exception:
        print("Import failed; no user rows were committed. Check SQLite backup and PostgreSQL access.")
        raise SystemExit(1)
    for table,count in counts.items():
        print(f"{table}: {count}")
    print("Import completed. Keep the SQLite backup private.")


if __name__=="__main__":
    main()
