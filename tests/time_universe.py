# Times the universe hot paths, one at a time, so a slow or hanging step is
# identified rather than guessed at.
# Run: .\.venv\Scripts\python.exe tests\time_universe.py
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.universe import resolver, store               # noqa: E402
# Imported from the MODULE, not the package: `data.universe` re-exports `search`
# as a FUNCTION, so `from data.universe import search` binds the function and
# `search.search(...)` then raises AttributeError.
from data.universe.search import search as do_search     # noqa: E402
from data.universe.search import suggest                # noqa: E402


def timed(label, fn):
    start = time.perf_counter()
    try:
        value = fn()
        print(f"  {label:<34} {time.perf_counter() - start:7.3f}s  -> "
              f"{str(value)[:60]}")
    except Exception as exc:                        # noqa: BLE001
        print(f"  {label:<34} {time.perf_counter() - start:7.3f}s  !! "
              f"{type(exc).__name__}: {exc}")


start = time.perf_counter()
universe = store.load()
print(f"  {'load':<34} {time.perf_counter() - start:7.3f}s  -> "
      f"{len(universe) if universe else 0} listings\n")

for query in ("TCS", "VEDANTA", "HDFC", "Reliance Industries", "532540"):
    timed(f"search {query!r}", lambda q=query: do_search(universe, q, limit=3)["total"])

print()
for phrase in ("reliance", "TCS", "532540", "VEDANTA", "HDFC"):
    timed(f"resolve {phrase!r}",
          lambda p=phrase: resolver.resolve(p).get("ticker"))

print()
timed("suggest 'ZZZZNOTREAL' (typo path)",
      lambda: len(suggest(universe, "ZZZZNOTREAL", limit=5)))
timed("resolve 'ZZZZNOTREAL' (typo path)",
      lambda: resolver.resolve("ZZZZNOTREAL").get("resolved"))
print("\n  done")