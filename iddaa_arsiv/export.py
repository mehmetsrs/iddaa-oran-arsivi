"""Arşiv dosyaları: maç tarihine göre GÜNLÜK CSV (5+ yıl için ölçeklenir).

    data/exports/2026/12/2026-12-30_matches.csv     o gün başlayan maçlar (kapanış oranları + skorlar)
    data/exports/2026/12/2026-12-30_snapshots.csv   o günün maçlarının oran geçmişi

Neden günlük: bir maç yalnızca birkaç gün değişir (bültene girişten sonuç gelene kadar).
Eski günlerin dosyaları bir daha değişmez -> git geçmişi küçük kalır, GitHub'ın dosya başı
100 MB sınırına hiç yaklaşılmaz, toplayıcı yalnızca son günleri yükleyerek hızlı çalışır.
Yerel panel ise yalnızca değişen dosyaları içeri alır (import_log).
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# Toplayıcının dokunduğu gün aralığı (maç tarihine göre, UTC)
RECENT_PAST_DAYS = 4      # sonuç servisi en fazla ~3 gün geriye gidiyor
RECENT_FUTURE_DAYS = 21   # bülten birkaç gün, uzun vadeli maçlar daha ileriyi gösterebilir


def recent_days(today: date | None = None) -> list[date]:
    today = today or datetime.now(timezone.utc).date()
    return [today + timedelta(days=i) for i in range(-RECENT_PAST_DAYS, RECENT_FUTURE_DAYS + 1)]


def _day_dir(export_dir: Path, d: date) -> Path:
    return export_dir / f"{d:%Y}" / f"{d:%m}"


def _csv_bytes(cols, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    w.writerows([tuple(r) for r in rows])
    return buf.getvalue().encode("utf-8")


def _write_if_changed(path: Path, data: bytes) -> bool:
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)  # atomik
    return True


def export_days(conn, export_dir: Path, days: list[date]) -> dict:
    """Verilen günlerin dosyalarını yazar (yalnızca değişenleri). Dönüş: özet."""
    written = rows_total = 0
    for d in days:
        prefix = d.isoformat()
        cur = conn.execute("SELECT * FROM matches WHERE substr(kickoff_utc,1,10)=? ORDER BY kickoff_utc, "
                           "match_id", (prefix,))
        cols = [c[0] for c in cur.description]
        mrows = cur.fetchall()
        base = _day_dir(export_dir, d)
        if mrows:
            written += _write_if_changed(base / f"{prefix}_matches.csv", _csv_bytes(cols, mrows))
            rows_total += len(mrows)
            snap_cols = [c[1] for c in conn.execute("PRAGMA table_info(odds_snapshots)") if c[1] != "id"]
            cur = conn.execute(
                f"SELECT {', '.join('s.' + c for c in snap_cols)} FROM odds_snapshots s JOIN matches m USING(match_id) "
                "WHERE substr(m.kickoff_utc,1,10)=? ORDER BY s.match_id, s.fetched_at", (prefix,))
            scols = [c[0] for c in cur.description]
            srows = cur.fetchall()
            if srows:
                written += _write_if_changed(base / f"{prefix}_snapshots.csv", _csv_bytes(scols, srows))
        else:  # maç ertelenip başka güne taşındıysa eski günün dosyası boşalır
            for kind in ("matches", "snapshots"):
                p = base / f"{prefix}_{kind}.csv"
                if p.exists():
                    p.unlink()
                    written += 1
    return {"files_changed": written, "matches_in_window": rows_total}


def export_recent(conn, export_dir: Path) -> dict:
    return export_days(conn, export_dir, recent_days())


def export_all(conn, export_dir: Path) -> dict:
    days = [r[0] for r in conn.execute("SELECT DISTINCT substr(kickoff_utc,1,10) FROM matches ORDER BY 1")]
    return export_days(conn, export_dir, [date.fromisoformat(d) for d in days])


def _upsert_file(conn, path: Path, table: str) -> int:
    with path.open(encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        try:
            cols = next(r)
        except StopIteration:
            return 0
        have = {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}
        keep = [i for i, c in enumerate(cols) if c in have and not (table == "odds_snapshots" and c == "id")]  # eski/yeni sürüm sütun farkına dayanıklı
        cols = [cols[i] for i in keep]
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
        if table == "matches":
            sql += " ON CONFLICT(match_id) DO UPDATE SET " + ", ".join(
                f"{c}=excluded.{c}" for c in cols if c != "match_id")
        else:
            sql = sql.replace("INSERT INTO", "INSERT OR IGNORE INTO", 1)
        n = 0
        for row in r:
            conn.execute(sql, [None if row[i] == "" else row[i] for i in keep])
            n += 1
    return n


def import_files(conn, export_dir: Path, days: list[date] | None = None, force: bool = False) -> dict:
    """Günlük dosyaları içeri al. Yalnızca değişmiş dosyalar okunur (import_log)."""
    if days is None:
        files = sorted(export_dir.glob("*/*/*_matches.csv")) + sorted(export_dir.glob("*/*/*_snapshots.csv"))
    else:
        files = []
        for d in days:
            base = _day_dir(export_dir, d)
            files += [base / f"{d.isoformat()}_matches.csv", base / f"{d.isoformat()}_snapshots.csv"]
        files = [f for f in files if f.exists()]
    files.sort(key=lambda p: (p.name.endswith("_snapshots.csv"), p.name))  # önce maçlar, gün sırasıyla
    stats = {"files_read": 0, "files_skipped": 0, "rows": 0}
    conn.execute("BEGIN")
    try:
        for f in files:
            st = f.stat()
            key = f.relative_to(export_dir).as_posix()
            prev = conn.execute("SELECT size, mtime FROM import_log WHERE path=?", (key,)).fetchone()
            if not force and prev and prev[0] == st.st_size and prev[1] == int(st.st_mtime):
                stats["files_skipped"] += 1
                continue
            table = "matches" if f.name.endswith("_matches.csv") else "odds_snapshots"
            stats["rows"] += _upsert_file(conn, f, table)
            stats["files_read"] += 1
            conn.execute("INSERT OR REPLACE INTO import_log (path, size, mtime) VALUES (?,?,?)",
                         (key, st.st_size, int(st.st_mtime)))
        # eski tek-dosya biçimi (ilk sürüm) varsa onu da al
        for legacy, table in (("matches.csv", "matches"), ("odds_snapshots.csv", "odds_snapshots")):
            p = export_dir / legacy
            if p.exists():
                stats["rows"] += _upsert_file(conn, p, table)
                stats["files_read"] += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return stats


# Geriye dönük uyumluluk (eski komut adları)
def import_csv(conn, export_dir: Path) -> dict:
    return import_files(conn, export_dir)
