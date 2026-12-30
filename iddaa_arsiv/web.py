"""Basit web paneli (FastAPI). Çalıştır: python -m iddaa_arsiv serve"""
from __future__ import annotations

from html import escape

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

from . import db as dbm
from .query import QueryParams, archive_stats, similar

CSS = """
body{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:0;background:#f4f6f8;color:#1d2733}
header{background:#14532d;color:#fff;padding:12px 20px}header h1{margin:0;font-size:20px}
header small{opacity:.8}main{max-width:1150px;margin:0 auto;padding:16px}
form{background:#fff;padding:14px;border-radius:10px;display:grid;
grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px;align-items:end}
label{font-size:12px;color:#475569;display:flex;flex-direction:column;gap:3px}
input,select{padding:7px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px}
button{padding:9px;background:#15803d;color:#fff;border:0;border-radius:6px;font-weight:600;cursor:pointer}
.card{background:#fff;border-radius:10px;padding:14px;margin-top:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.warn{padding:12px;border-radius:8px;margin-top:14px;font-weight:600}
.warn.critical,.warn.none{background:#fee2e2;color:#991b1b}.warn.low{background:#fef3c7;color:#92400e}
.big{display:flex;gap:10px}.big div{flex:1;text-align:center;background:#f1f5f9;border-radius:8px;padding:10px}
.big b{display:block;font-size:22px}table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:left}th{color:#475569}
.bar{background:#bbf7d0;height:8px;border-radius:4px}.muted{color:#64748b;font-size:12px}
"""


def _v(x):
    return "" if x is None else escape(str(x))


def _num(x):
    return "-" if x is None else f"{x:.2f}"


def _dist_table(title, rows):
    if not rows:
        return f"<div class=card><h3>{title}</h3><p class=muted>Veri yok</p></div>"
    body = "".join(
        f"<tr><td>{escape(str(r['value']))}</td><td>{r['count']}</td><td>%{r['pct']}"
        f"<div class=bar style='width:{min(r['pct'], 100)}%'></div></td></tr>" for r in rows)
    return f"<div class=card><h3>{title}</h3><table><tr><th>Skor</th><th>Adet</th><th>Oran</th></tr>{body}</table></div>"


def _three(title, d, n):
    cells = "".join(f"<div>{k}<b>%{d[k]['pct']}</b><span class=muted>{d[k]['count']} maç</span></div>"
                    for k in ("1", "X", "2"))
    return f"<div class=card><h3>{title} <span class=muted>(n={n})</span></h3><div class=big>{cells}</div></div>"


def _ou(title, o):
    if not o["n"]:
        return f"<div class=card><h3>{title}</h3><p class=muted>Çizgi/skor verisi yok</p></div>"
    push = f"<div>İade<b>%{o['push_pct']}</b><span class=muted>{o['push']}</span></div>" if o["push"] else ""
    return (f"<div class=card><h3>{title} <span class=muted>(n={o['n']}, maçın kendi çizgisine göre)</span></h3>"
            f"<div class=big><div>Üst<b>%{o['over_pct']}</b><span class=muted>{o['over']}</span></div>"
            f"<div>Alt<b>%{o['under_pct']}</b><span class=muted>{o['under']}</span></div>{push}</div></div>")


