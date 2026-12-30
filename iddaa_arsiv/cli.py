"""Komut satırı: python -m iddaa_arsiv <komut>"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import db as dbm
from .config import get_settings


def _setup_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")


def _f(v):
    return "-" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))


def cmd_init(s, a):
    dbm.connect(s.db_path).close()
    print(f"Veritabanı hazır: {s.db_path}")


def cmd_collect(s, a):
    from .collector import collect
    from .export import export_recent
    from .providers import build_providers

    reports = collect(s, build_providers(s))
    for r in reports:
        print(f"[{r.provider}] ok={r.ok} alınan={r.fetched} geçersiz={r.invalid} "
              f"işlenen={r.upserted} yeni_snapshot={r.snapshots} hata={len(r.errors)}")
        for e in r.errors:
            print("   !", e)
    if not a.no_export:
        conn = dbm.connect(s.db_path)
        try:
            print("Dışa aktarıldı:", export_recent(conn, s.export_dir))
        finally:
            conn.close()
    if not any(r.ok for r in reports):
        print("HİÇBİR KAYNAKTAN VERİ ALINAMADI. Arşiv değişmedi.", file=sys.stderr)
        return 3
    return 0


def cmd_export(s, a):
    from .export import export_all, export_recent
    conn = dbm.connect(s.db_path)
    try:
        print((export_all if a.all else export_recent)(conn, s.export_dir))
    finally:
        conn.close()


def cmd_restore(s, a):
    from .export import import_files, recent_days
    conn = dbm.connect(s.db_path)
    try:
        print(import_files(conn, s.export_dir, recent_days() if getattr(a, "recent", False) else None,
                           force=getattr(a, "force", False)))
    finally:
        conn.close()


def cmd_status(s, a):
    from .query import archive_stats
    conn = dbm.connect(s.db_path)
    try:
        print(json.dumps(archive_stats(conn), ensure_ascii=False, indent=2))
    finally:
        conn.close()


def print_report(res: dict) -> None:
    p = res["params"]
    print(f"\n=== {p['sport'].upper()} | 1:{_f(p['ms_1'])} X:{_f(p['ms_x'])} 2:{_f(p['ms_2'])} "
          f"(±{p['tol']}) | Alt:{_f(p['ou_under'])} Üst:{_f(p['ou_over'])} (±{p['ou_tol']}) "
          f"çizgi:{_f(p['ou_line'])} ===")
    print(f"Örneklem: {res['n']} bitmiş maç (İY skoru olan: {res['n_with_ht']})")
    if res["warning"]:
        print(f"⚠  {res['warning']}")
    if res["n"] == 0:
        return
    ms = res["ms"]
    print(f"\nMS   1: %{ms['1']['pct']} ({ms['1']['count']})  X: %{ms['X']['pct']} ({ms['X']['count']})"
          f"  2: %{ms['2']['pct']} ({ms['2']['count']})")
    h = res["ht_ms"]
    print(f"İY   1: %{h['1']['pct']} ({h['1']['count']})  X: %{h['X']['pct']} ({h['X']['count']})"
          f"  2: %{h['2']['pct']} ({h['2']['count']})")
    for key, name in (("ou", "MS Alt/Üst"), ("ht_ou", "İY Alt/Üst")):
        o = res[key]
        if o["n"]:
            print(f"{name}: Üst %{o['over_pct']} ({o['over']})  Alt %{o['under_pct']} ({o['under']})"
                  + (f"  İade %{o['push_pct']} ({o['push']})" if o["push"] else "") + f"  [n={o['n']}]")
    for key, name in (("ou_lines", "Gol çizgilerine göre"), ("ht_ou_lines", "İY gol çizgilerine göre")):
        if res.get(key):
            print(f"{name}: " + "  ".join(f"{x['line']} Üst %{x['over_pct']}" for x in res[key]))
    for key, name in (("top_ft_scores", "En sık MS skorları"), ("top_ht_scores", "En sık İY skorları"),
                      ("htft_results", "İY/MS sonuçları"), ("top_htft_scores", "En sık İY / MS skor çifti")):
        if res[key]:
            print(f"\n{name}:")
            for d in res[key][:10]:
                print(f"   {d['value']:<14} {d['count']:>4}  %{d['pct']}")
    print("\nSon eşleşen maçlar:")
    for m in res["matches"][:15]:
        print(f"   {m['date']} {m['home']} - {m['away']}  [{_f(m['ms'][0])} {_f(m['ms'][1])} "
              f"{_f(m['ms'][2])}]  İY {m['ht'] or '-'}  MS {m['ft']}")


def cmd_query(s, a):
    from .query import QueryParams, similar
    p = QueryParams(sport=a.sport, ms_1=a.ms1, ms_x=a.msx, ms_2=a.ms2, tol=a.tol,
                    ht_1=a.ht1, ht_x=a.htx, ht_2=a.ht2, ht_tol=a.ht_tol,
                    ou_under=a.under, ou_over=a.over, ou_tol=a.ou_tol, ou_line=a.line,
                    league=a.league, max_minutes_before=a.max_minutes)
    conn = dbm.connect(s.db_path, create=False)
    try:
        res = similar(conn, p, s.min_sample_warn, s.min_sample_critical)
    finally:
        conn.close()
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print_report(res)


def cmd_site(s, a):
    from .site import build_site
    conn = dbm.connect(s.db_path)
    try:
        years = [int(y[0]) for y in conn.execute("SELECT DISTINCT substr(kickoff_utc,1,4) FROM matches")]             if a.all else None
        print(build_site(conn, s.site_dir, years))
    finally:
        conn.close()
    return 0


def cmd_watch(s, a):
    from .watch import watch
    return watch(s, a.minutes, git_push=a.git_push, commit_every=a.commit_every)


def cmd_serve(s, a):
    import uvicorn
    from .web import create_app
    url = f"http://{'127.0.0.1' if a.host == '0.0.0.0' else a.host}:{a.port}"
    print(f"Panel: {url}  (kapatmak için bu pencereyi kapatın veya Ctrl+C)")
    if a.open:
        import threading
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(s), host=a.host, port=a.port, log_level="warning")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="iddaa_arsiv", description="İddaa Oran Arşivi")
    ap.add_argument("--db", help="Veritabanı yolu (DB_PATH'i ezer)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="Tabloları oluştur")
    c = sub.add_parser("collect", help="iddaa.com'dan bülten + sonuç çek ve arşivle")
    c.add_argument("--no-export", action="store_true")
    e = sub.add_parser("export", help="Günlük CSV arşiv dosyalarını yaz (varsayılan: son günler)")
    e.add_argument("--all", action="store_true", help="Tüm günleri yaz")
    for name in ("restore", "restore-csv"):
        r = sub.add_parser(name, help="Günlük CSV arşivden veritabanını kur/güncelle (artımlı)")
        r.add_argument("--recent", action="store_true", help="Yalnızca son günler (toplayıcı için hızlı)")
        r.add_argument("--force", action="store_true", help="Değişmemiş dosyaları da yeniden oku")
    st = sub.add_parser("site", help="Telefon sitesinin verisini (docs/data) üret")
    st.add_argument("--all", action="store_true", help="Tüm yılları yeniden yaz")
    w = sub.add_parser("watch", help="Sürekli takip: maça yaklaştıkça sıklaşan çekim")
    w.add_argument("--minutes", type=float, default=340, help="Kaç dakika çalışsın (0 = tek tur)")
    w.add_argument("--git-push", action="store_true", help="Arşivi düzenli olarak commit+push et")
    w.add_argument("--commit-every", type=float, default=10, help="Kaç dakikada bir commit (vars. 10)")
    sub.add_parser("status", help="Arşiv özeti")
    q = sub.add_parser("query", help="Benzer oranlı bitmiş maçların skor istatistikleri")
    q.add_argument("--sport", choices=["football", "basketball"], default="football")
    q.add_argument("--ms1", type=float)
    q.add_argument("--msx", type=float)
    q.add_argument("--ms2", type=float)
    q.add_argument("--tol", type=float, default=0.10, help="1-X-2 ± tolerans (vars. 0.10)")
    q.add_argument("--ht1", type=float, help="İlk yarı 1 oranı")
    q.add_argument("--htx", type=float, help="İlk yarı X oranı")
    q.add_argument("--ht2", type=float, help="İlk yarı 2 oranı")
    q.add_argument("--ht-tol", type=float, default=0.15)
    q.add_argument("--under", type=float, help="Alt oranı")
    q.add_argument("--over", type=float, help="Üst oranı")
    q.add_argument("--ou-tol", type=float, default=0.10)
    q.add_argument("--line", type=float, help="Alt/Üst çizgisi (ör. 2.5, basketbolda 159.5)")
    q.add_argument("--league", help="Lig adı içerir")
    q.add_argument("--max-minutes", type=float, help="Kapanış en çok kaç dk önce yakalanmış olsun")
    q.add_argument("--json", action="store_true")
    sv = sub.add_parser("serve", help="Web panelini aç")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--open", action="store_true", help="Paneli tarayıcıda otomatik aç")
    a = ap.parse_args(argv)

    s = get_settings()
    if a.db:
        s.db_path = Path(a.db).resolve()
    _setup_logging(s.log_level)
    handlers = {"init-db": cmd_init, "collect": cmd_collect, "export": cmd_export,
                "restore": cmd_restore, "restore-csv": cmd_restore, "watch": cmd_watch, "site": cmd_site, "status": cmd_status, "query": cmd_query,
                "serve": cmd_serve}
    return handlers[a.cmd](s, a) or 0
