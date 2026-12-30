"""Benzer kapanış oranlı BİTMİŞ maçların sonuç istatistikleri."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass

from .models import TR_TZ, from_iso


@dataclass
class QueryParams:
    sport: str = "football"
    ms_1: float | None = None
    ms_x: float | None = None
    ms_2: float | None = None
    tol: float = 0.10           # 1-X-2 için ± mutlak tolerans
    ou_under: float | None = None
    ou_over: float | None = None
    ou_tol: float = 0.10        # Alt/Üst için ± mutlak tolerans
    ou_line: float | None = None  # ör. 2.5 (boşsa çizgi filtrelenmez)
    league: str | None = None   # içerir (büyük/küçük harf duyarsız)
    max_minutes_before: float | None = None  # kapanış en fazla kaç dk önce yakalanmış olmalı
    limit_matches: int = 100


def _result(h: int, a: int) -> str:
    return "1" if h > a else ("2" if h < a else "X")


def _pct(n: int, total: int) -> float:
    return round(100.0 * n / total, 1) if total else 0.0


def _dist(counter: Counter, total: int, top: int | None = None):
    return [{"value": k, "count": c, "pct": _pct(c, total)} for k, c in counter.most_common(top)]


def _ou(rows, line_col, h_col, a_col):
    over = under = push = 0
    for r in rows:
        line, h, a = r[line_col], r[h_col], r[a_col]
        if line is None or h is None or a is None:
            continue
        tot = h + a
        if tot > line:
            over += 1
        elif tot < line:
            under += 1
        else:
            push += 1
    n = over + under + push
    return {"n": n, "over": over, "under": under, "push": push,
            "over_pct": _pct(over, n), "under_pct": _pct(under, n), "push_pct": _pct(push, n)}


def similar(conn, p: QueryParams, min_warn: int = 50, min_critical: int = 20) -> dict:
    where = ["status='FINISHED'", "ft_home IS NOT NULL", "sport=?"]
    args: list = [p.sport]

    def rng(col, val, tol):
        if val is not None:
            where.append(f"{col} BETWEEN ? AND ?")
            args.extend([round(val - tol, 4), round(val + tol, 4)])

    rng("ms_1", p.ms_1, p.tol)
    rng("ms_x", p.ms_x, p.tol)
    rng("ms_2", p.ms_2, p.tol)
    rng("ou_under", p.ou_under, p.ou_tol)
    rng("ou_over", p.ou_over, p.ou_tol)
    if p.ou_line is not None:
        where.append("ABS(ou_line - ?) < 0.001")
        args.append(p.ou_line)
    if p.league:
        where.append("LOWER(league) LIKE ?")
        args.append(f"%{p.league.lower()}%")
    if p.max_minutes_before is not None:
        where.append("closing_minutes_before <= ?")
        args.append(p.max_minutes_before)
    if all(v is None for v in (p.ms_1, p.ms_x, p.ms_2, p.ou_under, p.ou_over)):
        where.append("1=1")  # filtre yok: tüm bitmiş maçlar
    rows = conn.execute(
        f"SELECT * FROM matches WHERE {' AND '.join(where)} ORDER BY kickoff_utc DESC", args
    ).fetchall()
    n = len(rows)

    if n == 0:
        level, warning = "none", "Bu aralıkta arşivde bitmiş maç YOK. Toleransı artırmayı deneyin."
    elif n < min_critical:
        level, warning = "critical", (f"ÇOK AZ ÖRNEK ({n} maç < {min_critical}). Yüzdeler istatistiksel "
                                      "olarak güvenilmez; tesadüf payı çok yüksek.")
    elif n < min_warn:
        level, warning = "low", f"Az örnek ({n} maç < {min_warn}). Sonuçları dikkatli yorumlayın."
    else:
        level, warning = "ok", None

    ms, ht_res, ft_sc, ht_sc, htft_sc, htft_res = (Counter() for _ in range(6))
    n_ht = 0
    for r in rows:
        ms[_result(r["ft_home"], r["ft_away"])] += 1
        ft_sc[f"{r['ft_home']}-{r['ft_away']}"] += 1
        if r["ht_home"] is not None:
            n_ht += 1
            ht_res[_result(r["ht_home"], r["ht_away"])] += 1
            ht_sc[f"{r['ht_home']}-{r['ht_away']}"] += 1
            htft_sc[f"{r['ht_home']}-{r['ht_away']} / {r['ft_home']}-{r['ft_away']}"] += 1
            htft_res[f"{_result(r['ht_home'], r['ht_away'])}/{_result(r['ft_home'], r['ft_away'])}"] += 1

    def three(c: Counter, total: int):
        return {k: {"count": c.get(k, 0), "pct": _pct(c.get(k, 0), total)} for k in ("1", "X", "2")}

    matches = []
    for r in rows[: p.limit_matches]:
        matches.append({
            "date": from_iso(r["kickoff_utc"]).astimezone(TR_TZ).strftime("%d.%m.%Y %H:%M"),
            "league": r["league"], "home": r["home"], "away": r["away"],
            "ms": [r["ms_1"], r["ms_x"], r["ms_2"]],
            "ou": [r["ou_line"], r["ou_under"], r["ou_over"]],
            "ht": None if r["ht_home"] is None else f"{r['ht_home']}-{r['ht_away']}",
            "ft": f"{r['ft_home']}-{r['ft_away']}",
            "closing_minutes_before": r["closing_minutes_before"],
        })

    return {
        "params": asdict(p),
        "n": n, "n_with_ht": n_ht,
        "level": level, "warning": warning,
        "ms": three(ms, n),
        "ht_ms": three(ht_res, n_ht),
        "ou": _ou(rows, "ou_line", "ft_home", "ft_away"),
        "ht_ou": _ou(rows, "ht_ou_line", "ht_home", "ht_away"),
        "top_ft_scores": _dist(ft_sc, n, 10),
        "top_ht_scores": _dist(ht_sc, n_ht, 10),
        "top_htft_scores": _dist(htft_sc, n_ht, 10),
        "htft_results": _dist(htft_res, n_ht),
        "matches": matches,
    }


def archive_stats(conn) -> dict:
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    last = conn.execute("SELECT * FROM collector_runs ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "matches": q("SELECT COUNT(*) FROM matches"),
        "finished_with_odds": q("SELECT COUNT(*) FROM matches WHERE status='FINISHED' AND ms_1 IS NOT NULL"),
        "football_finished": q("SELECT COUNT(*) FROM matches WHERE sport='football' AND status='FINISHED' AND ms_1 IS NOT NULL"),
        "basketball_finished": q("SELECT COUNT(*) FROM matches WHERE sport='basketball' AND status='FINISHED' AND ms_1 IS NOT NULL"),
        "scheduled": q("SELECT COUNT(*) FROM matches WHERE status='SCHEDULED'"),
        "snapshots": q("SELECT COUNT(*) FROM odds_snapshots"),
        "last_run": dict(last) if last else None,
    }
