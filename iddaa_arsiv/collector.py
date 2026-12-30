"""Toplama döngüsü: beslemeleri arşive işler.

Kurallar
--------
* Kapanış oranı = maç başlamadan ÖNCE çekilmiş son bülten oranı.
  Her bülten çekiminde (oran değiştiyse) `odds_snapshots`'a satır eklenir ve
  `matches` içindeki kapanış alanları güncellenir.
* Maç saati geldiğinde (kickoff - LOCK_MINUTES_BEFORE) veya durum HT/FINISHED
  olduğunda `locked=1` olur; bundan sonra kapanış oranları ASLA değişmez.
* Sonuç beslemesi (update_only) yalnızca arşivde zaten olan maçları günceller;
  eşleşme önce match_id (iddaa event id), yoksa spor+TR günü+normalize takım adı.
* Durum geri gitmez (FINISHED -> SCHEDULED olmaz).
* Bir beslemedeki kayıtların çoğu şemaya uymuyorsa (MAX_INVALID_RATIO) o besleme
  hiç yazılmaz (kaynak şema değiştirmiş olabilir) -> mevcut arşiv korunur.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import db as dbm
from .models import (MARKET_GROUPS, ODDS_FIELDS, STATUS_RANK, MatchRecord, SchemaError,
                     from_iso, markets_to_columns, parse_record, to_iso, utcnow)
from .providers.base import Feed, Provider

log = logging.getLogger(__name__)


@dataclass
class RunReport:
    provider: str
    ok: bool = False
    fetched: int = 0
    invalid: int = 0
    upserted: int = 0
    snapshots: int = 0
    errors: list[str] = field(default_factory=list)


def _find(conn, rec: MatchRecord):
    row = conn.execute("SELECT * FROM matches WHERE match_id=?", (rec.match_id,)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM matches WHERE match_key=? ORDER BY created_at LIMIT 1",
                           (rec.match_key,)).fetchone()
    return row


def _merged_odds(row, new: dict) -> dict:
    """Yeni beslemede olan piyasa gruplarını bütün olarak değiştir, olmayanları koru."""
    cur = {f: (row[f] if row is not None else None) for f in ODDS_FIELDS}
    for fields in MARKET_GROUPS.values():
        if any(f in new for f in fields):
            for f in fields:
                cur[f] = new.get(f)
    return cur


def _snapshot_due(last, fetched_at: datetime, kickoff: datetime) -> bool:
    """Oran geçmişi 5 yılda şişmesin: ilk (açılış) oran her zaman; sonra en az 2 saatte bir,
    son 1 saatte en az 10 dakikada bir. Kapanış oranı zaten matches tablosunda tam tutulur."""
    if last is None:
        return True
    gap = (fetched_at - from_iso(last["fetched_at"])).total_seconds() / 60
    to_ko = (kickoff - fetched_at).total_seconds() / 60
    return gap >= 120 or (to_ko <= 60 and gap >= 10)


def apply_record(conn, rec: MatchRecord, fetched_at: datetime, source: str,
                 lock_minutes: int, update_only: bool) -> tuple[bool, bool]:
    """Bir kaydı işler. Dönüş: (yazıldı_mı, snapshot_eklendi_mi)."""
    now_iso = to_iso(utcnow())
    cutoff = rec.kickoff - timedelta(minutes=lock_minutes)
    prematch = rec.status == "SCHEDULED" and fetched_at < cutoff
    row = _find(conn, rec)

    if row is None:
        if update_only:
            return False, False
        conn.execute(
            """INSERT INTO matches (match_id, match_key, source, sport, league, kickoff_utc,
                   home, away, status, locked, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rec.match_id, rec.match_key, source, rec.sport, rec.league, to_iso(rec.kickoff),
             rec.home, rec.away, "SCHEDULED", 0 if prematch else 1, now_iso, now_iso))
        row = conn.execute("SELECT * FROM matches WHERE match_id=?", (rec.match_id,)).fetchone()

    mid = row["match_id"]
    locked = bool(row["locked"])

    # Erteleme: kilitli ama hiç başlamamış (skor yok) ve yeni tarih ileride -> kilidi aç
    if locked and prematch and row["status"] == "SCHEDULED" and row["ft_home"] is None \
            and row["ht_home"] is None and to_iso(rec.kickoff) != row["kickoff_utc"]:
        log.info("Ertelenmiş maç yeniden açıldı: %s (%s -> %s)", mid, row["kickoff_utc"],
                 to_iso(rec.kickoff))
        conn.execute("UPDATE matches SET locked=0, kickoff_utc=? WHERE match_id=?",
                     (to_iso(rec.kickoff), mid))
        locked = False

    snap_added = False
    if prematch and not locked:
        conn.execute("UPDATE matches SET league=?, kickoff_utc=?, home=?, away=? WHERE match_id=?",
                     (rec.league or row["league"], to_iso(rec.kickoff), rec.home, rec.away, mid))
        if rec.odds:
            last = conn.execute(
                f"SELECT fetched_at, {', '.join(ODDS_FIELDS)} FROM odds_snapshots WHERE match_id=? "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1", (mid,)).fetchone()
            new_vals = tuple(rec.odds.get(f) for f in ODDS_FIELDS)
            prev = None if last is None else tuple(last[f] for f in ODDS_FIELDS)
            if prev != new_vals and _snapshot_due(last, fetched_at, rec.kickoff):
                mins = (rec.kickoff - fetched_at).total_seconds() / 60
                conn.execute(
                    f"""INSERT INTO odds_snapshots (match_id, source, fetched_at, minutes_to_kickoff,
                        {', '.join(ODDS_FIELDS)}) VALUES (?,?,?,?,{','.join('?' * len(ODDS_FIELDS))})""",
                    (mid, source, to_iso(fetched_at), round(mins, 1), *new_vals))
                snap_added = True
            merged = _merged_odds(row, rec.odds)
            mins = (rec.kickoff - fetched_at).total_seconds() / 60
            conn.execute(
                f"""UPDATE matches SET {', '.join(f + '=?' for f in ODDS_FIELDS)},
                    closing_captured_at=?, closing_minutes_before=? WHERE match_id=?""",
                (*[merged[f] for f in ODDS_FIELDS], to_iso(fetched_at), round(mins, 1), mid))

    if prematch and not locked and rec.markets:
        cols = markets_to_columns(rec.markets)  # gelen pazar grupları bütün olarak yenilenir
        if cols:
            conn.execute(f"UPDATE matches SET {', '.join(k + '=?' for k in cols)}, markets_captured_at=? "
                         "WHERE match_id=?", (*cols.values(), to_iso(fetched_at), mid))

    # Durum ve skor
    old_status = row["status"]
    new_status = rec.status if STATUS_RANK[rec.status] > STATUS_RANK[old_status] else old_status
    lock_now = locked or rec.status != "SCHEDULED" or fetched_at >= cutoff
    sets = {"status": new_status, "locked": 1 if lock_now else 0, "updated_at": now_iso}
    if rec.ht is not None:
        sets["ht_home"], sets["ht_away"] = rec.ht
    if rec.ft is not None and rec.status == "FINISHED":
        sets["ft_home"], sets["ft_away"] = rec.ft
    conn.execute(f"UPDATE matches SET {', '.join(k + '=?' for k in sets)} WHERE match_id=?",
                 (*sets.values(), mid))
    return True, snap_added


def sweep_locks(conn, now: datetime, lock_minutes: int) -> int:
    cur = conn.execute("UPDATE matches SET locked=1 WHERE locked=0 AND kickoff_utc <= ?",
                       (to_iso(now + timedelta(minutes=lock_minutes)),))
    return cur.rowcount


HT_ODDS_COLS = ("live_ms_1", "live_ms_x", "live_ms_2", "h2_1", "h2_x", "h2_2", "live_ou_lines")


def apply_live(conn, raw: dict, fetched_at: datetime) -> bool:
    """Canlı durum + devre arası oranları. Oranlar yalnızca devre arasında (DA) yazılır; her
    turda yenilenir, 2. yarı başlayınca son devre arası değerinde kalır."""
    try:
        rec = parse_record({k: v for k, v in raw.items()
                            if k not in ("live_state", "ht_odds", "book_id", "live_score", "live_min", "live_code")}
                           | {"status": "SCHEDULED"})
    except SchemaError:
        return False
    row = _find(conn, rec)
    if row is None:
        return False
    sets = {"live_state": raw.get("live_state"), "live_min": raw.get("live_min"),
            "live_code": raw.get("live_code"), "live_at": to_iso(fetched_at)}
    if raw.get("live_score"):
        sets["live_home"], sets["live_away"] = raw["live_score"]
    odds = raw.get("ht_odds") or {}
    if raw.get("live_state") == "DA" and odds:
        # 3'lü gruplar bütün olarak yenilenir; devre biterken askıya alınan (gelmeyen) pazar
        # son geçerli değerinde kalır.
        for grp in (("live_ms_1", "live_ms_x", "live_ms_2"), ("h2_1", "h2_x", "h2_2"),
                    ("live_ou_lines",)):
            if any(odds.get(c) is not None for c in grp):
                for c in grp:
                    sets[c] = odds.get(c)
        if any(c in sets for c in HT_ODDS_COLS):
            sets["ht_odds_at"] = to_iso(fetched_at)
    conn.execute(f"UPDATE matches SET {', '.join(k + '=?' for k in sets)} WHERE match_id=?",
                 (*sets.values(), row["match_id"]))
    return True


def apply_feed(conn, feed: Feed, source: str, lock_minutes: int, max_invalid_ratio: float,
               report: RunReport) -> None:
    if feed.kind == "live":
        conn.execute("SAVEPOINT feed")
        try:
            report.fetched += len(feed.records)
            report.upserted += sum(apply_live(conn, r, feed.fetched_at) for r in feed.records)
            conn.execute("RELEASE feed")
        except Exception as exc:
            conn.execute("ROLLBACK TO feed")
            conn.execute("RELEASE feed")
            report.errors.append(f"{feed.label}: yazma hatası: {exc!r}")
            log.exception("canlı besleme yazılamadı")
        return
    parsed, invalid, reasons = [], 0, []
    for raw in feed.records:
        try:
            parsed.append(parse_record(raw))
        except SchemaError as exc:
            invalid += 1
            if len(reasons) < 5:
                reasons.append(str(exc))
    report.fetched += len(feed.records)
    report.invalid += invalid
    if feed.records and invalid / len(feed.records) > max_invalid_ratio:
        msg = (f"{feed.label}: {invalid}/{len(feed.records)} kayıt geçersiz -> şema değişmiş "
               f"olabilir, besleme YAZILMADI. Örnek: {reasons}")
        log.error(msg)
        report.errors.append(msg)
        return
    if invalid:
        log.warning("%s: %d geçersiz kayıt atlandı. Örnek: %s", feed.label, invalid, reasons)
    conn.execute("SAVEPOINT feed")
    try:
        for rec in parsed:
            wrote, snap = apply_record(conn, rec, feed.fetched_at, source, lock_minutes,
                                       feed.update_only)
            report.upserted += wrote
            report.snapshots += snap
        conn.execute("RELEASE feed")
    except Exception as exc:
        conn.execute("ROLLBACK TO feed")
        conn.execute("RELEASE feed")
        msg = f"{feed.label}: yazma hatası, besleme geri alındı: {exc!r}"
        log.exception(msg)
        report.errors.append(msg)


def run_provider(conn, provider: Provider, settings, now: datetime | None = None) -> RunReport:
    now = now or utcnow()
    rep = RunReport(provider.name)
    started = to_iso(utcnow())
    try:
        feeds = provider.fetch(now)
        rep.errors.extend(getattr(provider, "last_errors", []) or [])
    except Exception as exc:
        log.error("Provider %s başarısız: %s", provider.name, exc)
        rep.errors.append(f"fetch: {exc}")
        feeds = []
    conn.execute("BEGIN")
    try:
        for feed in feeds:
            apply_feed(conn, feed, provider.name, settings.lock_minutes_before,
                       settings.max_invalid_ratio, rep)
        sweep_locks(conn, now, settings.lock_minutes_before)
        # En az bir besleme alındıysa çalıştırma başarılı sayılır (kısmi hatalar errors'ta)
        rep.ok = bool(feeds)
        conn.execute(
            """INSERT INTO collector_runs (provider, started_at, finished_at, ok, fetched, invalid,
               upserted, snapshots, errors) VALUES (?,?,?,?,?,?,?,?,?)""",
            (provider.name, started, to_iso(utcnow()), int(rep.ok), rep.fetched, rep.invalid,
             rep.upserted, rep.snapshots,
             json.dumps(rep.errors, ensure_ascii=False) if rep.errors else None))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return rep


def collect(settings, providers: list[Provider], now: datetime | None = None) -> list[RunReport]:
    """Yedek al -> topla -> sağlık kontrolü (bozulduysa yedeği geri yükle)."""
    dbm.backup_last_good(settings.db_path, settings.backup_dir)
    reports = []
    conn = dbm.connect(settings.db_path)
    try:
        for p in providers:
            try:
                reports.append(run_provider(conn, p, settings, now))
            except sqlite3.DatabaseError as exc:
                log.exception("Veritabanı hatası (%s): %s", p.name, exc)
                reports.append(RunReport(p.name, errors=[f"db: {exc}"]))
    finally:
        conn.close()
    if not dbm.is_healthy(settings.db_path):
        dbm.restore_last_good(settings.db_path, settings.backup_dir)
    return reports


__all__ = ["collect", "run_provider", "apply_record", "apply_feed", "sweep_locks", "RunReport",
           "from_iso"]
