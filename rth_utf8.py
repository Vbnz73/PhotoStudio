import sys
for _n in ("stdout", "stderr"):
    _s = getattr(sys, _n, None)
    if _s is not None:
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
