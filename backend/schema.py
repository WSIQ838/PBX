"""Transactional core SQLite schema identity and forward-version guard.

Version 0 represents prior unversioned PBX installations. Version 1
records the existing core shape and upgrades legacy audit columns. Other
feature tables retain their own idempotent feature-specific migrations.
This is not a PostgreSQL adapter or cross-engine replication layer.
"""
from __future__ import annotations

import secrets

# ASCII "PBX1", safely within SQLite's signed 32-bit PRAGMA range.
APPLICATION_ID = 0x50425831
CORE_SCHEMA_VERSION = 1
CORE_COLUMNS = {
    "settings": {"id","revision","data"},
    "previous_settings": {"id","revision","data"},
    "audit": {"id","at","action","revision","actor","subject"},
    "prompts": {"id","label","seconds"},
    "calendar_identity": {"id","namespace"},
}


def identity(conn):
    app=conn.execute("PRAGMA application_id").fetchone()[0]
    version=conn.execute("PRAGMA user_version").fetchone()[0]
    if app not in (0,APPLICATION_ID):
        raise ValueError("State database belongs to another application")
    if not 0<=version<=CORE_SCHEMA_VERSION or (version>0 and app!=APPLICATION_ID):
        raise ValueError("State database has an unsupported core schema version")
    return version


def columns(conn,table):
    # Only literal internal schema table names are permitted.
    if table not in CORE_COLUMNS:raise ValueError("Unexpected schema table")
    return {row[1] for row in conn.execute("PRAGMA table_info("+table+")")}


def integrity(conn):
    for table,fields in CORE_COLUMNS.items():
        if not fields<=columns(conn,table):
            raise ValueError("Core state schema is incomplete")
    settings=conn.execute("SELECT id,revision,data FROM settings").fetchall()
    if (len(settings)!=1 or settings[0][0]!=1 or type(settings[0][1]) is not int
            or settings[0][1]<0 or type(settings[0][2]) is not str):
        raise ValueError("Missing or invalid singleton PBX state")
    cal=conn.execute("SELECT id,namespace FROM calendar_identity").fetchall()
    if len(cal)!=1 or cal[0][0]!=1 or not isinstance(cal[0][1],str) or len(cal[0][1])!=32:
        raise ValueError("Missing or invalid calendar installation identity")


def migrate_core(conn,initial_config):
    """Caller manages the transaction; never advance the version on failure."""
    conn.execute("BEGIN IMMEDIATE")
    version=identity(conn)
    if version==0:
        names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if names and "settings" not in names:
            raise ValueError("Nonempty database is not recognized as legacy PBX state")
        if "settings" in names:
            if not CORE_COLUMNS["settings"]<=columns(conn,"settings"):
                raise ValueError("Unrecognized legacy settings schema")
            # An existing database must not silently recreate lost state.
            if conn.execute("SELECT COUNT(*) FROM settings WHERE id=1").fetchone()!=(1,):
                raise ValueError("Legacy PBX state row missing")
        conn.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data TEXT NOT NULL)")
        if not names:conn.execute("INSERT INTO settings VALUES (1,0,?)",(initial_config,))
        conn.execute("CREATE TABLE IF NOT EXISTS previous_settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, revision INTEGER NOT NULL)")
        existing=columns(conn,"audit")
        for field in ("actor","subject"):
            if field not in existing:conn.execute("ALTER TABLE audit ADD COLUMN "+field+" TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE TABLE IF NOT EXISTS prompts (id TEXT PRIMARY KEY, label TEXT NOT NULL, seconds REAL NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS calendar_identity (id INTEGER PRIMARY KEY CHECK(id=1), namespace TEXT NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO calendar_identity VALUES (1,?)",(secrets.token_hex(16),))
        integrity(conn)
        conn.execute("PRAGMA application_id="+str(APPLICATION_ID))
        conn.execute("PRAGMA user_version="+str(CORE_SCHEMA_VERSION))
    else:
        integrity(conn)
