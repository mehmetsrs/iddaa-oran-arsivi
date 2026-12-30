from .base import Feed, Provider
from .iddaa import FileReplayProvider, IddaaProvider

REGISTRY = {"iddaa": IddaaProvider}


def build_providers(settings) -> list[Provider]:
    out = []
    for name in settings.providers:
        cls = REGISTRY.get(name)
        if cls is None:
            raise ValueError(f"Bilinmeyen provider: {name} (mevcut: {', '.join(REGISTRY)})")
        out.append(cls(settings))
    return out


__all__ = ["Feed", "Provider", "IddaaProvider", "FileReplayProvider", "REGISTRY", "build_providers"]
