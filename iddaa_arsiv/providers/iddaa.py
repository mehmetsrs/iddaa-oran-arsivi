"""Resmi iddaa.com bülteni ve sonuç servisi için provider.

iddaa.com'un herkese açık web sitesinin kendi kullandığı JSON uç noktaları
(30.12.2026'da doğrulandı; robots.txt tüm botlara `Allow: /` veriyor):

  Bülten (maç öncesi oranlar):
    {sportsbook}/events?st=<sid>&type=0&version=0      sid: 1=futbol, 2=basketbol
    {sportsbook}/competitions                          lig adları (ci -> n)
  Sonuçlar (İY / MS skorları):
    {statistics}/live-results?sportId=<sid>&date=YYYYMMDD

Sitede gösterilen oran = outcome içindeki `odd` alanı (ekranla birebir karşılaştırıldı).

Pazar kimlikleri (get_market_config: "<t>_<st>"):
  Futbol    : 1_1 Maç Sonucu (1/0/2) | 2_101 Alt/Üst {sov} | 2_88 1. Yarı Sonucu | 2_60 1. Yarı Alt/Üst {sov}
  Basketbol : 1_2 Maç Sonucu (Uzt. Dahil, 1/2) | 2_114 Toplam Sayı Alt/Üst (Uzt. Dahil)
              2_621 1. Yarı Sonucu | 2_116 1. Yarı Toplam Sayı Alt/Üst

Kaynak bu alanları değiştirirse `SchemaError` atılır; collector o beslemeyi
yazmadan atlar ve mevcut arşiv korunur.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

from ..http import HttpClient
from ..models import TR_TZ, SchemaError
from .base import Feed, Provider

log = logging.getLogger(__name__)

SPORT_IDS = {1: "football", 2: "basketball"}

MARKETS = {
    "football": {"ms": (1, 1), "ou": (2, 101), "ht": (2, 88), "ht_ou": (2, 60),
                 "score": (2, 86), "ht_score": (2, 717), "h2": (2, 36)},
    "basketball": {"ms": (1, 2), "ou": (2, 114), "ht": (2, 621), "ht_ou": (2, 116)},
}
# ---- Canlı (maç içi) ----
# Canlı durum kodu: sonuç servisindeki sc.s. Anlamları iddaa.com'un kendi kodundaki tablodan
# (30.12.2026): 1 Canlı, 2 "1.Y", 4 "D.A" (devre arası), 3 "2.Y", 5/6 "Bitti";
# basketbol 15-18 "1.P".."4.P", 25 ve 49 "ARA"; 72-79 ikinci şema (72 1.P, 73-74 2.P, 75 ara->3.P).
HT_CODES = {"football": {4, 49}, "basketball": {25, 49, 75}}
FIRST_HALF_CODES = {"football": {1, 2}, "basketball": {15, 16, 47, 72, 73, 74}}
FINISHED_CODES = {5, 6, 10, 12}

# Devre arasında yenilenen canlı oranlar (t=4). iddaa'nın maç sayfasındaki adlarla eşleştirildi.
# Adlar iddaa'nın resmi pazar listesinden ({sportsbook}/get_market_config, 30.12.2026):
#   futbol    : 4_4 Maç Sonucu | 4_321 2. Yarı Sonucu | 4_14 Alt/Üst {sov}
#   basketbol : 4_71 Maç Sonucu (Uzt. Dahil) | 4_140 Toplam Sayı Alt/Üst (Uzt. Dahil) {sov}
# iddaa'da "2. Yarı Alt/Üst" pazarı YOK (ne maç öncesi ne canlı). Devre arasında maçın Alt/Üst
# çizgileri devre skoruna göre yenilenir; 2. yarıda gereken gol = çizgi - devre golleri.
# Maç öncesi karşılığı: 2_36 "2. Yarı Sonucu" (bültende h2 olarak saklanır).
LIVE_MARKETS = {
    "football": {"ms": (4, 4), "h2": (4, 321), "ou": (4, 14)},
    "basketball": {"ms": (4, 71), "ou": (4, 140)},
}


def live_state(sport: str, s) -> str | None:
    """sc.s -> '1Y' (ilk yarı) | 'DA' (devre arası) | '2Y' (ikinci yarı) | 'MS' (bitti)."""
    if not isinstance(s, int):
        return None
    if s in HT_CODES[sport]:
        return "DA"
    if s in FIRST_HALF_CODES[sport]:
        return "1Y"
    if s in FINISHED_CODES:
        return "MS"
    return "2Y"


def _lines(markets: list[dict]) -> dict:
    out = {}
    for m in markets:
        try:
            line = float(str(m.get("sov")).replace(",", "."))
        except ValueError:
            continue
        for o in m["o"]:
            name, odd = str(o.get("n")).strip(), o.get("odd")
            if name in ("Alt", "Üst") and isinstance(odd, (int, float)) and odd > 1.0:
                out.setdefault(line, {})["under" if name == "Alt" else "over"] = odd
    return out


def parse_halftime_odds(ev: dict, sport: str) -> dict:
    """Devre arasındaki canlı maç detayından oranlar -> matches sütunları."""
    from ..models import pack_lines
    mk = LIVE_MARKETS[sport]
    ms = _three_way(_open_markets(ev, mk["ms"]))
    out = {"live_ms_1": ms.get("1"), "live_ms_x": ms.get("x"), "live_ms_2": ms.get("2"),
           "live_ou_lines": pack_lines(_lines(_open_markets(ev, mk["ou"])))}
    if "h2" in mk:
        h2 = _three_way(_open_markets(ev, mk["h2"]))
        out.update({"h2_1": h2.get("1"), "h2_x": h2.get("x"), "h2_2": h2.get("2")})
    # canlıda askıya alınan seçenek 1.00 görünür: oran değildir
    return {k: v for k, v in out.items()
            if v not in (None, "") and not (isinstance(v, (int, float)) and v <= 1.0)}


# Bülten listesi her maç için yalnızca birkaç pazar verir; Maç Skoru, İY Skoru ve tüm
# Alt/Üst çizgileri maç detayında ({sportsbook}/event/<id>) gelir.
_RESULT_KEYS = {"1": "1", "0": "x", "X": "x", "2": "2"}


def _payload(js, *keys):
    if not isinstance(js, dict) or js.get("isSuccess") is not True or "data" not in js:
        raise SchemaError("iddaa yanıtı beklenen {isSuccess, data} yapısında değil")
    data = js["data"]
    for k in keys:
        if not isinstance(data, dict) or k not in data:
            raise SchemaError(f"iddaa yanıtında '{k}' alanı yok (şema değişmiş olabilir)")
        data = data[k]
    return data


def competition_names(js) -> dict[int, str]:
    data = _payload(js)
    items = data.values() if isinstance(data, dict) else data
    out = {}
    for c in items:
        if isinstance(c, dict) and "i" in c:
            out[int(c["i"])] = str(c.get("n") or c.get("sn") or "")
    return out


def _open_markets(event: dict, key: tuple[int, int]) -> list[dict]:
    t, st = key
    return [m for m in event.get("m") or []
            if m.get("t") == t and m.get("st") == st and m.get("s", 1) == 1 and m.get("o")]


def _three_way(markets: list[dict]) -> dict:
    if not markets:
        return {}
    out = {}
    for o in markets[0]["o"]:
        k = _RESULT_KEYS.get(str(o.get("n")).strip())
        if k and o.get("odd") is not None:
            out[k] = o["odd"]
    return out


def _over_under(markets: list[dict], preferred: float | None) -> dict:
    """Birden çok çizgi varsa tercih edilen çizgiyi, yoksa en dengeli olanı seç."""
    cands = []
    for m in markets:
        try:
            line = float(str(m.get("sov")).replace(",", "."))
        except ValueError:
            continue
        prices = {str(o.get("n")).strip(): o.get("odd") for o in m["o"]}
        under, over = prices.get("Alt"), prices.get("Üst")
        if under and over:
            cands.append((line, under, over))
    if not cands:
        return {}
    exact = [c for c in cands if preferred is not None and abs(c[0] - preferred) < 1e-9]
    line, under, over = exact[0] if exact else min(cands, key=lambda c: abs(c[1] - c[2]))
    return {"line": line, "under": under, "over": over}


def _score_label(n: str) -> str:
    n = str(n).strip().replace(" ", "")
    return n.replace(":", "-") if re.fullmatch(r"\d+\s*[:-]\s*\d+", n) else n.lower()


def extra_markets(ev: dict, sport: str) -> list[dict]:
    """Tüm Alt/Üst çizgileri + skor pazarları: [{market, line, outcome, odd}]."""
    mk = MARKETS[sport]
    out = []
    for market in ("ou", "ht_ou"):
        for m in _open_markets(ev, mk[market]):
            try:
                line = float(str(m.get("sov")).replace(",", "."))
            except ValueError:
                continue
            for o in m["o"]:
                name = str(o.get("n")).strip()
                if name in ("Alt", "Üst") and o.get("odd") is not None:
                    out.append({"market": market, "line": line,
                                "outcome": "under" if name == "Alt" else "over", "odd": o["odd"]})
    for market in ("h2",):
        if market in mk:
            for k, odd in _three_way(_open_markets(ev, mk[market])).items():
                out.append({"market": market, "line": 0, "outcome": k, "odd": odd})
    for market in ("score", "ht_score"):
        if market not in mk:
            continue
        for m in _open_markets(ev, mk[market])[:1]:
            for o in m["o"]:
                if o.get("odd") is not None and o.get("n"):
                    out.append({"market": market, "line": 0, "outcome": _score_label(o["n"]),
                                "odd": o["odd"]})
    return out


def parse_bulletin(events_js, competitions: dict[int, str], now: datetime,
                   football_ou_line=2.5, football_ht_ou_line=1.5) -> list[dict]:
    """Bülten yanıtını normalize kayıtlara çevirir. Yalnızca başlamamış maçlar."""
    events = _payload(events_js, "events")
    if not isinstance(events, list):
        raise SchemaError("'events' liste değil")
    now_ts = now.timestamp()
    out = []
    for ev in events:
        if not isinstance(ev, dict):
            out.append({"_invalid": "event sözlük değil"})
            continue
        sport = SPORT_IDS.get(ev.get("sid"))
        if sport is None:
            continue
        kickoff = ev.get("d")
        if not isinstance(kickoff, (int, float)) or kickoff <= now_ts:
            continue  # başlamış/canlı maç: canlı oranlar kapanış sayılmaz
        mk = MARKETS[sport]
        ms = _three_way(_open_markets(ev, mk["ms"]))
        ht = _three_way(_open_markets(ev, mk["ht"]))
        ou = _over_under(_open_markets(ev, mk["ou"]), football_ou_line if sport == "football" else None)
        ht_ou = _over_under(_open_markets(ev, mk["ht_ou"]),
                            football_ht_ou_line if sport == "football" else None)
        odds = {
            "ms_1": ms.get("1"), "ms_x": ms.get("x"), "ms_2": ms.get("2"),
            "ou_line": ou.get("line"), "ou_under": ou.get("under"), "ou_over": ou.get("over"),
            "ht_1": ht.get("1"), "ht_x": ht.get("x"), "ht_2": ht.get("2"),
            "ht_ou_line": ht_ou.get("line"), "ht_under": ht_ou.get("under"), "ht_over": ht_ou.get("over"),
        }
        out.append({
            "match_id": f"iddaa:{ev.get('i')}",
            "sport": sport,
            "league": competitions.get(ev.get("ci"), str(ev.get("ci", ""))),
            "kickoff": datetime.fromtimestamp(kickoff, tz=timezone.utc).isoformat(),
            "home": ev.get("hn"),
            "away": ev.get("an"),
            "status": "SCHEDULED",
            "odds": {k: v for k, v in odds.items() if v is not None},
            "markets": extra_markets(ev, sport),
        })
    return out


def _team_scores(sport: str, team: dict):
    """(devre, maç sonu) skoru.

    Gerçek veride doğrulandı (27-29.12.2026):
      futbol    : `r` = normal süre (iddaa MS 90 dk) -> r, yoksa c
      basketbol : `r` = normal süre, `c` = uzatma dahil, `et` = uzatma sayıları.
                  iddaa basketbol MS 'Uzt. Dahil' olduğundan uzatma varsa c;
                  uzatma yoksa r (c bazen 1 sayı geride kalabiliyor), yoksa c.
    """
    if sport == "basketball":
        ft = team.get("c") if "et" in team else team.get("r", team.get("c"))
    else:
        ft = team.get("r", team.get("c"))
    ht = team.get("ht")
    if ht is None and sport == "basketball":
        qs = {q.get("n"): q.get("s") for q in team.get("qs") or [] if isinstance(q, dict)}
        if qs.get(1) is not None and qs.get(2) is not None:
            ht = qs[1] + qs[2]
    return ht, ft


def parse_results(results_js) -> list[dict]:
    data = _payload(results_js)
    events = _payload(results_js, "events")
    scores = data.get("sc") or {}
    comps = data.get("competitions") or {}
    if not isinstance(events, list) or not isinstance(scores, dict):
        raise SchemaError("sonuç yanıtında events/sc yapısı bozuk")
    out = []
    for ev in events:
        sport = SPORT_IDS.get((scores.get(str(ev.get("eventId"))) or {}).get("sid")) \
            or SPORT_IDS.get(data.get("sportId"))
        sc = scores.get(str(ev.get("eventId")))
        if sport is None or not sc:
            continue
        home, away = sc.get("ht") or {}, sc.get("at") or {}
        hh, hf = _team_scores(sport, home)
        ah, af = _team_scores(sport, away)
        phase = ev.get("phase")
        if phase == 2 and sport == "basketball" and hf is not None and hf == af:
            # Uzatma dahil basketbolda beraberlik olmaz -> uzatma skoru henüz işlenmemiş;
            # yanlış kayıt yerine sonraki çalıştırmada tekrar denenir.
            continue
        if phase == 2 and hf is not None and af is not None:
            status = "FINISHED"
            score = {"ft": [hf, af]}
            if hh is not None and ah is not None:
                score["ht"] = [hh, ah]
        elif phase == 1 and hh is not None and ah is not None and \
                live_state(sport, sc.get("s")) in ("DA", "2Y"):
            status, score = "HT", {"ht": [hh, ah]}
        else:
            continue
        comp = comps.get(str(ev.get("ci"))) or {}
        out.append({
            "match_id": f"iddaa:{ev.get('eventId')}",
            "sport": sport,
            "league": comp.get("n", ""),
            "kickoff": datetime.fromtimestamp(ev["eventDate"], tz=timezone.utc).isoformat()
            if isinstance(ev.get("eventDate"), (int, float)) else None,
            "home": ev.get("homeTeam"),
            "away": ev.get("awayTeam"),
            "status": status,
            "score": score,
        })
    return out


def parse_live(results_js) -> list[dict]:
    """Oynanan maçların canlı durumu: [{match_id, sport, kickoff, home, away, live_state, book_id}].
    book_id: canlı oranların durduğu sportsbook kimliği (sonuç servisindeki mapId, yoksa eventId)."""
    data = _payload(results_js)
    scores = data.get("sc") or {}
    out = []
    for ev in _payload(results_js, "events"):
        if ev.get("phase") != 1:
            continue
        sc = scores.get(str(ev.get("eventId"))) or {}
        sport = SPORT_IDS.get(sc.get("sid")) or SPORT_IDS.get(data.get("sportId"))
        st = live_state(sport, sc.get("s")) if sport else None
        if not st or not isinstance(ev.get("eventDate"), (int, float)):
            continue
        h, a = sc.get("ht") or {}, sc.get("at") or {}
        out.append({"match_id": f"iddaa:{ev.get('eventId')}", "sport": sport,
                    "kickoff": datetime.fromtimestamp(ev["eventDate"], tz=timezone.utc).isoformat(),
                    "home": ev.get("homeTeam"), "away": ev.get("awayTeam"), "live_state": st,
                    "book_id": ev.get("mapId") or ev.get("eventId"),
                    # canlı skor (c = şu anki) ve dakika (yalnızca futbolda gelir)
                    "live_score": [h.get("c"), a.get("c")] if isinstance(h.get("c"), int)
                    and isinstance(a.get("c"), int) else None,
                    "live_min": sc.get("min") if isinstance(sc.get("min"), int) else None,
                    "live_code": sc.get("s")})
    return out


class IddaaProvider(Provider):
    name = "iddaa"

    def __init__(self, settings, client: HttpClient | None = None):
        self.s = settings
        self.client = client or HttpClient(
            timeout=settings.http_timeout, max_retries=settings.http_max_retries,
            backoff_base=settings.http_backoff_base, min_interval=settings.http_min_interval,
            headers={"Origin": "https://www.iddaa.com", "Referer": "https://www.iddaa.com/"})
        # Sürekli takip (watch) modunda çalıştırmalar arası hafıza: siteyi gereksiz yormamak için
        self._detail_at: dict = {}    # event id -> son detay çekimi (epoch sn)
        self._results_at: dict = {}   # (sid, gün) -> son sonuç çekimi
        self._comps: tuple = (0.0, {})

    @staticmethod
    def detail_gap_minutes(minutes_to_kickoff: float) -> float:
        """Maça yaklaştıkça detay (skor/çizgi oranları) daha sık yenilenir."""
        if minutes_to_kickoff <= 20:
            return 0       # her turda
        if minutes_to_kickoff <= 60:
            return 8
        return 25

    def _halftime_feed(self, live_recs: list[dict], errors: list) -> Feed:
        """Devre arasındaki maçların canlı oranlarını çek (her turda; son çekim geçerli olur)."""
        n = 0
        for rec in live_recs:
            if rec["live_state"] != "DA" or n >= self.s.halftime_max_per_run:
                continue
            n += 1
            try:
                js = self.client.get_json(f"{self.s.sportsbook_base}/event/{rec['book_id']}")
                if not (isinstance(js, dict) and js.get("isSuccess")):
                    continue  # iddaa bu maçı canlı bahse açmamış: oran yok, hata değil
                ev = _payload(js)
                if isinstance(ev, dict) and ev.get("m"):
                    rec["ht_odds"] = parse_halftime_odds(ev, rec["sport"])
            except Exception as exc:
                errors.append(f"devre/{rec['book_id']}: {exc}")
                log.warning("Devre arası oranları alınamadı (%s): %s", rec["book_id"], exc)
        fetched = datetime.now(timezone.utc).replace(microsecond=0)
        return Feed("live", fetched, live_recs, update_only=True, label=f"canlı/{n} devre arası")

    def fetch(self, now: datetime) -> list[Feed]:
        feeds: list[Feed] = []
        errors: list[str] = []
        now_ts = now.timestamp()
        comps = self._comps[1]
        if now_ts - self._comps[0] > 6 * 3600 or not comps:
            try:
                comps = competition_names(self.client.get_json(f"{self.s.sportsbook_base}/competitions"))
                self._comps = (now_ts, comps)
            except Exception as exc:  # lig adları yoksa da devam: ci numarası yazılır
                log.warning("Lig listesi alınamadı: %s", exc)
        soon: list[tuple[float, int]] = []
        for sid, sport in SPORT_IDS.items():
            url = f"{self.s.sportsbook_base}/events?st={sid}&type=0&version=0"
            try:
                js = self.client.get_json(url)
                fetched = datetime.now(timezone.utc).replace(microsecond=0)
                recs = parse_bulletin(js, comps, fetched, self.s.football_ou_line,
                                      self.s.football_ht_ou_line)
                feeds.append(Feed("bulletin", fetched, recs, label=f"bülten/{sport}"))
                horizon = fetched.timestamp() + self.s.detail_window_minutes * 60
                for ev in _payload(js, "events"):
                    d = ev.get("d") if isinstance(ev, dict) else None
                    if isinstance(d, (int, float)) and fetched.timestamp() < d <= horizon:
                        soon.append((d, ev.get("i")))
            except Exception as exc:
                errors.append(f"bülten/{sport}: {exc}")
                log.error("Bülten alınamadı (%s): %s", sport, exc)
        # Başlamasına az kalan maçların detayı: Maç Skoru, İY Skoru, tüm Alt/Üst çizgileri
        detail_events = []
        due = []
        for d, eid in sorted(soon):
            last = self._detail_at.get(eid)
            if last is None or (now_ts - last) / 60 >= self.detail_gap_minutes((d - now_ts) / 60) - 0.5:
                due.append(eid)
        for eid in due[: self.s.detail_max_per_run]:
            self._detail_at[eid] = now_ts
            try:
                js = self.client.get_json(f"{self.s.sportsbook_base}/event/{eid}")
                ev = _payload(js)
                if isinstance(ev, dict) and ev.get("i") == eid:
                    detail_events.append(ev)
            except Exception as exc:
                errors.append(f"detay/{eid}: {exc}")
                log.warning("Maç detayı alınamadı (%s): %s", eid, exc)
        if detail_events:
            fetched = datetime.now(timezone.utc).replace(microsecond=0)
            recs = parse_bulletin({"isSuccess": True, "data": {"events": detail_events}}, comps,
                                  fetched, self.s.football_ou_line, self.s.football_ht_ou_line)
            feeds.append(Feed("bulletin", fetched, recs, label=f"detay/{len(detail_events)} maç"))
        today = now.astimezone(TR_TZ).date()
        live_recs: list[dict] = []
        for back in range(self.s.results_lookback_days, -1, -1):
            day = (today - timedelta(days=back)).strftime("%Y%m%d")
            for sid, sport in SPORT_IDS.items():
                # bugün her turda (devre/maç sonu skorları hemen düşsün); geçmiş günler 30 dk'da bir
                last = self._results_at.get((sid, day))
                if back > 0 and last is not None and now_ts - last < 30 * 60:
                    continue
                self._results_at[(sid, day)] = now_ts
                url = f"{self.s.statistics_base}/live-results?sportId={sid}&date={day}"
                try:
                    js = self.client.get_json(url)
                    fetched = datetime.now(timezone.utc).replace(microsecond=0)
                    feeds.append(Feed("results", fetched, parse_results(js), update_only=True,
                                      label=f"sonuç/{sport}/{day}"))
                    if back <= 1:  # gece yarısını geçen maçlar dünkü listede kalır
                        live_recs += parse_live(js)
                except Exception as exc:
                    errors.append(f"sonuç/{sport}/{day}: {exc}")
                    log.error("Sonuçlar alınamadı (%s %s): %s", sport, day, exc)
        if live_recs:
            feeds.append(self._halftime_feed(live_recs, errors))
        if not feeds:
            raise RuntimeError("iddaa: hiçbir uç noktadan veri alınamadı -> " + " | ".join(errors))
        self.last_errors = errors
        return feeds


class FileReplayProvider(Provider):
    """Kaydedilmiş GERÇEK iddaa yanıtlarını (fixtures/) ağ olmadan yeniden oynatır.
    Yalnızca test/çevrimdışı deneme içindir; ayrı bir veritabanına yazılmalıdır."""
    name = "replay"

    def __init__(self, bulletin_files: list, results_files: list, competitions_file=None,
                 bulletin_fetched_at: datetime | None = None, settings=None):
        self.bulletin_files, self.results_files = bulletin_files, results_files
        self.competitions_file = competitions_file
        self.bulletin_fetched_at = bulletin_fetched_at
        self.s = settings

    def fetch(self, now: datetime) -> list[Feed]:
        import json
        comps = {}
        if self.competitions_file:
            comps = competition_names(json.loads(open(self.competitions_file, encoding="utf-8").read()))
        feeds = []
        b_at = self.bulletin_fetched_at or now
        for f in self.bulletin_files:
            js = json.loads(open(f, encoding="utf-8").read())
            feeds.append(Feed("bulletin", b_at, parse_bulletin(js, comps, b_at), label=str(f)))
        for f in self.results_files:
            js = json.loads(open(f, encoding="utf-8").read())
            feeds.append(Feed("results", now, parse_results(js), update_only=True, label=str(f)))
        return feeds
