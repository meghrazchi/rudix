"""Remember which rerank models are known to cut the answer at the output cap.

The default rerank prompt asks for more output than its cap allows. A server that ignores the
cap answers in full; one that enforces it cuts every answer, which is paid for, waited for and
then rejected. Once a provider has cut such a batch, the next ones would end the same way, so
the reranker keeps the vector order at once, which is the result it had anyway.

Only a cut that the provider reported on a batch that cannot fit is remembered: per
organization (the same provider key may mean another server elsewhere), provider and model,
in this process, for an hour, so that a changed provider is tried again.
"""

from __future__ import annotations

from collections import OrderedDict
from time import monotonic
from uuid import UUID

_KEEP_SECONDS = 3600.0
_MAX_ENTRIES = 256

Route = tuple[UUID, str, str]


class OutputCapMemory:
    def __init__(self) -> None:
        self._cut_at: OrderedDict[Route, float] = OrderedDict()

    def remember(self, route: Route) -> None:
        self._cut_at[route] = monotonic()
        self._cut_at.move_to_end(route)
        if len(self._cut_at) > _MAX_ENTRIES:
            self._cut_at.popitem(last=False)

    def is_cut(self, route: Route) -> bool:
        cut_at = self._cut_at.get(route)
        if cut_at is None:
            return False
        if monotonic() - cut_at < _KEEP_SECONDS:
            return True
        del self._cut_at[route]
        return False
