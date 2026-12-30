"""iddaa.com'dan GERÇEK yanıtları çekip kırparak fixtures/ altına kaydeder.

Testler bu dosyaları parser'ın gerçek şemaya uyduğunu doğrulamak için kullanır.
Kaynak şemayı değiştirirse bu scripti tekrar çalıştırıp testleri koşun:
    python scripts/capture_fixtures.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from iddaa_arsiv.config import get_settings  # noqa: E402
from iddaa_arsiv.http import HttpClient  # noqa: E402
from iddaa_arsiv.models import TR_TZ  # noqa: E402
from iddaa_arsiv.providers.iddaa import MARKETS, SPORT_IDS  # noqa: E402

KEEP_EVENTS = 8
KEEP_RESULTS = 12
OUT = ROOT / "fixtures"


def main():
    s = get_settings()
    c = HttpClient(min_interval=1.5)
    OUT.mkdir(exist_ok=True)
    stamp = datetime.now(TR_TZ).strftime("%Y-%m-%d %H:%M TR")
    used_ci = set()
    for sid, sport in SPORT_IDS.items():
        js = c.get_json(f"{s.sportsbook_base}/events?st={sid}&type=0&version=0")
        wanted = set(MARKETS[sport].values())
        events = [e for e in js["data"]["events"] if e.get("m")][:KEEP_EVENTS]
        for e in events:
            e["m"] = [m for m in e["m"] if (m.get("t"), m.get("st")) in wanted]
            used_ci.add(e.get("ci"))
        js["data"]["events"] = events
        js["_captured"] = stamp
        (OUT / f"iddaa_bulletin_{sport}.json").write_text(
            json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    # Maç detayı (Maç Skoru, İY Skoru, tüm Alt/Üst çizgileri) — her spordan bir maç
    for sid, sport in SPORT_IDS.items():
        js = c.get_json(f"{s.sportsbook_base}/events?st={sid}&type=0&version=0")
        evs = sorted((e for e in js["data"]["events"] if e.get("m")), key=lambda e: -(e.get("oc") or 0))
        det = c.get_json(f"{s.sportsbook_base}/event/{evs[0]['i']}")
        wanted = set(MARKETS[sport].values())
        det["data"]["m"] = [m for m in det["data"]["m"] if (m.get("t"), m.get("st")) in wanted]
        used_ci.add(det["data"].get("ci"))
        det["_captured"] = stamp
        (OUT / f"iddaa_event_detail_{sport}.json").write_text(
            json.dumps(det, ensure_ascii=False, indent=1), encoding="utf-8")
    comps = c.get_json(f"{s.sportsbook_base}/competitions")
    comps["data"] = [x for x in comps["data"] if x.get("i") in used_ci]
    comps["_captured"] = stamp
    (OUT / "iddaa_competitions.json").write_text(json.dumps(comps, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    day = (datetime.now(TR_TZ) - timedelta(days=1)).strftime("%Y%m%d")
    for sid, sport in SPORT_IDS.items():
        js = c.get_json(f"{s.statistics_base}/live-results?sportId={sid}&date={day}")
        d = js["data"]
        ev = d["events"][:KEEP_RESULTS]
        ids = {str(e["eventId"]) for e in ev}
        cis = {str(e.get("ci")) for e in ev}
        d["events"] = ev
        d["sc"] = {k: v for k, v in d["sc"].items() if k in ids}
        d["competitions"] = {k: v for k, v in d["competitions"].items() if k in cis}
        js["_captured"] = stamp
        (OUT / f"iddaa_results_{sport}_{day}.json").write_text(
            json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Kaydedildi:", sorted(p.name for p in OUT.glob("iddaa_*.json")))


if __name__ == "__main__":
    main()
