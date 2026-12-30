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
    -- Tüm Alt/Üst çizgileri, İY Alt/Üst çizgileri, Maç Skoru ve İY Skoru (sıkıştırılmış metin)
    ou_lines TEXT, ht_ou_lines TEXT, score_odds TEXT, ht_score_odds TEXT,
    markets_captured_at TEXT,
    -- Devre arasında iddaa'nın yenilediği canlı oranlar (son devre arası çekimi; 2. yarı başlayınca sabit)
    live_state TEXT,                       -- 1Y | DA | 2Y | MS
    live_ms_1 REAL, live_ms_x REAL, live_ms_2 REAL,
    h2_1 REAL, h2_x REAL, h2_2 REAL,       -- 2. Yarı Sonucu
    live_ou_lines TEXT, h2_ou_lines TEXT,  -- maç toplamı / 2. yarı Alt/Üst çizgileri (sıkıştırılmış)
    ht_odds_at TEXT,
    h2_pre TEXT,
    live_home INTEGER, live_away INTEGER,  -- canlı skor (son görülen)
    live_min INTEGER, live_code INTEGER, live_at TEXT,                           -- maç öncesi 2. Yarı Sonucu (iddaa 2_36) "1=..|x=..|2=.."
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
CREATE UNIQUE INDEX IF NOT EXISTS ux_snap ON odds_snapshots(match_id, fetched_at, source);

-- Yerel arşivin hangi günlük CSV dosyalarından kurulduğu (artımlı geri yükleme için)
CREATE TABLE IF NOT EXISTS import_log (
    path  TEXT PRIMARY KEY,
    size  INTEGER NOT NULL,
    mtime INTEGER NOT NULL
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
    _migrate(conn)
    return conn


NEW_MATCH_COLS = {"ou_lines": "TEXT", "ht_ou_lines": "TEXT", "score_odds": "TEXT", "ht_score_odds": "TEXT",
                  "markets_captured_at": "TEXT", "live_state": "TEXT",
                  "live_ms_1": "REAL", "live_ms_x": "REAL", "live_ms_2": "REAL",
                  "h2_1": "REAL", "h2_x": "REAL", "h2_2": "REAL",
                  "live_ou_lines": "TEXT", "h2_ou_lines": "TEXT", "ht_odds_at": "TEXT", "h2_pre": "TEXT",
                  "live_home": "INTEGER", "live_away": "INTEGER", "live_min": "INTEGER",
                  "live_code": "INTEGER", "live_at": "TEXT"}


def _migrate(conn) -> None:
    """Eski sürüm veritabanlarını yeni şemaya getir."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(matches)")}
    for col, typ in NEW_MATCH_COLS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE matches ADD COLUMN {col} {typ}")
    old = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='closing_markets'").fetchone()
    if old:
        from .models import markets_to_columns
        rows = conn.execute("SELECT match_id, market, line, outcome, odd, captured_at FROM closing_markets").fetchall()
        by: dict = {}
        for r in rows:
            by.setdefault(r[0], {"m": [], "at": r[5]})["m"].append((r[1], r[2], r[3], r[4]))
        for mid, v in by.items():
            cols = markets_to_columns(v["m"])
            if cols:
                conn.execute(f"UPDATE matches SET {', '.join(k + '=?' for k in cols)}, markets_captured_at=? "
                             "WHERE match_id=?", (*cols.values(), v["at"], mid))
        conn.execute("DROP TABLE closing_markets")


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