def render(p: QueryParams, res: dict | None, stats: dict, error: str | None) -> str:
    sel = lambda v: " selected" if p.sport == v else ""  # noqa: E731
    form = f"""
<form method=get action="/">
 <label>Spor<select name=sport><option value=football{sel('football')}>Futbol</option>
   <option value=basketball{sel('basketball')}>Basketbol</option></select></label>
 <label>MS 1<input name=ms_1 inputmode=decimal value="{_v(p.ms_1)}" placeholder="1.85"></label>
 <label>MS X<input name=ms_x inputmode=decimal value="{_v(p.ms_x)}" placeholder="boş = filtre yok"></label>
 <label>MS 2<input name=ms_2 inputmode=decimal value="{_v(p.ms_2)}" placeholder="3.90"></label>
 <label>1-X-2 ±<input name=tol inputmode=decimal value="{_v(p.tol)}"></label>
 <label>Alt<input name=ou_under inputmode=decimal value="{_v(p.ou_under)}"></label>
 <label>Üst<input name=ou_over inputmode=decimal value="{_v(p.ou_over)}"></label>
 <label>Alt/Üst ±<input name=ou_tol inputmode=decimal value="{_v(p.ou_tol)}"></label>
 <label>Çizgi<input name=ou_line inputmode=decimal value="{_v(p.ou_line)}" placeholder="2.5"></label>
 <label>Lig içerir<input name=league value="{_v(p.league)}" placeholder="Süper Lig"></label>
 <button type=submit>Sorgula</button>
</form>"""
    lr = stats.get("last_run") or {}
    head = (f"<header><h1>İddaa Oran Arşivi</h1><small>Arşiv: {stats['football_finished']} futbol + "
            f"{stats['basketball_finished']} basketbol bitmiş maç (oranlı) · {stats['scheduled']} bekleyen · "
            f"son çekim: {escape(str(lr.get('finished_at') or '-'))} UTC</small></header>")
    out = [f"<!doctype html><html lang=tr><head><meta charset=utf-8>"
           f"<meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>İddaa Oran Arşivi</title><style>{CSS}</style></head><body>{head}<main>{form}"]
    if error:
        out.append(f"<div class='warn critical'>{escape(error)}</div>")
    if res:
        if res["warning"]:
            out.append(f"<div class='warn {res['level']}'>⚠ {escape(res['warning'])}</div>")
        out.append(f"<div class=card><b>Örneklem: {res['n']} bitmiş maç</b> "
                   f"<span class=muted>(İY skoru olan {res['n_with_ht']}) · oranlar iddaa kapanış "
                   f"(maç öncesi son) oranlarıdır</span></div>")
        if res["n"]:
            out.append("<div class=grid>" + _three("Maç Sonucu", res["ms"], res["n"])
                       + _three("İlk Yarı Sonucu", res["ht_ms"], res["n_with_ht"])
                       + _ou("MS Alt/Üst", res["ou"]) + _ou("İY Alt/Üst", res["ht_ou"]) + "</div>")
            out.append("<div class=grid>" + _dist_table("En sık MS skorları", res["top_ft_scores"])
                       + _dist_table("En sık İY skorları", res["top_ht_scores"])
                       + _dist_table("İY / MS sonuç", res["htft_results"])
                       + _dist_table("En sık İY / MS skor çifti", res["top_htft_scores"]) + "</div>")
            rows = "".join(
                f"<tr><td>{escape(m['date'])}</td><td>{escape(m['league'] or '')}</td>"
                f"<td>{escape(m['home'])} - {escape(m['away'])}</td>"
                f"<td>{_num(m['ms'][0])} / {_num(m['ms'][1])} / {_num(m['ms'][2])}</td>"
                f"<td>{_v(m['ou'][0])}: {_num(m['ou'][1])} / {_num(m['ou'][2])}</td>"
                f"<td>{escape(m['ht'] or '-')}</td><td><b>{escape(m['ft'])}</b></td></tr>"
                for m in res["matches"])
            out.append("<div class=card><h3>Eşleşen maçlar</h3><table><tr><th>Tarih (TR)</th><th>Lig</th>"
                       "<th>Maç</th><th>1 / X / 2</th><th>Alt/Üst</th><th>İY</th><th>MS</th></tr>"
                       f"{rows}</table></div>")
    out.append("<p class=muted>Veri kaynağı: iddaa.com herkese açık bülten ve sonuç servisleri. "
               "Geçmiş istatistik gelecekteki sonucu garanti etmez.</p></main></body></html>")
    return "".join(out)


def _float(v: str | None):
    if v is None or str(v).strip() == "":
        return None
    return float(str(v).replace(",", "."))


def create_app(settings) -> FastAPI:
    app = FastAPI(title="İddaa Oran Arşivi")

    def conn():
        return dbm.connect(settings.db_path)

    def build(sport, ms_1, ms_x, ms_2, tol, ou_under, ou_over, ou_tol, ou_line, league):
        return QueryParams(sport=sport if sport in ("football", "basketball") else "football",
                           ms_1=_float(ms_1), ms_x=_float(ms_x), ms_2=_float(ms_2),
                           tol=_float(tol) or 0.10, ou_under=_float(ou_under), ou_over=_float(ou_over),
                           ou_tol=_float(ou_tol) or 0.10, ou_line=_float(ou_line),
                           league=(league or "").strip() or None)

    @app.get("/", response_class=HTMLResponse)
    def index(sport: str = "football", ms_1: str | None = None, ms_x: str | None = None,
              ms_2: str | None = None, tol: str | None = "0.10", ou_under: str | None = None,
              ou_over: str | None = None, ou_tol: str | None = "0.10", ou_line: str | None = None,
              league: str | None = None):
        c = conn()
        try:
            stats = archive_stats(c)
            res, error = None, None
            try:
                p = build(sport, ms_1, ms_x, ms_2, tol, ou_under, ou_over, ou_tol, ou_line, league)
                if any(v is not None for v in (p.ms_1, p.ms_x, p.ms_2, p.ou_under, p.ou_over)):
                    res = similar(c, p, settings.min_sample_warn, settings.min_sample_critical)
            except ValueError:
                p, error = QueryParams(), "Oranları sayı olarak girin (ör. 1.85 veya 1,85)."
            return render(p, res, stats, error)
        finally:
            c.close()

    @app.get("/api/query")
    def api_query(sport: str = "football", ms_1: str | None = None, ms_x: str | None = None,
                  ms_2: str | None = None, tol: str | None = "0.10", ou_under: str | None = None,
                  ou_over: str | None = None, ou_tol: str | None = "0.10",
                  ou_line: str | None = None, league: str | None = Query(None)):
        c = conn()
        try:
            p = build(sport, ms_1, ms_x, ms_2, tol, ou_under, ou_over, ou_tol, ou_line, league)
            return similar(c, p, settings.min_sample_warn, settings.min_sample_critical)
        finally:
            c.close()

    @app.get("/api/health")
    def health():
        c = conn()
        try:
            return {"healthy": dbm.is_healthy(settings.db_path), **archive_stats(c)}
        finally:
            c.close()

    return app
