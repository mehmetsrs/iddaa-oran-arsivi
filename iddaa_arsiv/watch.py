"""Sürekli takip döngüsü: maça yaklaştıkça sıklaşan çekim + düzenli git commit.

    python -m iddaa_arsiv watch --minutes 340 --git-push

Aralık (her turdan sonra yeniden hesaplanır):
    20 dk içinde başlayacak maç varsa      -> 90 sn   (kapanış oranı başlama anına en yakın)
    75 dk içinde başlayacak maç varsa      -> 3 dk
    oynanmakta olan maç varsa (İY / MS)    -> 3 dk    (devre ve maç sonu skorları hemen düşsün)
    aksi halde                             -> 10 dk
--minutes 0 tek tur çalışır (private repo / az kota modu).
"""
from __future__ import annotations

import logging
import subprocess
import time
from datetime import timedelta
from pathlib import Path

from . import db as dbm
from .collector import collect
from .config import ROOT
from .export import export_recent
from .site import build_site
from .models import to_iso, utcnow
from .providers import build_providers

log = logging.getLogger(__name__)


def next_interval(conn, now) -> int:
    def exists(sql, *args):
        return conn.execute(sql, args).fetchone() is not None

    # devre arası: oranlar her turda yenilenir; ilk yarısı 30+ dk süren maçta devre arası yakındır
    if exists("SELECT 1 FROM matches WHERE live_state='DA' AND kickoff_utc > ? LIMIT 1",
              to_iso(now - timedelta(hours=4))) or \
            exists("SELECT 1 FROM matches WHERE live_state='1Y' AND kickoff_utc <= ? AND kickoff_utc > ? LIMIT 1",
                   to_iso(now - timedelta(minutes=30)), to_iso(now - timedelta(hours=3))):
        return 90
    soon20 = to_iso(now + timedelta(minutes=20))
    soon75 = to_iso(now + timedelta(minutes=75))
    nowi = to_iso(now)
    if exists("SELECT 1 FROM matches WHERE status='SCHEDULED' AND kickoff_utc > ? AND kickoff_utc <= ? LIMIT 1",
              nowi, soon20):
        return 90
    live_from = to_iso(now - timedelta(minutes=150))
    if exists("SELECT 1 FROM matches WHERE status='SCHEDULED' AND kickoff_utc > ? AND kickoff_utc <= ? LIMIT 1",
              nowi, soon75) or \
            exists("SELECT 1 FROM matches WHERE status!='FINISHED' AND kickoff_utc <= ? AND kickoff_utc > ? "
                   "LIMIT 1", nowi, live_from):
        return 180
    return 600


def _git(*args, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def commit_and_push(export_dir: Path, message: str, repo: Path = ROOT, extra: tuple = ()) -> bool:
    for d in (export_dir, *extra):
        if Path(d).exists():
            _git("add", "-A", Path(d).resolve().relative_to(repo.resolve()).as_posix(), cwd=repo)
    if _git("diff", "--cached", "--quiet", cwd=repo).returncode == 0:
        return False
    if _git("commit", "-q", "-m", message, cwd=repo).returncode != 0:
        log.error("git commit başarısız")
        return False
    for attempt in range(3):
        _git("pull", "-q", "--rebase", "--autostash", cwd=repo)
        r = _git("push", "-q", cwd=repo)
        if r.returncode == 0:
            return True
        log.warning("git push başarısız (%d/3): %s", attempt + 1, r.stderr.strip()[:300])
        time.sleep(10 * (attempt + 1))
    return False


def watch(settings, minutes: float, git_push: bool = False, commit_every: float = 10,
          sleep=time.sleep) -> int:
    providers = build_providers(settings)  # aynı nesneler: turlar arası hafıza korunur
    deadline = time.monotonic() + minutes * 60
    last_commit = time.monotonic()
    turns = ok_turns = 0
    while True:
        turns += 1
        reports = collect(settings, providers)
        ok_turns += any(r.ok for r in reports)
        for r in reports:
            log.info("[tur %d] %s ok=%s alınan=%d işlenen=%d snapshot=%d hata=%d", turns, r.provider, r.ok,
                     r.fetched, r.upserted, r.snapshots, len(r.errors))
        conn = dbm.connect(settings.db_path)
        try:
            export_recent(conn, settings.export_dir)
            try:
                build_site(conn, settings.site_dir)
            except Exception:  # site verisi arşivi asla durdurmasın
                log.exception("Site verisi yazılamadı")
            interval = next_interval(conn, utcnow())
            live_now = conn.execute("SELECT 1 FROM matches WHERE live_state IN ('1Y','2Y') AND live_at > ? "
                                    "AND status != 'FINISHED' LIMIT 1",
                                    (to_iso(utcnow() - timedelta(minutes=20)),)).fetchone() is not None
            at_ht = conn.execute("SELECT 1 FROM matches WHERE live_state='DA' AND kickoff_utc > ? LIMIT 1",
                                 (to_iso(utcnow() - timedelta(hours=4)),)).fetchone() is not None
        finally:
            conn.close()
        remaining = deadline - time.monotonic()
        last_turn = minutes <= 0 or remaining <= interval + 30
        # devre arasında site 3 dk'da bir güncellensin (devre arası ~15 dk sürer)
        # canlı maç varken skorlar sitede taze kalsın: 5 dk; devre arasında 3 dk
        every = min(commit_every, 3) if at_ht else (min(commit_every, 5) if live_now else commit_every)
        if git_push and (time.monotonic() - last_commit >= every * 60 or last_turn):
            if commit_and_push(settings.export_dir, f"arşiv: {utcnow():%Y-%m-%d %H:%M} UTC",
                               extra=(settings.site_dir / "data",)):
                log.info("Arşiv GitHub'a gönderildi.")
            last_commit = time.monotonic()
        if last_turn:
            break
        log.info("Sonraki tur %d sn sonra.", interval)
        sleep(interval)
    print(f"Takip bitti: {turns} tur, {ok_turns} başarılı.")
    return 0 if ok_turns else 3
