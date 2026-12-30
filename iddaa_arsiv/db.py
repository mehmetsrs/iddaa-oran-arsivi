"""SQLite katmanı (sqlite3, standart kütüphane).

SQL bilinçli olarak sade/ANSI tutuldu: PostgreSQL'e taşırken yalnızca
`INTEGER PRIMARY KEY AUTOINCREMENT` -> `BIGSERIAL` ve `?` -> `%s` değişir.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

_ODDS_COLS = """
    ms_1 REAL, ms_x REAL, ms_2 REAL,
    ou_line REAL, ou_under REAL, ou_over REAL,
    ht_1 REAL, ht_x REAL, ht_2 REAL,
    ht_ou_line REAL, ht_under REAL, ht_over REAL
"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS matches (
    match_id      TEXT PRIMARY KEY,
    match_key     TEXT NOT NULL,
    source        TEXT NOT NULL,
    sport         TEXT NOT NULL CHECK (sport IN ('football','basketball')),
    league        TEXT,
    kickoff_utc   TEXT NOT NULL,
    home          TEXT NOT NULL,
    away          TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'SCHEDULED' CHECK (status IN ('SCHEDULED','HT','FINISHED')),
    locked        INTEGER NOT NULL DEFAULT 0,
    -- Kapanış (maç öncesi son) oranları: kilitlendikten sonra DEĞİŞMEZ
    {_ODDS_COLS},
    closing_captured_at     TEXT,
    closing_minutes_before  REAL,
    ht_home INTEGER, ht_away INTEGER,
    ft_home INTEGER, ft_away INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_matches_key ON matches(match_key);
CREATE INDEX IF NOT EXISTS ix_matches_query ON matches(sport, status, ms_1, ms_2);
CREATE INDEX IF NOT EXISTS ix_matches_kickoff ON matches(kickoff_utc);

CREATE TABLE IF NOT EXISTS odds_snapshots (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id           TEXT NOT NULL REFERENCES matches(match_id),
    source             TEXT NOT NULL,
    fetched_at         TEXT NOT NULL,
    minutes_to_kickoff REAL,
    {_ODDS_COLS}
);
CREATE INDEX IF NOT EXISTS ix_snap_match ON odds_snapshots(match_id, fetched_at);

-- Maç öncesi son oranlar: tüm Alt/Üst çizgileri, İY Alt/Üst çizgileri, Maç Skoru, İY Skoru.
-- market: ou | ht_ou | score | ht_score ; line: çizgi (skor pazarlarında 0)
-- outcome: under/over veya skor ("1-0", "diğer"). Maç kilitlenince değişmez.
CREATE TABLE IF NOT EXISTS closing_markets (
    match_id    TEXT NOT NULL,
    market      TEXT NOT NULL,
    line        REAL NOT NULL DEFAULT 0,
    outcome     TEXT NOT NULL,
    odd         REAL NOT NULL,
    captured_at TEXT NOT NULL,
    PRIMARY KEY (match_id, market, line, outcome)
);

CREATE TABLE IF NOT EXISTS collector_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    provider    TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER NOT NULL DEFAULT 0,
    fetched     INTEGER DEFAULT 0,
    invalid     INTEGER DEFAULT 0,
    upserted    INTEGER DEFAULT 0,
    snapshots   INTEGER DEFAULT 0,
    errors      TEXT
);
"""


def connect(path: Path | str, create: bool = True) -> sqlite3.Connection:
    path = Path(path)
    if not create and not path.exists():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = DELETE")  # tek dosya: git/artifact dostu
    conn.executescript(SCHEMA)
    return conn


def is_healthy(path: Path | str) -> bool:
    path = Path(path)
    if not path.exists():
        return False
    try:
        conn = sqlite3.connect(str(path))
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            conn.execute("SELECT COUNT(*) FROM matches").fetchone()
            return ok
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        log.error("Sağlık kontrolü başarısız (%s): %s", path, exc)
        return False


def backup_last_good(db_path: Path, backup_dir: Path) -> Path | None:
    """Çalıştırma öncesi sağlıklı arşivin kopyasını al."""
    if not is_healthy(db_path):
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / "last_good.sqlite"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return target


def restore_last_good(db_path: Path, backup_dir: Path) -> bool:
    target = backup_dir / "last_good.sqlite"
    if is_healthy(target):
        shutil.copyfile(target, db_path)
        log.warning("Arşiv bozuk bulundu; son sağlıklı yedek geri yüklendi.")
        return True
    log.error("Geri yüklenecek sağlıklı yedek yok!")
    return False
