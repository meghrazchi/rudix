"""Who may read what was synced.

The Delivery API hands published content to whoever holds the key. It does not say which people
of the customer may read it, even when the same content is on a public website. So everything
stays closed (unknown) unless an administrator states that all members may read it.
"""

from __future__ import annotations

from app.domains.connectors.schemas.access import ItemAccess


def item_access(open_to_all: bool) -> ItemAccess:
    return ItemAccess.public() if open_to_all else ItemAccess.unknown()
