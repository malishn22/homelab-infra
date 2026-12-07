#!/usr/bin/env python3
"""Write a consistent copy of a live SQLite database to stdout.

    sqlite-backup.py <database>  >  copy.db

Copying a live SQLite file with cp can catch it mid-write, and in WAL mode the newest
transactions live in the -wal file, not the main one. SQLite's online backup API reads a
consistent snapshot through SQLite's own locking while the app keeps running. The copy is
built in memory, checked with PRAGMA integrity_check, and only then written out, so a
corrupt copy fails the backup instead of being saved.

k8s-backup.sh runs this as the database file's owner (setpriv), so an -shm file SQLite
touches keeps the app's uid. Output goes to stdout so root can write it wherever it wants.
"""
import sqlite3
import sys

src = sqlite3.connect(sys.argv[1], timeout=60)
dst = sqlite3.connect(":memory:")
src.backup(dst)
src.close()

result = dst.execute("PRAGMA integrity_check").fetchone()[0]
if result != "ok":
    sys.exit(f"integrity_check failed for {sys.argv[1]}: {result}")

sys.stdout.buffer.write(dst.serialize())
