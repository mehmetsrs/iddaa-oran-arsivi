"""Provider arayüzü. Her provider kaynak verisini models.parse_record'un
beklediği NORMALIZE sözlüklere çevirir; veritabanına hiç dokunmaz."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Feed:
    kind: str                 # "bulletin" (maç öncesi oranlar) | "results" (skorlar)
    fetched_at: datetime      # verinin çekildiği an (UTC)
    records: list[dict] = field(default_factory=list)
    update_only: bool = False  # True: arşivde olmayan maçı yeni kayıt olarak AÇMA
    label: str = ""


class Provider:
    name = "base"

    def fetch(self, now: datetime) -> list[Feed]:  # pragma: no cover - arayüz
        raise NotImplementedError
