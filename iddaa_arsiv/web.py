"""Basit web paneli (FastAPI). Çalıştır: python -m iddaa_arsiv serve  (veya Sorgula.bat)

Akış:
  /                 -> bültendeki yaklaşan maçlar; maça tıkla
  /sorgu?mac=<id>   -> o maçın kapanış oranlarına benzer bitmiş maçların sonuçları
  /sorgu?oranlar=.. -> oranları elle yaz ("1.85 3.40 4.20")
"""
from __future__ import annotations

import re
from html import escape
from urllib.parse import urlencode

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

from . import db as dbm
from .models import TR_TZ, from_iso, to_iso, utcnow
from .query import QueryParams, archive_stats, closing_markets, plain_summary, similar, upcoming

CSS = """
*{box-sizing:border-box}body{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:0;background:#f1f5f9;color:#0f172a}
header{background:#14532d;color:#fff;padding:12px 16px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
header a{color:#fff;text-decoration:none}header h1{margin:0;font-size:19px}header small{opacity:.8;font-size:12px}
main{max-width:1000px;margin:0 auto;padding:12px}
.tabs{display:flex;gap:6px;margin:6px 0 10px}.tabs a{padding:8px 14px;border-radius:20px;background:#e2e8f0;
color:#0f172a;text-decoration:none;font-weight:600}.tabs a.on{background:#15803d;color:#fff}
.card{background:#fff;border-radius:12px;padding:14px;margin:10px 0;box-shadow:0 1px 2px #0001}
input,select{padding:10px;border:1px solid #cbd5e1;border-radius:8px;font-size:16px}
button,.btn{padding:10px 14px;background:#15803d;color:#fff;border:0;border-radius:8px;font-weight:600;
cursor:pointer;text-decoration:none;display:inline-block;font-size:15px}.btn.gray{background:#64748b}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.m{display:grid;grid-template-columns:52px 1fr auto;gap:8px;align-items:center;padding:10px 8px;
border-bottom:1px solid #e2e8f0;text-decoration:none;color:inherit}.m:hover{background:#f0fdf4}
.m .t{font-weight:700;color:#15803d}.m .lg{font-size:11px;color:#64748b}.m .o{font-variant-numeric:tabular-nums;
font-size:13px;white-space:nowrap;text-align:right}.m .o b{display:inline-block;min-width:40px;text-align:center;
background:#f1f5f9;border-radius:5px;padding:2px 4px;margin-left:2px}
.day{font-weight:700;margin:14px 4px 4px;color:#334155}
.sum p{font-size:17px;line-height:1.5;margin:6px 0}
.warn{background:#fef3c7;color:#92400e;padding:10px;border-radius:8px;font-weight:600}
.warn.red{background:#fee2e2;color:#991b1b}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}
.big{display:flex;gap:8px}.big div{flex:1;text-align:center;background:#f1f5f9;border-radius:8px;padding:8px}
.big b{display:block;font-size:22px}table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:5px;border-bottom:1px solid #e2e8f0;text-align:left}th{color:#475569}
.bar{background:#bbf7d0;height:7px;border-radius:4px}.muted{color:#64748b;font-size:12px}
details summary{cursor:pointer;font-weight:600;color:#334155}h3{margin:4px 0 8px;font-size:15px}
.chips{display:flex;flex-wrap:wrap;gap:5px}.chip{background:#f1f5f9;border-radius:6px;padding:4px 7px;
font-size:13px;font-variant-numeric:tabular-nums}.chip b{margin-left:4px}
.odds h4{margin:10px 0 4px;font-size:13px;color:#334155}.odds table{max-width:340px}
@media(max-width:520px){.m{grid-template-columns:46px 1fr}.m .o{grid-column:2;text-align:left}
.m .o b{margin:0 3px 0 0}}
"""


def _num(x):
    return "-" if x is None else f"{x:.2f}"


