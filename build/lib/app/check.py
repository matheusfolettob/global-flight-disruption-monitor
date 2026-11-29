"""Shows which sources the .env configures and their limits. Makes no network call.

python -m app.check
"""

from app.config import get_settings
from app.sources.factory import build_sources


def main() -> None:
    settings = get_settings()
    sources = build_sources(settings)
    configured = set(sources.configured())
    print(f"Run mode: {settings.run_mode}   Airlines: {', '.join(settings.airlines)}\n")
    for name, bucket in sources.budget.snapshot().items():
        status = "configured" if name in configured else "no key"
        print(f"  {name:<9} {status:<11} limit {bucket['limit']:g} {bucket['unit']}/"
              f"{bucket['period']}")  # fmt: skip
    print(f"\n  OpenSky area: {settings.opensky_area or 'whole world'}")
    print(f"  Wingbits area: {settings.wingbits_area}")


if __name__ == "__main__":
    main()
