"""Minute aggregates are independent of the retention of request details."""

EXTRA = ("browser", "os_family", "device", "referrer", "region", "visitor")
SCHEMA = """
CREATE TABLE IF NOT EXISTS minutes(
 source_id INTEGER NOT NULL REFERENCES sources(id), minute INTEGER NOT NULL,
 requests INTEGER NOT NULL, client_errors INTEGER NOT NULL, server_errors INTEGER NOT NULL,
 timed INTEGER NOT NULL, elapsed REAL NOT NULL,
 PRIMARY KEY(source_id,minute)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS minute_time ON minutes(minute);
CREATE TABLE IF NOT EXISTS formats(
 id INTEGER PRIMARY KEY, dataset TEXT NOT NULL, name TEXT NOT NULL, pattern TEXT NOT NULL,
 UNIQUE(dataset,name));
CREATE TABLE IF NOT EXISTS watched(
 dataset TEXT NOT NULL, key TEXT NOT NULL, name TEXT, file TEXT, fmt TEXT,
 paused INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(dataset,key));
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value BLOB NOT NULL);
INSERT OR IGNORE INTO metadata VALUES('visitor_key',randomblob(32));
CREATE TRIGGER IF NOT EXISTS minute_insert AFTER INSERT ON logs BEGIN
 INSERT INTO minutes VALUES(NEW.source_id,NEW.timestamp/60000,1,
   NEW.status_code BETWEEN 400 AND 499,NEW.status_code>=500,
   NEW.response_time_ms IS NOT NULL,coalesce(NEW.response_time_ms,0))
 ON CONFLICT(source_id,minute) DO UPDATE SET
   requests=requests+1,client_errors=client_errors+excluded.client_errors,
   server_errors=server_errors+excluded.server_errors,timed=timed+excluded.timed,
   elapsed=elapsed+excluded.elapsed;
END;
"""
BACKFILL = """
INSERT OR REPLACE INTO minutes
 SELECT source_id,timestamp/60000,count(*),sum(status_code BETWEEN 400 AND 499),
 sum(status_code>=500),count(response_time_ms),coalesce(sum(response_time_ms),0)
 FROM logs GROUP BY source_id,timestamp/60000;
"""


def migrate(c, base):
    version = c.execute("pragma user_version").fetchone()[0]
    if version > 3:
        raise RuntimeError("数据库版本过高")
    existing = {r[1] for r in c.execute("pragma table_info(logs)")}
    add = "".join(
        f"ALTER TABLE logs ADD COLUMN {k} TEXT;" for k in EXTRA if k not in existing
    )
    if "is_page" not in existing:
        add += "ALTER TABLE logs ADD COLUMN is_page INTEGER;"
    c.executescript(
        base
        + add
        + SCHEMA
        + (BACKFILL if version < 3 else "")
        + "PRAGMA user_version=3; COMMIT;"
    )


def scope(c, db, source_id):
    args = [db.dataset]
    sql = "source_id in (select id from sources where dataset_id=?"
    if source_id is not None:
        match = c.execute(
            "select source_key from sources where dataset_id=? and id=?",
            (db.dataset, source_id),
        ).fetchone()
        if not match:
            raise ValueError("来源不存在")
        sql += " and source_key=?"
        args.append(match[0])
    return sql + ")", args