def _page(body: str, stats: dict) -> str:
    when = "-"
    try:
        when = from_iso(stats["last_update"]).astimezone(TR_TZ).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, KeyError):
        pass
    return (f"<!doctype html><html lang=tr><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'><title>İddaa Oran Arşivi</title>"
            f"<style>{CSS}</style></head><body><header><a href='/'><h1>İddaa Oran Arşivi</h1></a>"
            f"<small>Arşivde sonucu belli {stats['football_finished']} futbol + {stats['basketball_finished']} "
            f"basketbol maçı · son güncelleme {escape(when)}</small></header><main>{body}"
            f"<p class=muted>Veri: iddaa.com bülteni ve sonuç servisi. Geçmiş istatistik gelecekteki sonucu "
            f"garanti etmez.</p></main></body></html>")


def _tabs(sport: str, base: str = "/") -> str:
    on = lambda s: " class=on" if s == sport else ""  # noqa: E731
    return (f"<div class=tabs><a href='{base}?sport=football'{on('football')}>⚽ Futbol</a>"
            f"<a href='{base}?sport=basketball'{on('basketball')}>🏀 Basketbol</a></div>")


def _manual_form(sport: str, value: str = "") -> str:
    hint = "1.85 3.40 4.20" if sport == "football" else "1.45 2.70"
    label = "1 X 2 oranlarını" if sport == "football" else "1 ve 2 oranlarını"
    return (f"<div class=card><form action='/sorgu' class=row><input type=hidden name=sport value={sport}>"
            f"<input name=oranlar value='{escape(value)}' placeholder='{hint}' style='flex:1;min-width:170px'>"
            f"<button>Geçmişe bak</button></form>"
            f"<div class=muted style='margin-top:6px'>Bültende olmayan bir maç için {label} boşlukla yazın.</div></div>")


def _dist(title, rows, odds: dict | None = None):
    if not rows:
        return ""
    head = "<th>iddaa oranı</th>" if odds else ""
    body = "".join(f"<tr><td>{escape(str(r['value']))}</td><td>{r['count']}</td><td>%{r['pct']}"
                   f"<div class=bar style='width:{min(r['pct'], 100)}%'></div></td>"
                   + (f"<td>{_num(odds.get(r['value']))}</td>" if odds else "") + "</tr>" for r in rows)
    return (f"<div class=card><h3>{title}</h3><table><tr><th>Skor</th><th>Adet</th><th>Gerçekleşme</th>"
            f"{head}</tr>{body}</table></div>")


def _lines(title, rows):
    if not rows:
        return ""
    body = "".join(f"<tr><td>{r['line']}</td><td>%{r['under_pct']} <span class=muted>({r['under']})</span></td>"
                   f"<td>%{r['over_pct']} <span class=muted>({r['over']})</span></td></tr>" for r in rows)
    return (f"<div class=card><h3>{title} <span class=muted>({rows[0]['n']} maç)</span></h3><table>"
            f"<tr><th>Çizgi</th><th>Alt bitti</th><th>Üst bitti</th></tr>{body}</table></div>")


