"""Who can read an object: S3 does not say, so every item is closed.

A bucket has no list of people. Reading it is decided by IAM policies of users and roles, the
bucket policy, access points, and organization rules together, for AWS identities that have no
verified address. The read-only key Rudix uses may not read any of these, and a part of them would
be a wrong answer. Even a bucket that is open to the internet is not reported as public here.
"""

from __future__ import annotations

from app.domains.connectors.schemas.access import ItemAccess


def object_access() -> ItemAccess:
    return ItemAccess.unknown()
