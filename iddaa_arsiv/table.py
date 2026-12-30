"""Ana sayfa: yan yana oran tablosu + başlığın hemen altında sütun sütun arama satırı.

Futbol    : Tarih | Maç | MS1 | X | MS2 | 2.5 Alt | 2.5 Üst | İY | İY1 | İYX | İY2 | MS
Basketbol : Tarih | Maç | MS1 | MS2 | Çizgi | Alt | Üst | İY | İY1 | İYX | İY2 | MS
"""
from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from .models import to_iso, unpack_lines, utcnow
from .query import QueryParams, _ou25, similar, upcoming

TOLS = (0.02, 0.05, 0.10, 0.15, 0.20)

TABLE_CSS = """
.wrap{overflow-x:auto;background:#fff;border-radius:12px;box-shadow:0 1px 2px #0001}
table.ot{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums;min-width:860px}
.ot th{background:#14532d;color:#fff;padding:7px 4px;font-weight:600;position:sticky;top:0;text-align:center}
.ot th.l,.ot td.l{text-align:left}.ot td{padding:6px 4px;border-bottom:1px solid #e2e8f0;text-align:center}
.ot tr.f td{background:#ecfdf5;padding:4px 2px;border-bottom:2px solid #15803d}
.ot tr.f input{width:100%;min-width:44px;padding:6px 3px;font-size:13px;text-align:center;border-radius:6px}
.ot tr.f input.l{text-align:left;min-width:120px}
.ot .grp{border-left:2px solid #cbd5e1}.ot td.win{background:#bbf7d0;font-weight:700;color:#14532d}
.ot td.sc{font-weight:700}.ot tr.up{cursor:pointer}.ot tr.up:hover td{background:#f0fdf4}
.ot tr.pick td{background:#fef9c3}.ot tr.sec td{background:#f1f5f9;font-weight:700;text-align:left;color:#334155}
.ot .tm{font-size:11px;color:#64748b}.ot td.mt{min-width:170px}
.ctl{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
.ctl select{padding:8px}.sumrow td{background:#fff;text-align:left!important;padding:10px!important}
.pill{display:inline-block;background:#f1f5f9;border-radius:14px;padding:3px 9px;margin:2px 3px 2px 0}
.pill b{color:#14532d}.ot th.da{background:#7c2d12}.ot .pre{color:#64748b;font-size:11px}
"""


