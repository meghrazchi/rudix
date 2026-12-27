"""Who can read a page: everybody, because Rudix read it as a stranger.

No request carries a sign-in or a cookie, and only public addresses are asked. A page that asks for
a sign-in is never read, so nothing here can be a page with fewer readers.
"""

from __future__ import annotations

from app.domains.connectors.schemas.access import ItemAccess


def page_access() -> ItemAccess:
    return ItemAccess.public()
