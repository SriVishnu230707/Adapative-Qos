"""intent_manager.py

Temporary user intent handling (Step 12)
=======================================

In the Adaptive‑QoS prototype a *user intent* is a short‑lived request that
temporarily boosts the bandwidth allocated to a specific traffic class (e.g.
`CALL`, `GAME`, …).  Intents are identified by a UUID, have a multiplier that
scales the normal target bandwidth, and automatically **expire** after a
configured time‑to‑live (TTL).

The module provides a tiny in‑memory manager that is safe to use from the
controller loop (single‑threaded) and also from a simple REST API (the API is
outside the scope of this step).

Public API
----------
```python
class IntentManager:
    def add(self, cls: str, multiplier: float, ttl_seconds: float) -> str:
        """Create a new intent for *cls* lasting *ttl_seconds* seconds.
        Returns the generated intent ID (a UUID string)."""

    def cancel(self, intent_id: str) -> bool:
        """Cancel an existing intent. Returns ``True`` if it existed."""

    def get_multiplier(self, cls: str) -> float:
        """Return the effective multiplier for *cls*.
        If one or more active intents target the class the *largest* multiplier
        wins; otherwise ``1.0`` is returned."""

    def purge_expired(self) -> None:
        """Remove intents whose expiry time has passed. Called by the controller
        before each control cycle."""
```

Implementation notes
--------------------
* Intents are stored in a dict ``self._intents`` mapping ``intent_id`` →
  ``{"class": str, "multiplier": float, "expires": float}`` where ``expires``
  is a Unix timestamp (``time.time() + ttl_seconds``).
* ``purge_expired`` is cheap – it iterates over the keys and deletes the ones
  that have elapsed.
* ``get_multiplier`` scans the remaining intents for the requested class and
  picks the highest multiplier (multiple overlapping intents are allowed).
* The manager does **not** persist intents; for a production system you would
  back them with a database or a shared cache.
"""

from __future__ import annotations
import time
import uuid
from typing import Dict, List


class IntentManager:
    """Manage temporary QoS intents.

    The manager is deliberately lightweight – it keeps everything in memory and
    expects the surrounding controller to call :meth:`purge_expired` at the
    beginning of each control cycle.
    """

    def __init__(self) -> None:
        # intent_id -> {"class": str, "multiplier": float, "expires": float}
        self._intents: Dict[str, Dict[str, object]] = {}

    # ---------------------------------------------------------------------
    def add(self, cls: str, multiplier: float, ttl_seconds: float) -> str:
        """Create a new intent.

        Parameters
        ----------
        cls: str
            Traffic class the intent applies to (e.g. ``"CALL"``).
        multiplier: float
            Scaling factor for the target bandwidth (``1.0`` = no change).
        ttl_seconds: float
            How long the intent stays active.

        Returns
        -------
        str
            The generated UUID string that identifies the intent.
        """
        intent_id = str(uuid.uuid4())
        expires = time.time() + ttl_seconds
        self._intents[intent_id] = {"class": cls, "multiplier": multiplier, "expires": expires}
        return intent_id

    # ---------------------------------------------------------------------
    def cancel(self, intent_id: str) -> bool:
        """Cancel an existing intent.

        Returns ``True`` if the intent existed and was removed, ``False`` if the
        ID was unknown.
        """
        return self._intents.pop(intent_id, None) is not None

    # ---------------------------------------------------------------------
    def purge_expired(self) -> None:
        """Delete intents whose expiry time has passed.
        Called by the adaptive controller once per cycle.
        """
        now = time.time()
        expired = [iid for iid, data in self._intents.items() if data["expires"] <= now]
        for iid in expired:
            del self._intents[iid]

    # ---------------------------------------------------------------------
    def get_multiplier(self, cls: str) -> float:
        """Return the effective multiplier for *cls*.

        If multiple active intents target the same class the *largest* multiplier
        is used – this matches the idea of giving the most aggressive priority
        precedence.
        """
        multipliers: List[float] = [
            data["multiplier"] for data in self._intents.values() if data["class"] == cls
        ]
        return max(multipliers) if multipliers else 1.0

    # ---------------------------------------------------------------------
    def snapshot(self) -> Dict[str, Dict[str, object]]:
        """Return a shallow copy of the current intent dictionary (for debugging)."""
        return dict(self._intents)

# --------------------------------------------------------------------------
# Simple self‑test when the module is executed directly.
# --------------------------------------------------------------------------
if __name__ == "__main__":
    im = IntentManager()
    iid = im.add("CALL", 1.5, 2.0)
    print(f"Created intent {iid} – multiplier={im.get_multiplier('CALL')}")
    time.sleep(3)
    im.purge_expired()
    print(f"After expiry – multiplier={im.get_multiplier('CALL')}")
"""
