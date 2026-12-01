"""Shows which sources the settings configure, their limits and the jobs' clocks. No network.

python -m app.check
"""

from app.config import get_settings
from app.sources.factory import build_sources


def main() -> None:
    s = get_settings()
    sources = build_sources(s)
    configured = set(sources.configured())
    print(f"Run mode: {s.run_mode}   Airlines: {', '.join(s.airlines)}\n")
    for name, bucket in sources.budget.snapshot().items():
        status = "configured" if name in configured else "no key"
        print(f"  {name:<9} {status:<11} limit {bucket['limit']:g} {bucket['unit']}/"
              f"{bucket['period']}")  # fmt: skip
    print(f"\n  listing  every {s.listing_every_minutes} min (FR24)")
    print(f"  snapshot every {s.snapshot_every_minutes} min (Wingbits)")
    print(f"  watch    every {s.watch_every_minutes} min (Wingbits, watched flights only)")
    print(f"  closure  daily after {s.closure_hour_utc:02d}:00 UTC, "
          f"at most {s.closure_max_credits} FR24 credits")  # fmt: skip


if __name__ == "__main__":
    main()