def _f(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def _n(x):
    return "" if x is None else f"{x:.2f}"


def _res(h, a):
    if h is None or a is None:
        return None
    return "1" if h > a else ("2" if h < a else "X")


def _within(val, target, tol):
    return target is None or (val is not None and abs(val - target) <= tol + 1e-9)


def render_table(conn, settings, q: dict) -> str:
    sport = q.get("sport") if q.get("sport") in ("football", "basketball") else "football"
    basket = sport == "basketball"
    tol = _f(q.get("tol")) or 0.05
    v = {k: _f(q.get(k)) for k in ("ms_1", "ms_x", "ms_2", "alt", "ust", "cizgi", "ht_1", "ht_x", "ht_2")}
    # Devre arası canlı oranlar (kutu adı -> sütun)
    DA = ([("da1", "D.A. 1", "live_ms_1"), ("da2", "D.A. 2", "live_ms_2"), ("dl", "D.A. Çizgi", None),
           ("du", "D.A. Alt", None), ("do", "D.A. Üst", None)] if basket else
          [("da1", "D.A. MS 1", "live_ms_1"), ("dax", "D.A. X", "live_ms_x"), ("da2", "D.A. MS 2", "live_ms_2"),
           ("h1", "2Y 1", "h2_1"), ("hx", "2Y X", "h2_x"), ("h2", "2Y 2", "h2_2"),
           ("dl", "D.A. Çizgi", None), ("du", "D.A. Alt", None), ("do", "D.A. Üst", None)])
    PRE_IDX = {"da1": 9, "dax": 10, "da2": 11, "h1": 12, "hx": 13, "h2": 14, "du": 15, "do": 16}
    DA_IDX = ({"da1": 0, "da2": 2, "dl": 6, "du": 7, "do": 8} if basket else
              {"da1": 0, "dax": 1, "da2": 2, "h1": 3, "hx": 4, "h2": 5, "dl": 6, "du": 7, "do": 8})
    dv = {k: _f(q.get(k)) for k, _, _ in DA}
    da_grp = {"da1", "h1", "dl"}
    iy, ms, takim = (q.get("iy") or "").strip(), (q.get("ms") or "").strip(), (q.get("takim") or "").strip()
    pick = q.get("pick")
    has_filter = any(x is not None for x in v.values()) or any(x is not None for x in dv.values()) \
        or iy or ms or takim

    # ---------- başlık + arama satırı ----------
    odds_cols = (["ms_1", "ms_2", "cizgi", "alt", "ust"] if basket else ["ms_1", "ms_x", "ms_2", "alt", "ust"])
    head_odds = (["MS 1", "MS 2", "Çizgi", "Alt", "Üst"] if basket else ["MS 1", "X", "MS 2", "2.5 Alt", "2.5 Üst"])
    grp_first = {"alt", "ht_1"} | ({"cizgi"} if basket else set())

    def th(label, key=""):
        cls = " class=grp" if key in grp_first or key in ("iy",) else ""
        return f"<th{cls}>{label}</th>"

    head = ("<tr><th class=l>Tarih</th><th class=l>Maç</th>"
            + "".join(th(h, k) for h, k in zip(head_odds, odds_cols))
            + th("İY", "iy") + th("İY 1", "ht_1") + th("İY X") + th("İY 2")
            + "".join(f"<th class='{'grp ' if k in da_grp else ''}da'>{lbl}</th>" for k, lbl, _ in DA)
            + th("MS") + "</tr>")

    def inp(name, ph="", cls=""):
        val = q.get(name) or ""
        c = f" class={cls}" if cls else ""
        return (f"<input form=f name={name} value='{escape(str(val))}' placeholder='{ph}' "
                f"inputmode={'text' if name in ('iy', 'ms', 'takim') else 'decimal'}{c}>")

    def ftd(inner, key=""):
        cls = " class=grp" if key in grp_first or key == "iy" else ""
        return f"<td{cls}>{inner}</td>"

    filt = ("<tr class=f><td class=l><span class=tm>ara ↓</span></td>"
            f"<td class=l>{inp('takim', 'takım / lig', 'l')}</td>"
            + "".join(ftd(inp(k), k) for k in odds_cols)
            + ftd(inp("iy", "1-0"), "iy") + ftd(inp("ht_1"), "ht_1") + ftd(inp("ht_x")) + ftd(inp("ht_2"))
            + "".join(f"<td{' class=grp' if k in da_grp else ''}>{inp(k)}</td>" for k, _, _ in DA)
            + ftd(inp("ms", "2-1")) + "</tr>")
    ncols = 12 + len(DA)

    tol_opts = "".join(f"<option value={t}{' selected' if abs(t - tol) < 1e-9 else ''}>±{t:.2f}</option>"
                       for t in TOLS)
    controls = (f"<form id=f class=ctl action='/' method=get><input type=hidden name=sport value={sport}>"
                f"<label>Tolerans <select name=tol onchange='this.form.submit()'>{tol_opts}</select></label>"
                f"<button>Ara</button><a class='btn gray' href='/?sport={sport}'>Temizle</a>"
                "<span class=muted>Başlığın altındaki kutulara istediğiniz oranları yazın (boş = filtre yok), "
                "Enter'a basın. Bülten maçına tıklayınca o maçın oranları kutulara gelir.</span></form>")

    rows = []

    # ---------- satırlar ----------
    def odds_cells(ms3, ou, ht3):
        if basket:
            cells = [ms3[0], ms3[2], None, ou[1], ou[2]]
            out = [f"<td>{_n(cells[0])}</td>", f"<td>{_n(cells[1])}</td>",
                   f"<td class=grp>{'' if ou[0] is None else f'{ou[0]:g}'}</td>",
                   f"<td>{_n(ou[1])}</td>", f"<td>{_n(ou[2])}</td>"]
        else:
            out = [f"<td>{_n(ms3[0])}</td>", f"<td>{_n(ms3[1])}</td>", f"<td>{_n(ms3[2])}</td>",
                   f"<td class=grp>{_n(ou[1])}</td>", f"<td>{_n(ou[2])}</td>"]
        return out, [f"<td class=grp>{_n(ht3[0])}</td>", f"<td>{_n(ht3[1])}</td>", f"<td>{_n(ht3[2])}</td>"]

    def pick_link(m, ou, ht3):
        params = {"sport": sport, "tol": tol, "pick": m["match_id"], "ms_1": m["ms_1"], "ms_2": m["ms_2"]}
        if not basket:
            params["ms_x"] = m["ms_x"]
        return "/?" + urlencode({k: x for k, x in params.items() if x is not None})

    ups = upcoming(conn, sport, to_iso(utcnow()))
    if has_filter:  # bültende bu oranlara benzeyenler
        def match_up(m):
            ou = _up_ou(m, basket)
            return all([_within(m["ms_1"], v["ms_1"], tol), _within(m["ms_x"], v["ms_x"], tol),
                        _within(m["ms_2"], v["ms_2"], tol), _within(ou[1], v["alt"], tol),
                        _within(ou[2], v["ust"], tol), _within(m["ht_1"], v["ht_1"], tol),
                        _within(m["ht_x"], v["ht_x"], tol), _within(m["ht_2"], v["ht_2"], tol),
                        v["cizgi"] is None or ou[0] == v["cizgi"],
                        not takim or takim.lower() in f"{m['home']} {m['away']} {m['league']}".lower()])
        ups = [m for m in ups if match_up(m) or m["match_id"] == pick]

    # ---------- özet (arama varsa) ----------
    res = None
    if has_filter:
        p = QueryParams(sport=sport, ms_1=v["ms_1"], ms_x=v["ms_x"], ms_2=v["ms_2"], tol=tol,
                        ht_1=v["ht_1"], ht_x=v["ht_x"], ht_2=v["ht_2"], ht_tol=tol,
                        halftime={col: dv[k] for k, _, col in DA if col and dv[k] is not None},
                        ou_under=v["alt"], ou_over=v["ust"], ou_tol=tol,
                        ou_line=(2.5 if (v["alt"] or v["ust"]) and not basket else v["cizgi"]),
                        ht_score=iy or None, ft_score=ms or None, team=takim or None, limit_matches=400)
        res = similar(conn, p, settings.min_sample_warn, settings.min_sample_critical)
        rows.append(f"<tr class=sumrow><td colspan={ncols}>{_summary(res, basket)}</td></tr>")
    else:
        res = similar(conn, QueryParams(sport=sport, limit_matches=150), settings.min_sample_warn,
                      settings.min_sample_critical)

    if ups:
        title = "Bültende bu oranlara benzeyen maçlar" if has_filter else "Bülten — yaklaşan maçlar"
        rows.append(f"<tr class=sec><td colspan={ncols}>{title} ({len(ups)})</td></tr>")
        for m in ups:
            ou = _up_ou(m, basket)
            a, b = odds_cells([m["ms_1"], m["ms_x"], m["ms_2"]], ou, [m["ht_1"], m["ht_x"], m["ht_2"]])
            cls = "up pick" if m["match_id"] == pick else "up"
            rows.append(
                f"<tr class='{cls}' onclick=\"location.href='{pick_link(m, ou, None)}'\">"
                f"<td class=l>{m['day'][:5]} {m['time']}</td>"
                f"<td class='l mt'>{escape(m['home'])} – {escape(m['away'])}"
                f"<div class=tm>{escape(m['league'] or '')} · <a href='/sorgu?{urlencode({'mac': m['match_id']})}' "
                f"onclick='event.stopPropagation()'>tüm oranlar</a></div></td>"
                + "".join(a) + "<td class=grp>–</td>" + "".join(b)
                + "".join(f"<td{' class=grp' if k in da_grp else ''}>–</td>" for k, _, _ in DA) + "<td>–</td></tr>")

    fin = res["matches"] if res else []
    title = "Arşivde bu oranlara benzeyen bitmiş maçlar" if has_filter else "Son biten maçlar"
    rows.append(f"<tr class=sec><td colspan={ncols}>{title} ({res['n'] if res else 0}"
                f"{', ilk ' + str(len(fin)) + ' gösteriliyor' if res and res['n'] > len(fin) else ''})</td></tr>")
    if not fin:
        rows.append(f"<tr><td colspan={ncols} class=l>Arşivde henüz bitmiş maç yok. Maçlar bittikçe skorlarıyla "
                    "birlikte burada birikecek.</td></tr>")
    for m in fin:
        r_ft, r_ht = _res(m["ft_h"], m["ft_a"]), _res(m["ht_h"], m["ht_a"])
        ou = [m["ou"][0], m["ou"][1], m["ou"][2]] if basket else [2.5, *(m["ou25"] or [None, None])]
        tot = (m["ft_h"] or 0) + (m["ft_a"] or 0)
        ou_win = None if ou[0] is None else ("ust" if tot > ou[0] else ("alt" if tot < ou[0] else None))
        a, b = odds_cells(m["ms"], ou, m["htodds"])
        # gerçekleşen sonucun oranını yeşil yak
        idx = {"1": 0, "X": 1, "2": 2}
        if r_ft in idx and not (basket and r_ft == "X"):
            k = idx[r_ft] if not basket else (0 if r_ft == "1" else 1)
            a[k] = a[k].replace("<td", "<td class=win", 1).replace("class=win class=grp", "class='win grp'")
        if ou_win:
            k = 3 if ou_win == "alt" else 4
            a[k] = a[k].replace("<td class=grp>", "<td class='win grp'>").replace("<td>", "<td class=win>")
        if r_ht in idx:
            k = idx[r_ht]
            b[k] = b[k].replace("<td class=grp>", "<td class='win grp'>").replace("<td>", "<td class=win>")
        # devre arası oranları: çizgi/alt/üst kutuları burada süzülür (sıkıştırılmış alandan)
        da = m["da"]
        if not all(dv[k] is None or (da[DA_IDX[k]] is not None and
                                     (abs(da[DA_IDX[k]] - dv[k]) <= tol + 1e-9 if k != "dl" else da[6] == dv[k]))
                   for k in ("dl", "du", "do") if k in dv):
            continue
        h2 = None if m["ht_h"] is None else _res(m["ft_h"] - m["ht_h"], m["ft_a"] - m["ht_a"])
        t2 = tot  # D.A. Alt/Üst iddaa'da maç toplamıdır (devre skoruna göre yenilenmiş çizgi)
        wins = {"da1": r_ft == "1", "dax": r_ft == "X", "da2": r_ft == "2",
                "h1": h2 == "1", "hx": h2 == "X", "h2": h2 == "2",
                "du": t2 is not None and da[6] is not None and t2 < da[6],
                "do": t2 is not None and da[6] is not None and t2 > da[6]}
        def dcell(k):
            if k == "dl":
                if da[6] is None:
                    return ""
                need = None if basket or m["ht_h"] is None else da[6] - m["ht_h"] - m["ht_a"]
                return f"{da[6]:g}" + (f"<div class=tm>2Y {need:g}</div>" if need and need > 0 else "")
            v, pv = da[DA_IDX[k]], da[PRE_IDX[k]]
            return _n(v) + (f" <span class=pre>({_n(pv)})</span>" if pv is not None else "")
        dcells = "".join(
            f"<td class='{' '.join(x for x in ('grp' if k in da_grp else '', 'win' if wins.get(k) else '') if x)}'>"
            f"{dcell(k)}</td>" for k, _, _ in DA)
        rows.append(
            f"<tr><td class=l>{escape(m['date'][:5])} {escape(m['date'][-5:])}<div class=tm>{escape(m['date'][6:10])}"
            f"</div></td><td class='l mt'>{escape(m['home'])} – {escape(m['away'])}"
            f"<div class=tm>{escape(m['league'] or '')}</div></td>" + "".join(a)
            + f"<td class='grp sc'>{escape(m['ht'] or '–')}</td>" + "".join(b) + dcells
            + f"<td class=sc>{escape(m['ft'])}</td></tr>")

    tabs = (f"<div class=tabs><a href='/?sport=football'{' class=on' if not basket else ''}>⚽ Futbol</a>"
            f"<a href='/?sport=basketball'{' class=on' if basket else ''}>🏀 Basketbol</a></div>")
    return (f"<style>{TABLE_CSS}</style>{tabs}{controls}<div class=wrap><table class=ot><thead>{head}</thead>"
            f"<tbody>{filt}{''.join(rows)}</tbody></table></div>")


def _up_ou(m, basket):
    if basket:
        return [m["ou_line"], m["ou_under"], m["ou_over"]]
    if m["ou_line"] == 2.5:
        return [2.5, m["ou_under"], m["ou_over"]]
    x = unpack_lines(m.get("ou_lines")).get(2.5) or {}
    return [2.5, x.get("under"), x.get("over")]


def _summary(res, basket) -> str:
    n = res["n"]
    if n == 0:
        return ("<b>Arşivde bu oranlara benzeyen bitmiş maç yok.</b> Toleransı artırmayı veya bazı kutuları "
                "boşaltmayı deneyin. Arşiv büyüdükçe sonuçlar artacak.")
    pill = lambda k, v: f"<span class=pill>{k} <b>%{v}</b></span>"  # noqa: E731
    ms = res["ms"]
    parts = [f"<b>{n} bitmiş maç</b> &nbsp;"]
    parts.append("MS: " + pill("1", ms["1"]["pct"]) + ("" if basket else pill("X", ms["X"]["pct"]))
                 + pill("2", ms["2"]["pct"]))
    if not basket and res.get("ou_lines"):
        l25 = next((x for x in res["ou_lines"] if x["line"] == 2.5), None)
        if l25:
            parts.append(" &nbsp;2.5: " + pill("Alt", l25["under_pct"]) + pill("Üst", l25["over_pct"]))
    elif res["ou"]["n"]:
        parts.append(" &nbsp;Alt/Üst: " + pill("Alt", res["ou"]["under_pct"]) + pill("Üst", res["ou"]["over_pct"]))
    h = res["ht_ms"]
    if res["n_with_ht"]:
        parts.append(" &nbsp;İY: " + pill("1", h["1"]["pct"]) + pill("X", h["X"]["pct"]) + pill("2", h["2"]["pct"]))
    out = "".join(parts)
    extra = []
    if res.get("ou_lines"):
        extra.append("Gol çizgileri Üst: " + " ".join(pill(f"{x['line']}", x["over_pct"]) for x in res["ou_lines"]))
    if res.get("ht_ou_lines"):
        extra.append("İY çizgileri Üst: " + " ".join(pill(f"{x['line']}", x["over_pct"]) for x in res["ht_ou_lines"]))
    for key, name in (("top_ft_scores", "En sık MS"), ("top_ht_scores", "En sık İY"), ("htft_results", "İY/MS")):
        if res[key]:
            extra.append(f"{name}: " + " ".join(pill(escape(str(x["value"])), x["pct"]) for x in res[key][:5]))
    if extra:
        out += "<div style='margin-top:6px'>" + "<br>".join(extra) + "</div>"
    if res["warning"]:
        color = "#991b1b" if res["level"] in ("critical", "none") else "#92400e"
        out += f"<div style='margin-top:6px;color:{color};font-weight:600'>⚠ {escape(res['warning'])}</div>"
    return out
