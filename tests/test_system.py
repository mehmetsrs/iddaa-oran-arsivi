"""Testler.

* Parser testleri fixtures/ içindeki GERÇEK iddaa.com yanıtlarını (kırpılmış) kullanır.
* Kilit/istatistik mantığı testleri geçici veritabanına açıkça test amaçlı değerler yazar;
  bu değerler hiçbir zaman gerçek arşive karışmaz.
"""
from __future__ import annotations

import io
import json
import sqlite3
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from iddaa_arsiv import db as dbm
from iddaa_arsiv.collector import apply_feed, collect, RunReport
from iddaa_arsiv.config import Settings
from iddaa_arsiv.export import export_all, import_files
from iddaa_arsiv.http import FetchError, HttpClient
from iddaa_arsiv.models import SchemaError, parse_record
from iddaa_arsiv.providers.base import Feed, Provider
from iddaa_arsiv.providers.iddaa import (FileReplayProvider, competition_names, parse_bulletin,
                                         parse_results)
from iddaa_arsiv.query import QueryParams, similar

FX = Path(__file__).resolve().parent.parent / "fixtures"
UTC = timezone.utc


def load(name):
    return json.loads((FX / name).read_text(encoding="utf-8"))


@pytest.fixture
def settings(tmp_path):
    s = Settings()
    s.db_path = tmp_path / "t.sqlite"
    s.export_dir = tmp_path / "exp"
    s.backup_dir = tmp_path / "bak"
    return s


@pytest.fixture
def conn(settings):
    c = dbm.connect(settings.db_path)
    yield c
    c.close()


def earliest_kickoff(js) -> datetime:
    return datetime.fromtimestamp(min(e["d"] for e in js["data"]["events"]), tz=UTC)


# ---------------------------------------------------------------- parser (gerçek veri)
@pytest.mark.parametrize("sport", ["football", "basketball"])
def test_bulletin_parser_matches_raw_odds(sport):
    js = load(f"iddaa_bulletin_{sport}.json")
    comps = competition_names(load("iddaa_competitions.json"))
    before = earliest_kickoff(js) - timedelta(minutes=5)
    recs = parse_bulletin(js, comps, before)
    assert recs, "fixture'da maç olmalı"
    raw = {f"iddaa:{e['i']}": e for e in js["data"]["events"]}
    ms_key = (1, 1) if sport == "football" else (1, 2)
    for r in recs:
        m = parse_record(r)  # şemaya uymalı
        assert m.sport == sport
        ev = raw[r["match_id"]]
        ms = [x for x in ev["m"] if (x["t"], x["st"]) == ms_key]
        if ms:  # sitede gösterilen 'odd' alanı birebir alınmalı
            by_n = {o["n"]: o["odd"] for o in ms[0]["o"]}
            assert m.odds["ms_1"] == round(by_n["1"], 3)
            assert m.odds["ms_2"] == round(by_n["2"], 3)
            if sport == "football":
                assert m.odds["ms_x"] == round(by_n["0"], 3)
            else:
                assert "ms_x" not in m.odds  # basketbolda beraberlik yok


def test_bulletin_skips_started_matches():
    js = load("iddaa_bulletin_football.json")
    after_all = datetime.fromtimestamp(max(e["d"] for e in js["data"]["events"]) + 60, tz=UTC)
    assert parse_bulletin(js, {}, after_all) == []


def test_football_prefers_25_line():
    js = load("iddaa_bulletin_football.json")
    recs = parse_bulletin(js, {}, earliest_kickoff(js) - timedelta(minutes=1))
    lines = {r["odds"].get("ou_line") for r in recs if "ou_line" in r["odds"]}
    assert 2.5 in lines


def test_results_parser_real_football():
    recs = parse_results(load("iddaa_results_football_20261229.json"))
    assert recs
    for r in recs:
        m = parse_record(r)
        assert m.status == "FINISHED" and m.ft is not None


def test_results_basketball_overtime_included():
    recs = {r["match_id"]: r for r in parse_results(load("iddaa_results_basketball_overtime_20261228.json"))}
    # Elan Chalon - Asvel: normal süre 72-72, uzatma dahil 87-80 (iddaa MS uzatma dahil)
    assert recs["iddaa:3412017"]["score"]["ft"] == [87, 80]
    assert recs["iddaa:3412017"]["score"]["ht"] == [33, 44]
    # 86-86 görünen (uzatma skoru eksik) maç yazılmamalı
    assert "iddaa:3414464" not in recs


