"""Pure functions: Egnyte events to what has to be listed again or removed.

An event names paths as they were at that moment. Folders are listed only after the last event
was read, so a path that no longer exists then was moved or deleted by a later event, which
brings its own work.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.egnyte.normalizer import is_shared
from app.domains.connectors.providers.egnyte.state import Frame, SyncState


def _within(path: str, folder: str) -> bool:
    """``path`` is ``folder`` or below it. Egnyte paths ignore upper and lower case."""
    path, folder = path.casefold().rstrip("/"), folder.casefold().rstrip("/")
    return path == folder or path.startswith(f"{folder}/")


def _chosen(state: SyncState, path: str) -> bool:
    return is_shared(path) and any(_within(path, root) for root in state.paths.values())


def _mark(state: SyncState, path: str, *, deep: bool) -> None:
    """List ``path`` again, unless a marked folder covers it already."""
    for frame in state.pending:
        same = _within(path, frame.ref) and _within(frame.ref, path)
        if (frame.deep and _within(path, frame.ref)) or (same and not deep):
            return
    if deep:
        state.pending = [frame for frame in state.pending if not _within(frame.ref, path)]
    state.pending.append(Frame(path, deep))


def _text(data: Mapping[str, Any], name: str) -> str:
    value = data.get(name)
    return value.rstrip("/") if isinstance(value, str) else ""


def apply_event(state: SyncState, event: Mapping[str, Any]) -> str | None:
    """Notes what ``event`` changes in ``state``; returns the id of a file that is gone."""
    data = event.get("data")
    if not isinstance(data, dict):
        state.stale = True
        return None
    target, source = _text(data, "target_path"), _text(data, "source_path")
    if event.get("type") == "permission_change":
        _permissions(state, target)
        return None
    action = event.get("action")
    if data.get("is_folder") is True:
        _folder(state, action, source, target, data)
        return None
    return _file(state, action, source, target, data)


def _permissions(state: SyncState, path: str) -> None:
    """Everything below inherits, so all of it is read again."""
    if _chosen(state, path):
        _mark(state, path, deep=True)
    for root in list(state.paths.values()):
        if path and _within(root, path):
            _mark(state, root, deep=True)


def _folder(
    state: SyncState, action: object, source: str, target: str, data: Mapping[str, Any]
) -> None:
    old = target if action == "delete" and not source else source
    if action in ("delete", "move"):
        moved = action == "move" and is_shared(target)
        for root_id, root in list(state.paths.items()):
            if not old or not _within(root, old):
                continue
            # A chosen folder, or one above it, was moved, renamed, or deleted.
            if moved:
                state.paths[root_id] = target + root[len(old) :]
                _mark(state, state.paths[root_id], deep=True)
            else:
                state.stale = True
        ids = {data.get("source_group_id"), data.get("target_group_id")} - {None, ""}
        same = len(ids) < 2
        if _chosen(state, old) and not (moved and _chosen(state, target) and same):
            # Egnyte names only the folder, not the files that went with it.
            state.stale = True
    if action != "delete" and _chosen(state, target):
        _mark(state, target, deep=True)


def _file(
    state: SyncState, action: object, source: str, target: str, data: Mapping[str, Any]
) -> str | None:
    target_id, source_id = data.get("target_group_id"), data.get("source_group_id")
    if action == "delete":
        if not _chosen(state, target or source):
            return None
        gone = target_id or source_id
    else:
        stays = _chosen(state, target)
        if stays:
            _mark(state, target.rpartition("/")[0], deep=False)
        if action != "move" or not _chosen(state, source):
            return None
        gone = source_id or target_id
        if stays and gone == (target_id or source_id):
            return None
    if not isinstance(gone, str) or not gone:
        state.stale = True
        return None
    return gone
