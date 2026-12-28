"""Pure functions: who can open a recording, as far as Zoom tells.

Zoom's API names no person a recording is shared with. It has only link settings
(``share_recording``: publicly, internally, none), and a link is not a list of readers. So the
host is the only reader, and a shared link never opens a transcript to more people in Rudix.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess


def host_access(me: Mapping[str, Any], meeting: Mapping[str, Any]) -> ItemAccess:
    """The connected person when they are the host; closed for everything unclear."""
    user_id = str(me.get("id") or "")
    if not user_id or meeting.get("host_id") != user_id or me.get("status") != "active":
        return ItemAccess.unknown()
    # Without a verified address the person is known to Zoom only, so nobody matches.
    verified = me.get("verified") == 1
    email = str(me.get("email") or "") if verified else ""
    return ItemAccess.restricted([AccessPrincipal.user(user_id, email or None)])