def _odds_card(r, cm: dict, basket: bool) -> str:
    """Maçın iddaa'daki maç öncesi son oranları (kapanış)."""
    def trio(a, b, c):
        vals = [("1", a), ("2", c)] if basket else [("1", a), ("X", b), ("2", c)]
        if all(v is None for _, v in vals):
            return "<span class=muted>yok</span>"
        return "<div class=chips>" + "".join(f"<span class=chip>{k}<b>{_num(v)}</b></span>" for k, v in vals) + "</div>"

    def ou_table(d: dict, fallback):
        if not d and fallback[0] is not None:
            d = {fallback[0]: {"under": fallback[1], "over": fallback[2]}}
        if not d:
            return "<span class=muted>yok</span>"
        rows = "".join(f"<tr><td>{line:g}</td><td>{_num(v.get('under'))}</td><td>{_num(v.get('over'))}</td></tr>"
                       for line, v in sorted(d.items()))
        return f"<table><tr><th>Çizgi</th><th>Alt</th><th>Üst</th></tr>{rows}</table>"

    def scores(d: dict):
        if not d:
            return ("<span class=muted>Skor oranları maçın başlamasına 2,5 saat kala iddaa'dan "
                    "çekilir; henüz alınmadı.</span>")
        items = sorted(d.items(), key=lambda kv: kv[1])
        return "<div class=chips>" + "".join(f"<span class=chip>{escape(k)}<b>{_num(v)}</b></span>"
                                             for k, v in items) + "</div>"

    when = ""
    if r["closing_captured_at"]:
        mins = r["closing_minutes_before"]
        when = (f" <span class=muted>(maçtan {mins:.0f} dk önce alınan son oranlar)</span>"
                if mins is not None else "")
    parts = [f"<h3>iddaa maç öncesi oranlar{when}</h3>",
             "<h4>Maç Sonucu</h4>", trio(r["ms_1"], r["ms_x"], r["ms_2"]),
             "<h4>İlk Yarı Sonucu</h4>", trio(r["ht_1"], r["ht_x"], r["ht_2"]),
             f"<h4>{'Toplam Sayı ' if basket else ''}Alt/Üst</h4>",
             ou_table(cm["ou"], (r["ou_line"], r["ou_under"], r["ou_over"])),
             f"<h4>İlk Yarı {'Toplam Sayı ' if basket else ''}Alt/Üst</h4>",
             ou_table(cm["ht_ou"], (r["ht_ou_line"], r["ht_under"], r["ht_over"]))]
    if not basket:
        parts += ["<h4>Maç Skoru</h4>", scores(cm["score"]), "<h4>İlk Yarı Skoru</h4>", scores(cm["ht_score"])]
    return "<details class='card odds' open><summary>Maç öncesi oranlar</summary>" + "".join(parts) + "</details>"


def _three(title, d, n, basket):
    keys = ("1", "2") if basket else ("1", "X", "2")
    cells = "".join(f"<div>{k}<b>%{d[k]['pct']}</b><span class=muted>{d[k]['count']}</span></div>" for k in keys)
    return f"<div class=card><h3>{title} <span class=muted>({n} maç)</span></h3><div class=big>{cells}</div></div>"


def _ou(title, o):
    if not o["n"]:
        return ""
    return (f"<div class=card><h3>{title} <span class=muted>({o['n']} maç)</span></h3><div class=big>"
            f"<div>Üst<b>%{o['over_pct']}</b></div><div>Alt<b>%{o['under_pct']}</b></div></div></div>")


