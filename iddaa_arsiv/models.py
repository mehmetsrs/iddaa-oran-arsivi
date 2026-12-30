"""Normalize kayıt modeli ve doğrulama.

Her provider, ham kaynağı aşağıdaki NORMALIZE şemaya çevirmek zorundadır
(bkz. README "Normalize besleme şeması"):

{
  "match_id": "kaynak-tekil-id",           # zorunlu
  "sport": "football" | "basketball",      # zorunlu
  "league": "Süper Lig",
  "kickoff": "2026-12-30T20:00:00+03:00",  # zorunlu; saat dilimi yoksa TR (UTC+3) kabul edilir
  "home": "Ev Sahibi", "away": "Deplasman",  # zorunlu
  "status": "SCHEDULED" | "HT" | "FINISHED",
  "odds": {"ms_1":.., "ms_x":.., "ms_2":.., "ou_line":2.5, "ou_under":.., "ou_over":..,
           "ht_1":.., "ht_x":.., "ht_2":.., "ht_ou_line":.., "ht_under":.., "ht_over":..},
  "score": {"ht": [1, 0], "ft": [2, 1]}
}
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

SPORTS = ("football", "basketball")
STATUSES = ("SCHEDULED", "HT", "FINISHED")
STATUS_RANK = {s: i for i, s in enumerate(STATUSES)}

# Piyasa grupları: bir grup yeni beslemede varsa BÜTÜN OLARAK değiştirilir
# (ör. Alt/Üst çizgisi 2.5 -> 3.0 olduysa eski fiyatlarla karışmasın).
MARKET_GROUPS = {
    "ms": ("ms_1", "ms_x", "ms_2"),
    "ou": ("ou_line", "ou_under", "ou_over"),
    "ht": ("ht_1", "ht_x", "ht_2"),
    "ht_ou": ("ht_ou_line", "ht_under", "ht_over"),
}
ODDS_FIELDS = tuple(f for g in MARKET_GROUPS.values() for f in g)
LINE_FIELDS = ("ou_line", "ht_ou_line")
# Ek kapanış pazarları (closing_markets tablosu)
EXTRA_MARKETS = ("ou", "ht_ou", "score", "ht_score", "h2")  # h2: 2. Yarı Sonucu (maç öncesi)

TR_TZ = timezone(timedelta(hours=3))  # Türkiye 2016'dan beri sabit UTC+3


# ---- Sıkıştırılmış pazar metinleri (5 yıllık arşivi küçük tutmak için tek hücrede) ----
#   çizgiler : "0.5=11.2/1|1.5=3.75/1.11"      (çizgi=Alt/Üst)
#   skorlar  : "1-0=7.14|1-1=5.61|diğer=17.3"
def pack_lines(d: dict) -> str | None:
    if not d:
        return None
    return "|".join(f"{line:g}={v.get('under', '') or ''}/{v.get('over', '') or ''}"
                    for line, v in sorted(d.items()))


def unpack_lines(s: str | None) -> dict:
    out = {}
    for part in (s or "").split("|"):
        if "=" not in part:
            continue
        line, _, uo = part.partition("=")
        u, _, o = uo.partition("/")
        try:
            out[float(line)] = {"under": float(u) if u else None, "over": float(o) if o else None}
        except ValueError:
            continue
    return out


def balanced_line(packed: str | None):
    """Sıkıştırılmış çizgilerden Alt ve Üst oranı birbirine en yakın olanı: (çizgi, alt, üst)."""
    full = [(k, v["under"], v["over"]) for k, v in unpack_lines(packed).items() if v.get("under") and v.get("over")]
    if not full:
        return None, None, None
    return min(full, key=lambda c: abs(c[1] - c[2]))


def pack_scores(d: dict) -> str | None:
    return "|".join(f"{k}={v:g}" for k, v in sorted(d.items(), key=lambda kv: kv[1])) if d else None


def unpack_scores(s: str | None) -> dict:
    out = {}
    for part in (s or "").split("|"):
        k, _, v = part.partition("=")
        try:
            out[k] = float(v)
        except ValueError:
            continue
    return out


def markets_to_columns(markets: list) -> dict:
    """[(market, line, outcome, odd)] -> {kolon: packed} (yalnızca gelen pazarlar)."""
    lines = {"ou": {}, "ht_ou": {}}
    scores = {"score": {}, "ht_score": {}, "h2": {}}
    for market, line, outcome, odd in markets:
        if market in lines:
            lines[market].setdefault(line, {})[outcome] = odd
        elif market in scores:
            scores[market][outcome] = odd
    cols = {}
    if lines["ou"]:
        cols["ou_lines"] = pack_lines(lines["ou"])
    if lines["ht_ou"]:
        cols["ht_ou_lines"] = pack_lines(lines["ht_ou"])
    if scores["score"]:
        cols["score_odds"] = pack_scores(scores["score"])
    if scores["ht_score"]:
        cols["ht_score_odds"] = pack_scores(scores["ht_score"])
    if scores["h2"]:
        cols["h2_pre"] = pack_scores(scores["h2"])   # "1=1.94|x=2.56|2=3.78"
    return cols


class SchemaError(ValueError):
    """Kayıt beklenen şemaya uymuyor."""


def parse_dt(value) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=timezone.utc)
    elif isinstance(value, str) and value.strip():
        s = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError as exc:
            raise SchemaError(f"geçersiz tarih: {value!r}") from exc
    else:
        raise SchemaError(f"geçersiz tarih: {value!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TR_TZ)
    return dt.astimezone(timezone.utc)


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _num(value, name: str, is_line: bool):
    if value is None or (isinstance(value, str) and value.strip() in ("", "-", "null")):
        return None
    try:
        v = float(str(value).replace(",", "."))
    except ValueError as exc:
        raise SchemaError(f"{name} sayı değil: {value!r}") from exc
    if is_line:
        if not (0 < v < 400):
            raise SchemaError(f"{name} çizgisi mantıksız: {v}")
    elif not (1.0 <= v < 1000):  # iddaa gerçekte 1.00 oran da gösterebiliyor
        raise SchemaError(f"{name} oranı mantıksız: {v}")
    return round(v, 3)


def _score(value, name: str):
    if value is None:
        return None
    if isinstance(value, str) and "-" in value:
        value = value.split("-")
    if isinstance(value, dict):
        value = [value.get("home"), value.get("away")]
    try:
        h, a = int(value[0]), int(value[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise SchemaError(f"{name} skoru geçersiz: {value!r}") from exc
    if h < 0 or a < 0:
        raise SchemaError(f"{name} skoru negatif: {value!r}")
    return h, a


_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosucgiosuaiu")
_NOISE = {"fk", "sk", "fc", "jk", "as", "bk", "spor", "kulubu", "basketbol", "the"}


def norm_team(name: str) -> str:
    s = name.translate(_TR_MAP).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    tokens = [t for t in re.split(r"[^a-z0-9]+", s) if t and t not in _NOISE]
    return "".join(tokens)


@dataclass
class MatchRecord:
    match_id: str
    sport: str
    league: str
    kickoff: datetime
    home: str
    away: str
    status: str = "SCHEDULED"
    odds: dict = field(default_factory=dict)
    ht: tuple[int, int] | None = None
    ft: tuple[int, int] | None = None
    markets: list = field(default_factory=list)  # [(market, line, outcome, odd)]

    @property
    def match_key(self) -> str:
        """Farklı kaynaklardaki aynı maçı eşleştirmek için anahtar (TR günü + takımlar)."""
        day = self.kickoff.astimezone(TR_TZ).strftime("%Y-%m-%d")
        return f"{self.sport}|{day}|{norm_team(self.home)}|{norm_team(self.away)}"


def parse_record(raw: dict) -> MatchRecord:
    if not isinstance(raw, dict):
        raise SchemaError("kayıt sözlük değil")
    for key in ("match_id", "sport", "kickoff", "home", "away"):
        if raw.get(key) in (None, ""):
            raise SchemaError(f"zorunlu alan eksik: {key}")
    sport = str(raw["sport"]).lower().strip()
    sport = {"futbol": "football", "basketbol": "basketball", "soccer": "football"}.get(sport, sport)
    if sport not in SPORTS:
        raise SchemaError(f"desteklenmeyen spor: {sport}")
    status = str(raw.get("status") or "SCHEDULED").upper().strip()
    status = {"NS": "SCHEDULED", "FT": "FINISHED", "IY": "HT", "MS": "FINISHED"}.get(status, status)
    if status not in STATUSES:
        raise SchemaError(f"bilinmeyen durum: {status}")
    raw_odds = raw.get("odds") or {}
    if not isinstance(raw_odds, dict):
        raise SchemaError("odds sözlük değil")
    odds = {}
    for f in ODDS_FIELDS:
        v = _num(raw_odds.get(f), f, f in LINE_FIELDS)
        if v is not None:
            odds[f] = v
    score = raw.get("score") or {}
    ht = _score(score.get("ht"), "İY")
    ft = _score(score.get("ft"), "MS")
    if status == "FINISHED" and ft is None:
        raise SchemaError("FINISHED ama MS skoru yok")
    markets = []
    for m in raw.get("markets") or []:
        try:  # tek bir bozuk pazar satırı tüm kaydı düşürmesin
            market = str(m["market"])
            if market not in EXTRA_MARKETS:
                continue
            line = float(m.get("line") or 0)
            outcome = str(m["outcome"]).strip()[:20]
            odd = _num(m.get("odd"), market, False)
            if outcome and odd is not None:
                markets.append((market, line, outcome, odd))
        except (KeyError, TypeError, ValueError):
            continue
    return MatchRecord(
        markets=markets,
        match_id=str(raw["match_id"]).strip(),
        sport=sport,
        league=str(raw.get("league") or "").strip(),
        kickoff=parse_dt(raw["kickoff"]),
        home=str(raw["home"]).strip(),
        away=str(raw["away"]).strip(),
        status=status,
        odds=odds,
        ht=ht,
        ft=ft,
    )