def test_schema_change_detected():
    with pytest.raises(SchemaError):
        parse_bulletin({"isSuccess": True, "data": {"yeni_alan": []}}, {}, datetime.now(UTC))
    with pytest.raises(SchemaError):
        parse_results({"isSuccess": False, "error": {"code": "InvalidDate"}})


# ---------------------------------------------------------------- kilit + eşleştirme
def _test_rec(mid="t:1", kickoff="2030-01-01T20:00:00+03:00", status="SCHEDULED", odds=None,
              score=None):
    return {"match_id": mid, "sport": "football", "league": "TEST", "kickoff": kickoff,
            "home": "Test Ev", "away": "Test Dep", "status": status,
            "odds": odds or {}, "score": score or {}}


def _apply(conn, recs, at, update_only=False):
    rep = RunReport("test")
    conn.execute("BEGIN")
    apply_feed(conn, Feed("x", at, recs, update_only=update_only, label="t"), "test", 0, 0.5, rep)
    conn.execute("COMMIT")
    return rep


def test_closing_odds_lock_and_result_matching(conn):
    ko = datetime(2030, 1, 1, 17, 0, tzinfo=UTC)
    o1 = {"ms_1": 2.0, "ms_x": 3.2, "ms_2": 3.5, "ou_line": 2.5, "ou_under": 1.9, "ou_over": 1.8}
    o2 = {"ms_1": 1.9, "ms_x": 3.3, "ms_2": 3.8, "ou_line": 2.5, "ou_under": 1.95, "ou_over": 1.75}
    _apply(conn, [_test_rec(odds=o1)], ko - timedelta(hours=5))
    _apply(conn, [_test_rec(odds=o1)], ko - timedelta(hours=4))   # aynı oran: snapshot yok
    _apply(conn, [_test_rec(odds=o2)], ko - timedelta(minutes=10))  # son oran = kapanış
    _apply(conn, [_test_rec(odds={"ms_1": 9.9, "ms_x": 9.9, "ms_2": 9.9})], ko + timedelta(minutes=5))
    row = conn.execute("SELECT * FROM matches").fetchone()
    assert row["ms_1"] == 1.9 and row["ms_2"] == 3.8 and row["locked"] == 1
    assert row["closing_minutes_before"] == 10.0
    assert conn.execute("SELECT COUNT(*) FROM odds_snapshots").fetchone()[0] == 2
    # sonuç farklı id ile gelir -> takım/gün anahtarıyla eşleşir
    _apply(conn, [_test_rec(mid="other:99", status="FINISHED",
                            score={"ht": [1, 0], "ft": [2, 1]})], ko + timedelta(hours=2), True)
    row = conn.execute("SELECT * FROM matches").fetchone()
    assert (row["status"], row["ht_home"], row["ht_away"], row["ft_home"], row["ft_away"]) == \
        ("FINISHED", 1, 0, 2, 1)
    assert row["ms_1"] == 1.9  # kapanış korunur
    # durum geri gitmez
    _apply(conn, [_test_rec(status="SCHEDULED")], ko + timedelta(hours=3))
    assert conn.execute("SELECT status FROM matches").fetchone()[0] == "FINISHED"


def test_results_do_not_create_unknown_matches(conn):
    rep = _apply(conn, [_test_rec(status="FINISHED", score={"ft": [1, 1]})],
                 datetime(2030, 1, 2, tzinfo=UTC), update_only=True)
    assert rep.upserted == 0
    assert conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 0


def test_invalid_feed_not_written(conn):
    bad = [{"match_id": "x"}] * 3 + [_test_rec()]
    rep = _apply(conn, bad, datetime(2029, 1, 1, tzinfo=UTC))
    assert rep.errors and conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 0