def parse_odds_text(text: str) -> list[float]:
    return [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", text or "")]


def create_app(settings) -> FastAPI:
    app = FastAPI(title="İddaa Oran Arşivi")

    def conn():
        return dbm.connect(settings.db_path)

    @app.get("/", response_class=HTMLResponse)
    def index(sport: str = "football"):
        sport = sport if sport in ("football", "basketball") else "football"
        c = conn()
        try:
            stats = archive_stats(c)
            matches = upcoming(c, sport, to_iso(utcnow()))
        finally:
            c.close()
        out = [_tabs(sport), _manual_form(sport)]
        out.append("<div class=card><input id=q placeholder='Takım veya lig ara…' style='width:100%' "
                   "oninput=\"var v=this.value.toLocaleLowerCase('tr');document.querySelectorAll('.m')"
                   ".forEach(function(e){e.style.display=e.dataset.s.indexOf(v)>-1?'':'none'})\">"
                   "<div class=muted style='margin-top:6px'>Bir maça dokunun: o maçın oranlarına benzer geçmiş "
                   "maçların nasıl bittiğini gösterir.</div>")
        if not matches:
            out.append("<p>Bültende kayıtlı yaklaşan maç yok. Arşiv güncellenince burada görünecek.</p>")
        day = None
        for m in matches:
            if m["day"] != day:
                day = m["day"]
                out.append(f"<div class=day>{day}</div>")
            o = [m["ms_1"], m["ms_2"]] if sport == "basketball" else [m["ms_1"], m["ms_x"], m["ms_2"]]
            odds = "".join(f"<b>{_num(x)}</b>" for x in o)
            search = escape(f"{m['home']} {m['away']} {m['league']}".lower())
            out.append(f"<a class=m href='/sorgu?{urlencode({'mac': m['match_id']})}' data-s=\"{search}\">"
                       f"<span class=t>{m['time']}</span><span>{escape(m['home'])} – {escape(m['away'])}"
                       f"<div class=lg>{escape(m['league'] or '')}</div></span><span class=o>{odds}</span></a>")
        out.append("</div>")
        return _page("".join(out), stats)

    @app.get("/sorgu", response_class=HTMLResponse)
    def sorgu(sport: str = "football", mac: str | None = None, oranlar: str | None = None,
              tol: float = 0.10, ou: int = 0, ht: int = 0):
        sport = sport if sport in ("football", "basketball") else "football"
        tol = min(max(tol, 0.01), 1.0)
        c = conn()
        try:
            stats = archive_stats(c)
            title, err, odds_card, cm = "", None, "", None
            p = QueryParams(sport=sport, tol=tol)
            if mac:
                r = c.execute("SELECT * FROM matches WHERE match_id=?", (mac,)).fetchone()
                if r is None or r["ms_1"] is None:
                    err = "Bu maçın oranı arşivde yok."
                else:
                    sport = r["sport"]
                    p = QueryParams(sport=sport, ms_1=r["ms_1"], ms_x=r["ms_x"], ms_2=r["ms_2"], tol=tol)
                    if ou and r["ou_line"] is not None:
                        p.ou_line, p.ou_under, p.ou_over = r["ou_line"], r["ou_under"], r["ou_over"]
                    if ht and r["ht_1"] is not None:
                        p.ht_1, p.ht_x, p.ht_2 = r["ht_1"], r["ht_x"], r["ht_2"]
                    cm = closing_markets(c, mac)
                    odds_card = _odds_card(r, cm, sport == "basketball")
                    title = (f"<b>{escape(r['home'])} – {escape(r['away'])}</b> "
                             f"<span class=muted>{escape(r['league'] or '')}</span>")
            else:
                nums = parse_odds_text(oranlar or "")
                need = 2 if sport == "basketball" else 3
                if len(nums) < need:
                    err = (f"{'1 ve 2' if need == 2 else '1, X ve 2'} oranlarını boşlukla yazın "
                           f"(ör. {'1.45 2.70' if need == 2 else '1.85 3.40 4.20'}).")
                elif sport == "basketball":
                    p.ms_1, p.ms_2 = nums[0], nums[1]
                else:
                    p.ms_1, p.ms_x, p.ms_2 = nums[0], nums[1], nums[2]
            if err:
                return _page(_tabs(sport) + f"<div class='warn red'>{escape(err)}</div>"
                             + _manual_form(sport, oranlar or ""), stats)
            res = similar(c, p, settings.min_sample_warn, settings.min_sample_critical)
        finally:
            c.close()

        basket = sport == "basketball"
        odds_txt = " / ".join(_num(x) for x in ([p.ms_1, p.ms_2] if basket else [p.ms_1, p.ms_x, p.ms_2]))
        if p.ou_line is not None:
            odds_txt += f" · {p.ou_line} Alt {_num(p.ou_under)} Üst {_num(p.ou_over)}"
        if p.ht_1 is not None:
            odds_txt += f" · İY {_num(p.ht_1)} / {_num(p.ht_x)} / {_num(p.ht_2)}"
        base = {"sport": sport, **({"mac": mac} if mac else {"oranlar": oranlar or ""})}

        def link(label, cls="", **kw):
            q = {**base, "tol": tol, "ou": ou, "ht": ht, **kw}
            return f"<a class='btn {cls}' href='/sorgu?{urlencode(q)}'>{label}</a>"

        out = [f"<div class=row style='margin:8px 0'><a class='btn gray' href='/?sport={sport}'>← Maçlar</a></div>"]
        out.append(f"<div class=card>{title}<div style='margin-top:4px'>Aranan oranlar: <b>{odds_txt}</b>"
                   f"</div></div>{odds_card}")
        cls = "warn red" if res["level"] in ("none", "critical") else "warn"
        sentences = plain_summary(res)
        body = "".join(f"<p>{s}</p>" if not s.startswith("⚠") else f"<p class='{cls}'>{escape(s)}</p>"
                       for s in sentences)
        out.append(f"<div class='card sum'>{body}</div>")
        btns = []
        if tol < 0.2:
            btns.append(link("Daha geniş ara (±0.20)", tol=0.20))
        if tol > 0.05:
            btns.append(link("Daha dar ara (±0.05)", "gray", tol=0.05))
        if mac and not basket:
            btns.append(link("Alt/Üst oranını da eşleştir", "gray", ou=1) if not ou
                        else link("Alt/Üst eşleştirmeyi kaldır", "gray", ou=0))
        if mac:
            btns.append(link("İY oranlarını da eşleştir", "gray", ht=1) if not ht
                        else link("İY eşleştirmeyi kaldır", "gray", ht=0))
        out.append("<div class=row>" + "".join(btns) + "</div>")
        if res["n"]:
            out.append("<details class=card><summary>Ayrıntılı tablolar</summary><div class=grid>"
                       + _three("Maç Sonucu", res["ms"], res["n"], basket)
                       + _three("İlk Yarı", res["ht_ms"], res["n_with_ht"], False)
                       + _ou("MS Alt/Üst (maçın kendi çizgisi)", res["ou"])
                       + _ou("İY Alt/Üst (maçın kendi çizgisi)", res["ht_ou"]) + "</div><div class=grid>"
                       + _lines("Gol çizgilerine göre Alt/Üst", res.get("ou_lines"))
                       + _lines("İlk yarı gol çizgilerine göre", res.get("ht_ou_lines"))
                       + _dist("En sık MS skorları", res["top_ft_scores"], cm["score"] if cm else None)
                       + _dist("En sık İY skorları", res["top_ht_scores"], cm["ht_score"] if cm else None)
                       + _dist("İY / MS", res["htft_results"])
                       + _dist("İY / MS skor çifti", res["top_htft_scores"]) + "</div>")
            rows = "".join(
                f"<tr><td>{escape(m['date'])}</td><td>{escape(m['home'])} – {escape(m['away'])}"
                f"<div class=muted>{escape(m['league'] or '')}</div></td>"
                f"<td>{' / '.join(_num(x) for x in (m['ms'][::2] if basket else m['ms']))}</td>"
                f"<td>{escape(m['ht'] or '-')}</td><td><b>{escape(m['ft'])}</b></td></tr>" for m in res["matches"])
            out.append("<div class=card><h3>Benzer maçlar</h3><table><tr><th>Tarih</th><th>Maç</th>"
                       f"<th>Oranlar</th><th>İY</th><th>MS</th></tr>{rows}</table></div></details>")
        return _page("".join(out), stats)

    @app.get("/api/query")
    def api_query(sport: str = "football", ms_1: float | None = None, ms_x: float | None = None,
                  ms_2: float | None = None, tol: float = 0.10, ou_under: float | None = None,
                  ou_over: float | None = None, ou_tol: float = 0.10, ou_line: float | None = None,
                  league: str | None = Query(None)):
        c = conn()
        try:
            p = QueryParams(sport=sport, ms_1=ms_1, ms_x=ms_x, ms_2=ms_2, tol=tol, ou_under=ou_under,
                            ou_over=ou_over, ou_tol=ou_tol, ou_line=ou_line, league=league)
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
