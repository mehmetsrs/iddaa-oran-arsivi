"""Telefon sitesi (GitHub Pages) için veri dosyaları: docs/data/*.json

    docs/data/meta.json                 son güncelleme, sayılar, yıl listesi
    docs/data/upcoming.json             bültendeki yaklaşan maçlar (tüm oranlarıyla)
    docs/data/finished-<spor>-<yıl>.json  bitmiş maçlar, yıl yıl (telefon yalnızca gerekeni indirir)

Bitmiş maç satırı (dizi, sırası sabit — docs/index.html bunu okur):
    [tarih_tr, lig, ev, dep, ms1, msx, ms2, ou_çizgi, ou_alt, ou_üst, alt25, üst25,
     iy1, iyx, iy2, iy_ev, iy_dep, ms_ev, ms_dep,
     da1, dax, da2,  2y1, 2yx, 2y2,  da_çizgi, da_alt, da_üst,
     ö_ms1, ö_msx, ö_ms2,  ö_2y1, ö_2yx, ö_2y2,  ö_alt, ö_üst]
       da* = devre arasında yenilenen canlı Maç Sonucu, 2y* = canlı 2. Yarı Sonucu,
       da_çizgi/alt/üst = devre skoruna göre yenilenen maç Alt/Üst (basketbolda Toplam Sayı), en dengeli çizgi;
       ö_* = aynı pazarların MAÇ ÖNCESİ (kapanış) oranları -> sitede parantez içinde.
    docs/data/live.json   şu an oynanan maçlar: canlı skor, maç başı ve devre arası oranları
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import TR_TZ, balanced_line, from_iso, unpack_lines, unpack_scores, utcnow, to_iso

log = logging.getLogger(__name__)
SPORTS = ("football", "basketball")


def _r(x):
    return None if x is None else round(float(x), 2)


def _tr(iso: str) -> str:
    return from_iso(iso).astimezone(TR_TZ).strftime("%Y-%m-%d %H:%M")


def _ou25(r):
    if r["ou_line"] == 2.5:
        return _r(r["ou_under"]), _r(r["ou_over"])
    v = unpack_lines(r["ou_lines"]).get(2.5) or {}
    return _r(v.get("under")), _r(v.get("over"))


def _ht_cols(r) -> list:
    from .query import _da
    return [x if not isinstance(x, float) else round(x, 2) for x in _da(r)]


def _lines_json(packed):
    return {f"{k:g}": [v.get("under"), v.get("over")] for k, v in unpack_lines(packed).items()}


def _live(conn) -> list:
    """Şu an oynanan maçlar (son 20 dk'da canlı görülmüş, bitmemiş): canlı skor/dakika, maç başı
    oranları ve devre arasına girildiyse devre arası oranları."""
    rows = conn.execute(
        "SELECT * FROM matches WHERE live_at IS NOT NULL AND live_at > ? AND status != 'FINISHED' "
        "AND live_state IN ('1Y','DA','2Y') ORDER BY kickoff_utc, league",
        (to_iso(utcnow() - timedelta(minutes=20)),)).fetchall()
    out = []
    for r in rows:
        u25, o25 = _ou25(r)
        out.append({
            "s": "f" if r["sport"] == "football" else "b", "t": _tr(r["kickoff_utc"]), "lg": r["league"] or "",
            "h": r["home"], "a": r["away"], "st": r["live_state"], "code": r["live_code"], "min": r["live_min"],
            "sc": None if r["live_home"] is None else [r["live_home"], r["live_away"]],
            "ht": None if r["ht_home"] is None or r["live_state"] == "1Y" else [r["ht_home"], r["ht_away"]],
            "o": [_r(r["ms_1"]), _r(r["ms_x"]), _r(r["ms_2"]), r["ou_line"], _r(r["ou_under"]), _r(r["ou_over"]),
                  u25, o25, _r(r["ht_1"]), _r(r["ht_x"]), _r(r["ht_2"])],
            "da": _ht_cols(r) if r["ht_odds_at"] else None,
            "at": _tr(r["ht_odds_at"])[11:] if r["ht_odds_at"] else None,
            "lou": _lines_json(r["live_ou_lines"]), "pou": _lines_json(r["ou_lines"]),
        })
    return out


def _write(path: Path, obj) -> bool:
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def _finished_rows(conn, sport: str, year: int) -> list:
    rows = conn.execute(
        "SELECT * FROM matches WHERE sport=? AND status='FINISHED' AND ft_home IS NOT NULL AND ms_1 IS NOT NULL "
        "AND substr(kickoff_utc,1,4)=? ORDER BY kickoff_utc DESC", (sport, str(year))).fetchall()
    out = []
    for r in rows:
        u25, o25 = _ou25(r)
        out.append([_tr(r["kickoff_utc"]), r["league"] or "", r["home"], r["away"],
                    _r(r["ms_1"]), _r(r["ms_x"]), _r(r["ms_2"]), r["ou_line"], _r(r["ou_under"]),
                    _r(r["ou_over"]), u25, o25, _r(r["ht_1"]), _r(r["ht_x"]), _r(r["ht_2"]),
                    r["ht_home"], r["ht_away"], r["ft_home"], r["ft_away"], *_ht_cols(r)])
    return out


def _upcoming(conn) -> list:
    rows = conn.execute(
        "SELECT * FROM matches WHERE status='SCHEDULED' AND kickoff_utc > ? AND ms_1 IS NOT NULL "
        "ORDER BY kickoff_utc, league", (to_iso(utcnow()),)).fetchall()
    out = []
    for r in rows:
        u25, o25 = _ou25(r)
        out.append({
            "s": "f" if r["sport"] == "football" else "b", "t": _tr(r["kickoff_utc"]), "lg": r["league"] or "",
            "h": r["home"], "a": r["away"],
            "o": [_r(r["ms_1"]), _r(r["ms_x"]), _r(r["ms_2"]), r["ou_line"], _r(r["ou_under"]), _r(r["ou_over"]),
                  u25, o25, _r(r["ht_1"]), _r(r["ht_x"]), _r(r["ht_2"])],
            "ou": {f"{k:g}": [v.get("under"), v.get("over")] for k, v in unpack_lines(r["ou_lines"]).items()},
            "hou": {f"{k:g}": [v.get("under"), v.get("over")] for k, v in unpack_lines(r["ht_ou_lines"]).items()},
            "sc": unpack_scores(r["score_odds"]), "hsc": unpack_scores(r["ht_score_odds"]),
            "m": r["closing_minutes_before"],
        })
    return out


def build_site(conn, site_dir: Path, years: list[int] | None = None) -> dict:
    """Site verisini yaz. years=None -> yalnızca bu yıl ve geçen yıl (watch için hızlı)."""
    data = site_dir / "data"
    all_years = sorted({int(y[0]) for y in conn.execute(
        "SELECT DISTINCT substr(kickoff_utc,1,4) FROM matches WHERE status='FINISHED'") if y[0]}, reverse=True)
    if years is None:
        now = datetime.now(timezone.utc).year
        years = [y for y in all_years if y >= now - 1]
    changed = 0
    counts = {}
    for sport in SPORTS:
        for y in years:
            rows = _finished_rows(conn, sport, y)
            p = data / f"finished-{sport}-{y}.json"
            if rows:
                changed += _write(p, rows)
            elif p.exists():
                p.unlink()
                changed += 1
    for sport in SPORTS:
        counts[sport] = conn.execute("SELECT COUNT(*) FROM matches WHERE sport=? AND status='FINISHED' AND "
                                     "ft_home IS NOT NULL AND ms_1 IS NOT NULL", (sport,)).fetchone()[0]
    years_by = {s: [int(y[0]) for y in conn.execute(
        "SELECT DISTINCT substr(kickoff_utc,1,4) FROM matches WHERE sport=? AND status='FINISHED' AND "
        "ft_home IS NOT NULL AND ms_1 IS NOT NULL ORDER BY 1 DESC", (s,))] for s in SPORTS}
    up = _upcoming(conn)
    changed += _write(data / "upcoming.json", up)
    changed += _write(data / "live.json", _live(conn))
    last = conn.execute("SELECT MAX(updated_at) FROM matches").fetchone()[0]
    try:
        last_tr = from_iso(last).astimezone(TR_TZ).strftime("%d.%m.%Y %H:%M")
    except Exception:
        last_tr = "-"
    if changed:  # meta yalnızca veri değişince değişsin (gereksiz commit olmasın)
        _write(data / "meta.json", {"updated": last_tr, "finished": counts, "years": years_by,
                                    "upcoming": len(up)})
    return {"site_files_changed": changed, "upcoming": len(up), **{f"finished_{k}": v for k, v in counts.items()}}