def test_replay_real_bulletin_then_failing_source_keeps_archive(settings):
    js = load("iddaa_bulletin_football.json")
    at = earliest_kickoff(js) - timedelta(minutes=30)
    p = FileReplayProvider([FX / "iddaa_bulletin_football.json"], [],
                           FX / "iddaa_competitions.json", bulletin_fetched_at=at)
    collect(settings, [p], now=at)
    c = dbm.connect(settings.db_path)
    n = c.execute("SELECT COUNT(*) FROM matches WHERE ms_1 IS NOT NULL").fetchone()[0]
    c.close()
    assert n > 0

    class Broken(Provider):
        name = "broken"

        def fetch(self, now):
            raise FetchError("kaynak erişilemez")

    reps = collect(settings, [Broken()], now=at)
    assert not reps[0].ok
    c = dbm.connect(settings.db_path)
    assert c.execute("SELECT COUNT(*) FROM matches WHERE ms_1 IS NOT NULL").fetchone()[0] == n
    c.close()
    assert (settings.backup_dir / "last_good.sqlite").exists()


def test_corrupt_db_restored(settings):
    c = dbm.connect(settings.db_path)
    c.close()
    dbm.backup_last_good(settings.db_path, settings.backup_dir)
    settings.db_path.write_bytes(b"bozuk dosya" * 100)
    assert not dbm.is_healthy(settings.db_path)
    assert dbm.restore_last_good(settings.db_path, settings.backup_dir)
    assert dbm.is_healthy(settings.db_path)


# ---------------------------------------------------------------- HTTP
def _resp(body: bytes):
    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return R(body)


