"""What a delta must know of the run before: the folders and people then.

Most changes of folders and people need no full pass. A new folder is read as a whole, a project
that is shared with others now is read again, and a new person changes no stored item. Only what
can take readers or items away without any task changing asks for a full pass.

Kept in the cursor as short digests of fixed width, so an account with thousands of folders and
people still has a small cursor, and it holds no ids and no addresses.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass

from app.domains.connectors.providers.wrike.reader import Scope

_WIDTH = 8


@dataclass(frozen=True)
class Difference:
    # New folders that are in no other new one: everything in them is read.
    added: tuple[str, ...]
    # Folders that are new or have other readers.
    touched: tuple[str, ...]


def _short(*values: object) -> str:
    digest = hashlib.sha256(json.dumps(values).encode()).digest()
    return base64.b64encode(digest[:6]).decode()


def _cut(value: str, width: int) -> Iterator[str]:
    return (value[start : start + width] for start in range(0, len(value), width))


def people_state(scope: Scope) -> str:
    """Everybody who can be named as a reader, with the address that opens items to them."""
    directory = scope.tree.directory
    found = [_short(scope.account_id, key, who.email) for key, who in directory.people.items()]
    found += [_short(scope.account_id, "group", key) for key in directory.groups]
    return "".join(sorted(found))


def _folders(scope: Scope) -> dict[str, tuple[str, str]]:
    """Digest of a folder -> its id, and a digest of what its readers depend on."""
    tree = scope.tree
    found = {}
    for folder in tree.folders.values():
        if folder.live:
            readers = [folder.shared, tree.spaces.get(folder.id)]
            # Only while sharing flows down do the folders above count.
            above = folder.parents if tree.inherit else ()
            key = _short(scope.account_id, folder.id, folder.id in scope.inside)
            found[key] = (folder.id, _short(readers, above))
    return found


def folders_state(scope: Scope) -> str:
    return "".join(sorted(key + state for key, (_, state) in _folders(scope).items()))


def compare(scope: Scope, people: object, folders: object) -> Difference | None:
    """What changed since a stored state; None when only a full pass can show it all."""
    if not isinstance(people, str) or not isinstance(folders, str):
        return None
    if not set(_cut(people, _WIDTH)) <= set(_cut(people_state(scope), _WIDTH)):
        return None  # somebody was deactivated or removed, or has another address
    before = {entry[:_WIDTH]: entry[_WIDTH:] for entry in _cut(folders, 2 * _WIDTH)}
    now = _folders(scope)
    if not before.keys() <= now.keys():
        return None  # a folder was deleted or moved out: its tasks have to go
    changed = {now[key][0] for key in before if now[key][1] != before[key]}
    if changed and scope.tree.inherit:
        return None  # the readers of everything below can be others
    new = {folder for key, (folder, _) in now.items() if key not in before} & scope.inside
    parents = scope.tree.folders
    added = sorted(folder for folder in new if not new.intersection(parents[folder].parents))
    return Difference(tuple(added), tuple(sorted(new | changed)))
