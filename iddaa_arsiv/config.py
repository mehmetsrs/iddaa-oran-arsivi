"""Ayarlar: ortam değişkenleri + (varsa) .env dosyası. Harici bağımlılık yok."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path | None = None) -> None:
    """Basit .env okuyucu. Zaten tanımlı ortam değişkenlerini EZMEZ."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Settings:
    db_path: Path = field(default_factory=lambda: ROOT / "data" / "iddaa_arsiv.sqlite")
    export_dir: Path = field(default_factory=lambda: ROOT / "data" / "exports")
    site_dir: Path = field(default_factory=lambda: ROOT / "docs")   # telefon sitesi (GitHub Pages)
    backup_dir: Path = field(default_factory=lambda: ROOT / "data" / "backups")
    providers: list[str] = field(default_factory=lambda: ["iddaa"])
    sportsbook_base: str = "https://sportsbookv2.iddaa.com/sportsbook"
    statistics_base: str = "https://statisticsv2.iddaa.com"
    results_lookback_days: int = 2
    football_ou_line: float = 2.5
    football_ht_ou_line: float = 1.5
    detail_window_minutes: int = 150   # başlamasına bu kadar dk kalan maçların detayını çek
    detail_max_per_run: int = 80
    halftime_max_per_run: int = 60      # devre arasındaki maç başına canlı oran isteği
    http_timeout: float = 20.0
    http_max_retries: int = 4
    http_backoff_base: float = 2.0
    http_min_interval: float = 2.0
    lock_minutes_before: int = 0
    max_invalid_ratio: float = 0.5
    min_sample_warn: int = 50
    min_sample_critical: int = 20
    log_level: str = "INFO"


def get_settings() -> Settings:
    load_dotenv()
    e = os.environ
    s = Settings()

    def path(name: str, default: Path) -> Path:
        v = e.get(name)
        if not v:
            return default
        p = Path(v)
        return p if p.is_absolute() else ROOT / p

    def num(name: str, default, cast):
        try:
            return cast(e[name]) if e.get(name) else default
        except ValueError:
            return default

    s.db_path = path("DB_PATH", s.db_path)
    s.export_dir = path("EXPORT_DIR", s.export_dir)
    s.site_dir = path("SITE_DIR", s.site_dir)
    s.halftime_max_per_run = int(os.environ.get("HALFTIME_MAX_PER_RUN", s.halftime_max_per_run))
    s.backup_dir = path("BACKUP_DIR", s.backup_dir)
    if e.get("PROVIDERS"):
        s.providers = [x.strip() for x in e["PROVIDERS"].split(",") if x.strip()]
    s.sportsbook_base = e.get("IDDAA_SPORTSBOOK_BASE", s.sportsbook_base).rstrip("/")
    s.statistics_base = e.get("IDDAA_STATISTICS_BASE", s.statistics_base).rstrip("/")
    s.results_lookback_days = num("RESULTS_LOOKBACK_DAYS", s.results_lookback_days, int)
    s.football_ou_line = num("FOOTBALL_OU_LINE", s.football_ou_line, float)
    s.football_ht_ou_line = num("FOOTBALL_HT_OU_LINE", s.football_ht_ou_line, float)
    s.detail_window_minutes = num("DETAIL_WINDOW_MINUTES", s.detail_window_minutes, int)
    s.detail_max_per_run = num("DETAIL_MAX_PER_RUN", s.detail_max_per_run, int)
    s.http_timeout = num("HTTP_TIMEOUT", s.http_timeout, float)
    s.http_max_retries = num("HTTP_MAX_RETRIES", s.http_max_retries, int)
    s.http_backoff_base = num("HTTP_BACKOFF_BASE", s.http_backoff_base, float)
    s.http_min_interval = num("HTTP_MIN_INTERVAL", s.http_min_interval, float)
    s.lock_minutes_before = num("LOCK_MINUTES_BEFORE", s.lock_minutes_before, int)
    s.max_invalid_ratio = num("MAX_INVALID_RATIO", s.max_invalid_ratio, float)
    s.min_sample_warn = num("MIN_SAMPLE_WARN", s.min_sample_warn, int)
    s.min_sample_critical = num("MIN_SAMPLE_CRITICAL", s.min_sample_critical, int)
    s.log_level = e.get("LOG_LEVEL", s.log_level)
    return s