def test_http_retry_then_success():
    calls = []

    def opener(req, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
        return _resp(b'{"isSuccess": true}')

    c = HttpClient(max_retries=4, backoff_base=0.0, min_interval=0, opener=opener, sleep=lambda s: None)
    assert c.get_json("https://x.test/a") == {"isSuccess": True}
    assert len(calls) == 3


def test_http_no_retry_on_404():
    calls = []

    def opener(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)

    c = HttpClient(max_retries=4, min_interval=0, opener=opener, sleep=lambda s: None)
    with pytest.raises(FetchError):
        c.get_json("https://x.test/a")
    assert len(calls) == 1


# ---------------------------------------------------------------- sorgu
def _finished(conn, i, ms, ou_line, ht, ft, sport="football"):
    conn.execute(
        """INSERT INTO matches (match_id, match_key, source, sport, league, kickoff_utc, home, away,
           status, locked, ms_1, ms_x, ms_2, ou_line, ou_under, ou_over, ht_home, ht_away,
           ft_home, ft_away, closing_minutes_before, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?, 'FINISHED',1, ?,?,?, ?,1.9,1.9, ?,?,?,?, 15, 'x','x')""",
        (f"q{i}", f"k{i}", "test", sport, "TEST", f"2029-01-{i % 28 + 1:02d}T18:00:00Z", f"E{i}",
         f"D{i}", *ms, ou_line, *ht, *ft))


def test_query_stats(conn):
    _finished(conn, 1, (2.0, 3.2, 3.6), 2.5, (1, 0), (2, 1))
    _finished(conn, 2, (2.05, 3.25, 3.5), 2.5, (0, 0), (1, 1))
    _finished(conn, 3, (1.95, 3.1, 3.7), 2.5, (1, 0), (2, 1))
    _finished(conn, 4, (5.0, 4.0, 1.5), 2.5, (0, 1), (0, 3))  # aralık dışı
    res = similar(conn, QueryParams(ms_1=2.0, ms_2=3.6, tol=0.1), 50, 20)
    assert res["n"] == 3 and res["level"] == "critical"
    assert res["ms"]["1"]["count"] == 2 and res["ms"]["X"]["count"] == 1
    assert res["top_ft_scores"][0] == {"value": "2-1", "count": 2, "pct": 66.7}
    assert res["ou"]["over"] == 2 and res["ou"]["under"] == 1
    assert res["htft_results"][0]["value"] == "1/1"
    assert similar(conn, QueryParams(ms_1=9.0), 50, 20)["level"] == "none"


def test_basketball_query_null_draw(conn):
    _finished(conn, 10, (1.5, None, 2.5), 160.5, (40, 38), (82, 80), "basketball")
    res = similar(conn, QueryParams(sport="basketball", ms_1=1.5, ms_2=2.5), 50, 20)
    assert res["n"] == 1 and res["ou"]["over"] == 1


def test_export_roundtrip(conn, settings, tmp_path):
    _finished(conn, 1, (2.0, 3.2, 3.6), 2.5, (1, 0), (2, 1))
    out = export_all(conn, settings.export_dir)
    assert out["matches_in_window"] == 1 and out["files_changed"] >= 1
    files = list(settings.export_dir.glob("*/*/*_matches.csv"))
    assert len(files) == 1 and files[0].name.endswith("_matches.csv")   # YYYY/MM/YYYY-MM-DD_matches.csv
    assert export_all(conn, settings.export_dir)["files_changed"] == 0  # değişmeyen dosya yeniden yazılmaz
    c2 = dbm.connect(tmp_path / "restored.sqlite")
    assert import_files(c2, settings.export_dir)["rows"] >= 1
    assert import_files(c2, settings.export_dir)["files_skipped"] >= 1  # artımlı: ikinci kez okunmaz
    r = c2.execute("SELECT ms_1, ft_home FROM matches").fetchone()
    assert r["ms_1"] == 2.0 and r["ft_home"] == 2
    c2.close()


def test_pack_roundtrip():
    from iddaa_arsiv.models import pack_lines, pack_scores, unpack_lines, unpack_scores
    lines = {0.5: {"under": 11.2, "over": 1.01}, 2.5: {"under": 2.1, "over": 1.43}}
    assert unpack_lines(pack_lines(lines)) == lines
    sc = {"1-0": 7.14, "diğer": 17.3}
    assert unpack_scores(pack_scores(sc)) == sc


def test_side_by_side_table(settings, conn):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from iddaa_arsiv.web import create_app

    _finished(conn, 1, (2.0, 3.2, 3.6), 2.5, (1, 0), (2, 1))
    _finished(conn, 2, (5.0, 4.0, 1.5), 2.5, (0, 0), (0, 1))
    client = TestClient(create_app(settings))
    t = client.get("/").text
    for h in ("MS 1", "X", "MS 2", "2.5 Alt", "2.5 Üst", "İY", "D.A. MS 1", "D.A. Alt", "D.A. Üst"):
        assert f">{h}<" in t
    for h in ("İY 1", "İY X", "İY 2", "2Y 1", "2Y X", "2Y 2"):   # kullanıcı isteğiyle kaldırıldı
        assert f">{h}<" not in t
    assert t.index("2.5 Üst") < t.index("name=ms_1")      # arama satırı başlığın hemen altında
    r = client.get("/", params={"ms_1": "2.00", "tol": "0.05"}).text
    assert "<b>1 bitmiş maç</b>" in r and "2-1" in r
    r = client.get("/", params={"ms": "0-1"}).text
    assert "<b>1 bitmiş maç</b>" in r


def test_watch_interval(conn):
    from datetime import datetime, timezone
    from iddaa_arsiv.watch import next_interval
    now = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
    assert next_interval(conn, now) == 600
    conn.execute("""INSERT INTO matches (match_id, match_key, source, sport, league, kickoff_utc, home, away,
        status, locked, created_at, updated_at) VALUES ('w','k','t','football','L','2030-01-01T12:15:00Z',
        'a','b','SCHEDULED',0,'x','x')""")
    assert next_interval(conn, now) == 90


def test_web(settings, conn):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from iddaa_arsiv.web import create_app, parse_odds_text

    assert parse_odds_text("1,85 - 3.40 / 4,2") == [1.85, 3.4, 4.2]
    _finished(conn, 1, (2.0, 3.2, 3.6), 2.5, (1, 0), (2, 1))
    # bültende bekleyen maç (tıklanacak liste)
    conn.execute("""INSERT INTO matches (match_id, match_key, source, sport, league, kickoff_utc, home,
        away, status, locked, ms_1, ms_x, ms_2, created_at, updated_at) VALUES
        ('up1','k','test','football','TEST','2099-01-01T18:00:00Z','Gelecek Ev','Gelecek Dep',
         'SCHEDULED',0,2.02,3.18,3.58,'x','x')""")
    client = TestClient(create_app(settings))
    home = client.get("/")
    assert home.status_code == 200 and "Gelecek Ev" in home.text and "/sorgu?mac=up1" in home.text
    r = client.get("/sorgu", params={"mac": "up1"})
    assert r.status_code == 200 and "<b>1</b> bitmiş maç" in r.text and "2-1" in r.text
    assert "ÇOK AZ ÖRNEK" in r.text
    r = client.get("/sorgu", params={"sport": "football", "oranlar": "2,00 3,20 3,60"})
    assert "<b>1</b> bitmiş maç" in r.text
    r = client.get("/sorgu", params={"sport": "football", "oranlar": "9.5 9.5 9.5"})
    assert "henüz yok" in r.text
    assert "oranlarını boşlukla" in client.get("/sorgu", params={"oranlar": "abc"}).text
    assert client.get("/api/query", params={"ms_1": "2.0"}).json()["n"] == 1
    assert client.get("/api/health").json()["healthy"] is True


def test_restore_csv_updates_finished_scores(conn, settings, tmp_path):
    conn.execute("""INSERT INTO matches (match_id, match_key, source, sport, kickoff_utc, home, away,
        status, locked, ms_1, created_at, updated_at) VALUES
        ('m1','k','test','football','2029-01-01T18:00:00Z','A','B','SCHEDULED',0,2.0,'x','x')""")
    export_all(conn, settings.export_dir)
    local = dbm.connect(tmp_path / "local.sqlite")
    import_files(local, settings.export_dir)
    conn.execute("UPDATE matches SET status='FINISHED', ft_home=1, ft_away=0 WHERE match_id='m1'")
    export_all(conn, settings.export_dir)
    import_files(local, settings.export_dir)  # ikinci çekişte skor yerel arşive de düşmeli
    r = local.execute("SELECT status, ft_home FROM matches").fetchone()
    assert (r["status"], r["ft_home"]) == ("FINISHED", 1)
    local.close()


# ---------------------------------------------------------------- ek pazarlar (gerçek detay)
def _detail_records(sport):
    js = load(f"iddaa_event_detail_{sport}.json")
    ev = js["data"]
    before = datetime.fromtimestamp(ev["d"], tz=UTC) - timedelta(minutes=5)
    return ev, parse_bulletin({"isSuccess": True, "data": {"events": [ev]}}, {}, before)


def test_detail_parser_extracts_all_lines_and_scores():
    ev, recs = _detail_records("football")
    m = parse_record(recs[0])
    by = {}
    for market, line, outcome, odd in m.markets:
        by.setdefault(market, {})[(line, outcome)] = odd
    assert len({k[0] for k in by["ou"]}) >= 3, "birden çok Alt/Üst çizgisi olmalı"
    assert len({k[0] for k in by["ht_ou"]}) >= 2
    raw_score = [x for x in ev["m"] if (x["t"], x["st"]) == (2, 86)][0]
    for o in raw_score["o"]:  # sitede görünen oranla birebir
        label = o["n"].replace(":", "-") if ":" in o["n"] else o["n"].lower()
        assert by["score"][(0, label)] == round(o["odd"], 3)
    assert "ht_score" in by and any(k[1] == "0-0" for k in by["ht_score"])


def test_detail_basketball_lines_no_scores():
    _, recs = _detail_records("basketball")
    m = parse_record(recs[0])
    markets = {x[0] for x in m.markets}
    assert "ou" in markets and "score" not in markets
    assert len({x[1] for x in m.markets if x[0] == "ou"}) >= 2


def test_closing_markets_locked_at_kickoff(conn):
    ko = datetime(2030, 1, 1, 17, 0, tzinfo=UTC)
    mk1 = [{"market": "score", "line": 0, "outcome": "1-1", "odd": 6.5},
           {"market": "ou", "line": 2.5, "outcome": "over", "odd": 1.8},
           {"market": "ou", "line": 3.5, "outcome": "over", "odd": 2.9}]
    mk2 = [{"market": "ou", "line": 2.5, "outcome": "over", "odd": 1.7}]  # 3.5 kalkmış
    mk3 = [{"market": "score", "line": 0, "outcome": "1-1", "odd": 99.0}]
    for mk, at in ((mk1, ko - timedelta(hours=2)), (mk2, ko - timedelta(minutes=5)),
                   (mk3, ko + timedelta(minutes=1))):
        rec = _test_rec(odds={"ms_1": 2.0, "ms_x": 3.0, "ms_2": 3.5})
        rec["markets"] = mk
        _apply(conn, [rec], at)
    from iddaa_arsiv.query import closing_markets
    cm = closing_markets(conn, "t:1")
    assert cm["ou"] == {2.5: {"under": None, "over": 1.7}}         # grup bütün olarak yenilendi
    assert cm["score"] == {"1-1": 6.5}              # maç başladıktan sonra değişmedi


def test_query_fixed_lines(conn):
    _finished(conn, 1, (2.0, 3.2, 3.6), 2.5, (1, 0), (2, 1))  # 3 gol, İY 1
    _finished(conn, 2, (2.0, 3.2, 3.6), 2.5, (0, 0), (0, 0))  # 0 gol
    res = similar(conn, QueryParams(ms_1=2.0, ms_2=3.6), 50, 20)
    lines = {x["line"]: x["over_pct"] for x in res["ou_lines"]}
    assert lines == {0.5: 50.0, 1.5: 50.0, 2.5: 50.0, 3.5: 0.0, 4.5: 0.0}
    assert {x["line"]: x["over"] for x in res["ht_ou_lines"]}[0.5] == 1


def test_web_shows_closing_odds(settings, conn):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from iddaa_arsiv.web import create_app

    ev, recs = _detail_records("football")
    _apply(conn, recs, datetime.fromtimestamp(ev["d"], tz=UTC) - timedelta(minutes=20))
    client = TestClient(create_app(settings))
    t = client.get("/sorgu", params={"mac": recs[0]["match_id"]}).text
    assert "Maç Skoru" in t and "İlk Yarı Skoru" in t and "İlk Yarı Alt/Üst" in t
    assert "maçtan 20 dk önce" in t
    assert "İY oranlarını da eşleştir" in t
    assert client.get("/sorgu", params={"mac": recs[0]["match_id"], "ht": 1}).status_code == 200


def test_site_build(conn, tmp_path):
    import json
    from iddaa_arsiv.site import build_site
    _finished(conn, 1, (2.0, 3.2, 3.6), 2.5, (1, 0), (2, 1))
    out = build_site(conn, tmp_path, years=[int(r[0]) for r in conn.execute(
        "SELECT DISTINCT substr(kickoff_utc,1,4) FROM matches")])
    assert out["finished_football"] == 1
    meta = json.loads((tmp_path / "data" / "meta.json").read_text(encoding="utf-8"))
    y = meta["years"]["football"][0]
    rows = json.loads((tmp_path / "data" / f"finished-football-{y}.json").read_text(encoding="utf-8"))
    r = rows[0]
    assert r[4:7] == [2.0, 3.2, 3.6] and r[15:19] == [1, 0, 2, 1]   # oranlar ve İY/MS skorları


def test_live_state_codes():
    from iddaa_arsiv.providers.iddaa import live_state
    assert live_state("football", 2) == "1Y" and live_state("football", 4) == "DA"
    assert live_state("football", 3) == "2Y" and live_state("football", 6) == "MS"
    assert live_state("basketball", 16) == "1Y" and live_state("basketball", 25) == "DA"
    assert live_state("basketball", 17) == "2Y" and live_state("basketball", None) is None


def test_halftime_basketball_real_fixture(conn):
    """Gerçek devre arası (ARA) yakalaması: canlı MS + toplam sayı çizgileri kaydedilir,
    1. yarısı süren maçta oran yazılmaz ve durum 'HT' sayılmaz."""
    import json
    from datetime import datetime, timezone
    from iddaa_arsiv.collector import apply_feed, RunReport
    from iddaa_arsiv.providers.base import Feed
    from iddaa_arsiv.providers.iddaa import parse_halftime_odds, parse_live, parse_results
    res = json.loads((FX / "iddaa_live_results_basketball_ht.json").read_text(encoding="utf-8"))
    ev = json.loads((FX / "iddaa_event_live_basketball_ht.json").read_text(encoding="utf-8"))["data"]
    live = parse_live(res)
    assert [x["live_state"] for x in live] == ["DA", "1Y"]
    odds = parse_halftime_odds(ev, "basketball")
    assert odds["live_ms_1"] > 1 and odds["live_ms_2"] > 1 and odds["live_ou_lines"]
    # sonuç beslemesi: yalnızca devre arasındaki maç HT sayılır
    assert [r["home"] for r in parse_results(res) if r["status"] == "HT"] == [live[0]["home"]]
    for x in live:  # arşivde bu maçlar bültenden zaten var
        conn.execute("""INSERT INTO matches (match_id, match_key, source, sport, league, kickoff_utc, home, away,
            status, locked, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,'SCHEDULED',1,'x','x')""",
                     (x["match_id"], "k" + x["match_id"], "iddaa", "basketball", "L",
                      x["kickoff"].replace("+00:00", "Z"), x["home"], x["away"]))
    live[0]["ht_odds"] = odds
    live[1]["ht_odds"] = {"live_ms_1": 9.9}   # 1. yarıda gelen oran yazılmamalı
    at = datetime(2026, 12, 30, 18, 5, tzinfo=timezone.utc)
    apply_feed(conn, Feed("live", at, live, update_only=True), "iddaa", 0, 0.5, RunReport("t"))
    a = conn.execute("SELECT * FROM matches WHERE match_id=?", (live[0]["match_id"],)).fetchone()
    b = conn.execute("SELECT * FROM matches WHERE match_id=?", (live[1]["match_id"],)).fetchone()
    assert a["live_state"] == "DA" and a["live_ms_1"] == odds["live_ms_1"] and a["ht_odds_at"]
    assert b["live_state"] == "1Y" and b["live_ms_1"] is None
    # 2. yarı başladı, pazar askıda -> son devre arası oranı korunur
    live[0]["live_state"], live[0]["ht_odds"] = "2Y", {}
    apply_feed(conn, Feed("live", at, live[:1], update_only=True), "iddaa", 0, 0.5, RunReport("t"))
    a = conn.execute("SELECT * FROM matches WHERE match_id=?", (live[0]["match_id"],)).fetchone()
    assert a["live_state"] == "2Y" and a["live_ms_1"] == odds["live_ms_1"]


def test_prematch_second_half_result_real_fixture(conn):
    """Maç öncesi '2. Yarı Sonucu' (iddaa 2_36) gerçek detaydan okunur ve h2_pre'ye yazılır."""
    import json
    from datetime import datetime, timezone
    from iddaa_arsiv.models import unpack_scores
    from iddaa_arsiv.providers.iddaa import parse_bulletin
    js = json.loads((FX / "iddaa_event_detail_football_2y.json").read_text(encoding="utf-8"))
    ev = js["data"]
    want = {"1": None, "x": None, "2": None}
    for m in ev["m"]:
        if m["st"] == 36:
            want = {{"1": "1", "0": "x", "2": "2"}[o["n"]]: o["odd"] for o in m["o"]}
    at = datetime.fromtimestamp(ev["d"] - 3600, tz=timezone.utc)
    recs = parse_bulletin({"isSuccess": True, "data": {"events": [ev]}}, {}, at)
    _apply(conn, recs, at)
    row = conn.execute("SELECT h2_pre FROM matches").fetchone()
    assert unpack_scores(row["h2_pre"]) == want and all(want.values())


def test_halftime_football_real_fixture():
    """Gerçek futbol devre arası (Benfica B - Sporting B, İY 0-1, 30.12.2026): değerler iddaa
    ekranıyla karşılaştırıldı (MS 3.79/2.67/1.61, 2. Yarı 1.62/2.57/3.93, 2.5 Alt 1.64 Üst 1.54)."""
    import json
    from iddaa_arsiv.models import unpack_lines
    from iddaa_arsiv.providers.iddaa import parse_halftime_odds
    ev = json.loads((FX / "iddaa_event_live_football_ht.json").read_text(encoding="utf-8"))["data"]
    o = parse_halftime_odds(ev, "football")
    assert {"live_ms_1", "live_ms_x", "live_ms_2", "h2_1", "h2_x", "h2_2", "live_ou_lines"} <= set(o)
    assert all(v > 1.0 for k, v in o.items() if k != "live_ou_lines")
    lines = unpack_lines(o["live_ou_lines"])
    assert lines and all((v.get("under") or 2) > 1.0 for v in lines.values())
