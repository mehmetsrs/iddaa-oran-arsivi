"""Benzer kapanış oranlı BİTMİŞ maçların sonuç istatistikleri."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field

from .models import TR_TZ, balanced_line, from_iso, unpack_lines, unpack_scores


@dataclass
class QueryParams:
    sport: str = "football"
    ms_1: float | None = None
    ms_x: float | None = None
    ms_2: float | None = None
    tol: float = 0.10           # 1-X-2 için ± mutlak tolerans
    ht_1: float | None = None   # İlk yarı 1-X-2 (isteğe bağlı)
    ht_x: float | None = None
    ht_2: float | None = None
    ht_tol: float = 0.15
    ou_under: float | None = None
    ou_over: float | None = None
    ou_tol: float = 0.10        # Alt/Üst için ± mutlak tolerans
    ou_line: float | None = None  # ör. 2.5 (boşsa çizgi filtrelenmez)
    league: str | None = None   # içerir (büyük/küçük harf duyarsız)
    max_minutes_before: float | None = None  # kapanış en fazla kaç dk önce yakalanmış olmalı
    ht_score: str | None = None   # "1-0" gibi: yalnızca bu devre skoruyla bitenler
    ft_score: str | None = None   # "2-1" gibi: yalnızca bu maç sonu skoruyla bitenler
    team: str | None = None       # takım adı içerir
    # Devre arası canlı oranlar: {"live_ms_1": 1.9, "h2_x": 2.2, ...} (tolerans = tol)
    halftime: dict = field(default_factory=dict)
    limit_matches: int = 100


def _parse_score(v):
    import re
    m = re.fullmatch(r"\s*(\d+)\s*[-:]\s*(\d+)\s*", v or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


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


# Her benzer maçın gol/sayı toplamı sabit çizgilere göre (maçın kendi çizgisinden bağımsız)
FT_LINES = {"football": (0.5, 1.5, 2.5, 3.5, 4.5), "basketball": ()}
HT_LINES = {"football": (0.5, 1.5, 2.5), "basketball": ()}


def _fixed_lines(rows, lines, h_col, a_col) -> list[dict]:
    totals = [r[h_col] + r[a_col] for r in rows if r[h_col] is not None and r[a_col] is not None]
    n = len(totals)
    out = []
    for line in lines:
        over = sum(t > line for t in totals)
        out.append({"line": line, "n": n, "over": over, "under": n - over,
                    "over_pct": _pct(over, n), "under_pct": _pct(n - over, n)})
    return out if n else []


def _da(r) -> list:
    """Devre arası oranları + parantez için maç öncesi karşılıkları (17 değer):
    [DA MS1, MSX, MS2, DA 2Y1, 2YX, 2Y2, DA çizgi, alt, üst,
     önce MS1, MSX, MS2, önce 2Y1, 2YX, 2Y2, önce alt, üst (aynı çizgi)]"""
    keys = r.keys()
    if "live_ms_1" not in keys:
        return [None] * 17
    line, u, o = balanced_line(r["live_ou_lines"])
    pre_h2 = unpack_scores(r["h2_pre"]) if "h2_pre" in keys else {}
    pu = po = None
    if line is not None:
        if r["ou_line"] == line:
            pu, po = r["ou_under"], r["ou_over"]
        else:
            v = unpack_lines(r["ou_lines"]).get(line) or {}
            pu, po = v.get("under"), v.get("over")
    return [r["live_ms_1"], r["live_ms_x"], r["live_ms_2"], r["h2_1"], r["h2_x"], r["h2_2"], line, u, o,
            r["ms_1"], r["ms_x"], r["ms_2"], pre_h2.get("1"), pre_h2.get("x"), pre_h2.get("2"), pu, po]


def _ou25(r) -> list:
    """Futbolda 2.5 Alt/Üst oranları: ana çizgi 2.5 ise oradan, değilse tüm çizgiler listesinden."""
    if r["ou_line"] == 2.5:
        return [r["ou_under"], r["ou_over"]]
    v = unpack_lines(r["ou_lines"]).get(2.5) if "ou_lines" in r.keys() else None
    return [v.get("under"), v.get("over")] if v else [None, None]


def closing_markets(conn, match_id: str) -> dict:
    """Bir maçın kapanış pazarları: {"ou": {2.5: {"under":..,"over":..}}, "score": {"1-0": 9.5}, ...}"""
    r = conn.execute("SELECT ou_lines, ht_ou_lines, score_odds, ht_score_odds FROM matches WHERE match_id=?",
                     (match_id,)).fetchone()
    if r is None:
        return {"ou": {}, "ht_ou": {}, "score": {}, "ht_score": {}}
    return {"ou": unpack_lines(r["ou_lines"]), "ht_ou": unpack_lines(r["ht_ou_lines"]),
            "score": unpack_scores(r["score_odds"]), "ht_score": unpack_scores(r["ht_score_odds"])}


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
    for col, val in (p.halftime or {}).items():
        if col in ("live_ms_1", "live_ms_x", "live_ms_2", "h2_1", "h2_x", "h2_2"):
            rng(col, val, p.tol)
    rng("ht_1", p.ht_1, p.ht_tol)
    rng("ht_x", p.ht_x, p.ht_tol)
    rng("ht_2", p.ht_2, p.ht_tol)
    rng("ou_under", p.ou_under, p.ou_tol)
    rng("ou_over", p.ou_over, p.ou_tol)
    if p.ou_line is not None:
        where.append("ABS(ou_line - ?) < 0.001")
        args.append(p.ou_line)
    if p.league:
        where.append("LOWER(league) LIKE ?")
        args.append(f"%{p.league.lower()}%")
    for col_h, col_a, val in (("ht_home", "ht_away", p.ht_score), ("ft_home", "ft_away", p.ft_score)):
        sc = _parse_score(val)
        if sc:
            where.append(f"{col_h}=? AND {col_a}=?")
            args.extend(sc)
    if p.team:
        where.append("(LOWER(home) LIKE ? OR LOWER(away) LIKE ? OR LOWER(league) LIKE ?)")
        args.extend([f"%{p.team.lower()}%"] * 3)
    if p.max_minutes_before is not None:
        where.append("closing_minutes_before <= ?")
        args.append(p.max_minutes_before)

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
            "match_id": r["match_id"],
            "ou25": _ou25(r) if p.sport == "football" else None,
            "htodds": [r["ht_1"], r["ht_x"], r["ht_2"]],
            "da": _da(r),
            "ht_h": r["ht_home"], "ht_a": r["ht_away"], "ft_h": r["ft_home"], "ft_a": r["ft_away"],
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
        "ou_lines": _fixed_lines(rows, FT_LINES[p.sport], "ft_home", "ft_away"),
        "ht_ou_lines": _fixed_lines(rows, HT_LINES[p.sport], "ht_home", "ht_away"),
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
        "last_update": q("SELECT MAX(updated_at) FROM matches"),
        "last_run": dict(last) if last else None,
    }


def upcoming(conn, sport: str, now_iso: str, limit: int = 500) -> list[dict]:
    """Bültende olan, henüz başlamamış ve oranı kayıtlı maçlar (panelde tıklanacak liste)."""
    rows = conn.execute(
        """SELECT match_id, league, kickoff_utc, home, away, ms_1, ms_x, ms_2,
                  ou_line, ou_under, ou_over, ht_1, ht_x, ht_2, ou_lines
           FROM matches WHERE sport=? AND status='SCHEDULED' AND kickoff_utc > ?
             AND ms_1 IS NOT NULL ORDER BY kickoff_utc, league LIMIT ?""",
        (sport, now_iso, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        local = from_iso(r["kickoff_utc"]).astimezone(TR_TZ)
        d["day"] = local.strftime("%d.%m.%Y")
        d["time"] = local.strftime("%H:%M")
        out.append(d)
    return out


def _implied(odds: list) -> list:
    """Oranların ima ettiği olasılıklar (iddaa payı çıkarılmış, normalize)."""
    inv = [1 / o if o else 0 for o in odds]
    s = sum(inv)
    return [round(100 * x / s, 1) if s and x else None for x in inv]


def plain_summary(res: dict) -> list[str]:
    """Sonucu düz Türkçe cümlelere çevirir."""
    p, n = res["params"], res["n"]
    basket = p["sport"] == "basketball"
    if n == 0:
        return ["Arşivde bu oranlara benzeyen bitmiş maç henüz yok.",
                "Arşiv yeni başladığı için bu normal; maçlar bittikçe sonuçlar burada birikecek. "
                "Aşağıdan daha geniş aramayı deneyebilirsiniz."]
    ms = res["ms"]
    out = [f"Arşivde bu oranlara benzeyen (±{p['tol']:.2f}) <b>{n}</b> bitmiş maç bulundu."]
    if basket:
        out.append(f"Ev sahibi <b>%{ms['1']['pct']}</b> kazandı, deplasman <b>%{ms['2']['pct']}</b> kazandı.")
    else:
        out.append(f"Ev sahibi <b>%{ms['1']['pct']}</b> kazandı, <b>%{ms['X']['pct']}</b> berabere bitti, "
                   f"deplasman <b>%{ms['2']['pct']}</b> kazandı.")
    keys = ("1", "2") if basket else ("1", "X", "2")
    odds = [p["ms_1"], p["ms_2"]] if basket else [p["ms_1"], p["ms_x"], p["ms_2"]]
    if all(odds):
        imp = _implied(odds)
        parts = [f"{k}: %{i}" for k, i in zip(keys, imp)]
        out.append("Karşılaştırma için, bu oranların ima ettiği olasılık → " + ", ".join(parts) + ".")
    ou = res["ou"]
    if res.get("ou_lines"):
        out.append("Gol çizgilerine göre Üst: " + " · ".join(
            f"<b>{x['line']}</b> %{x['over_pct']}" for x in res["ou_lines"]) + ".")
        if res.get("ht_ou_lines"):
            out.append("İlk yarı gol çizgilerine göre Üst: " + " · ".join(
                f"<b>{x['line']}</b> %{x['over_pct']}" for x in res["ht_ou_lines"]) + ".")
    elif ou["n"]:
        out.append(f"Maçların <b>%{ou['over_pct']}</b>'i Üst, <b>%{ou['under_pct']}</b>'i Alt bitti "
                   f"(her maç kendi çizgisine göre, {ou['n']} maç).")
    if res["top_ft_scores"]:
        t = res["top_ft_scores"][0]
        out.append(f"En sık maç sonu skoru <b>{t['value']}</b> (%{t['pct']}, {t['count']} maç).")
    if res["top_ht_scores"]:
        t = res["top_ht_scores"][0]
        out.append(f"İlk yarı en sık <b>{t['value']}</b> bitti (%{t['pct']}).")
    if res["htft_results"]:
        t = res["htft_results"][0]
        out.append(f"En sık İY/MS: <b>{t['value']}</b> (%{t['pct']}).")
    if res["warning"]:
        out.append("⚠ " + res["warning"])
    return out
