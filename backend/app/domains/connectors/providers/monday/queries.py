"""Every question this connector asks monday.com, as fixed text.

Values travel as variables, never inside the text. ``Query`` refuses anything but one plain
query, so a mutation cannot be sent. Checked against the public schema of API version 2026-10.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

API_VERSION = "2026-10"
# Items ask for this many comments at once; an item with more is read again on its own.
UPDATES_WITH_ITEM = 25
UPDATES_PER_PAGE = 100
SCAN_ROWS = 100
SCAN_LOGS = 1000
PEOPLE_PER_PAGE = 200
MAX_IDS = 100
_WRITES = re.compile(r"\b(?:mutation|subscription)\b")


@dataclass(frozen=True)
class Query:
    text: str

    def __post_init__(self) -> None:
        if not self.text.startswith("query ") or _WRITES.search(self.text):
            raise ValueError("only queries may be sent to monday.com")


_PERSON = "fragment Person on User { id email status is_email_confirmed }\n"
_ME = "me { account { tier is_during_trial } }"
_BOARD = (
    _PERSON
    + """fragment BoardFields on Board {
  id name state type board_kind workspace_id
  workspace { id kind }
  owners { ...Person }
  subscribers { ...Person }
  team_owners(limit: 100) { id }
  team_subscribers(limit: 100) { id }
  columns { id title type }
  groups { id title }
}
"""
)
_ASSET = "id name file_size created_at url"
_UPDATE = f"""fragment UpdateFields on Update {{
  id text_body created_at
  creator {{ name }}
  assets @include(if: $files) {{ {_ASSET} }}
  replies {{
    id text_body created_at
    creator {{ name }}
    assets @include(if: $files) {{ {_ASSET} }}
  }}
}}
"""
_ITEM = (
    _UPDATE
    + f"""fragment ItemFields on Item {{
  id name state url updated_at
  board {{ id name }}
  group {{ id title }}
  parent_item {{ id }}
  column_values {{
    id type text
    column {{ title }}
    ... on DocValue @include(if: $docs) {{ file {{ object_id }} }}
    ... on FileValue @include(if: $docs) {{ files {{ ... on FileDocValue {{ object_id }} }} }}
  }}
  subitems {{ id name column_values {{ id type text column {{ title }} }} }}
  updates(limit: {UPDATES_WITH_ITEM}) @include(if: $updates) {{ ...UpdateFields }}
  assets @include(if: $files) {{ {_ASSET} }}
}}
"""
)
_PARTS = "$updates: Boolean!, $docs: Boolean!, $files: Boolean!"

KINDS = Query(
    "query Kinds($ids: [ID!]!) {"
    f" boards(ids: $ids, state: all, limit: {MAX_IDS}) {{ id state type }} }}"
)
BOARDS_TO_CHOOSE = Query(
    """query BoardsToChoose($limit: Int!, $page: Int!) {
  boards(
    limit: $limit, page: $page, order_by: created_at, hierarchy_types: [classic, multi_level]
  ) { id name type board_kind url workspace { name } }
}"""
)
BOARD = Query(
    f"query Board($ids: [ID!]!) {{ {_ME} boards(ids: $ids, state: all) {{ ...BoardFields }} }}\n"
    + _BOARD
)
BOARD_ITEMS = Query(
    f"""query BoardItems($ids: [ID!]!, $limit: Int!, {_PARTS}) {{
  {_ME}
  boards(ids: $ids, state: all) {{
    ...BoardFields
    items_page(limit: $limit) {{ cursor items {{ ...ItemFields }} }}
  }}
}}
"""
    + _BOARD
    + _ITEM
)
MORE_ITEMS = Query(
    f"""query MoreItems($cursor: String!, $limit: Int!, {_PARTS}) {{
  next_items_page(cursor: $cursor, limit: $limit) {{ cursor items {{ ...ItemFields }} }}
}}
"""
    + _ITEM
)
ITEMS = Query(
    f"query Items($ids: [ID!]!, {_PARTS}) {{"
    f" items(ids: $ids, limit: {MAX_IDS}) {{ ...ItemFields }} }}\n" + _ITEM
)
ITEM_UPDATES = Query(
    f"""query ItemUpdates($ids: [ID!]!, $page: Int!, $files: Boolean!) {{
  items(ids: $ids) {{
    id updates(limit: {UPDATES_PER_PAGE}, page: $page) {{ ...UpdateFields }}
  }}
}}
"""
    + _UPDATE
)
CHANGES = Query(
    f"""query Changes($ids: [ID!]!, $from: ISO8601DateTime!, $since: String!) {{
  {_ME}
  boards(ids: $ids, state: all) {{
    ...BoardFields
    items_page(
      limit: {SCAN_ROWS}
      query_params: {{ order_by: [{{ column_id: "__last_updated__", direction: desc }}] }}
    ) {{ items {{ id updated_at }} }}
    updates(limit: {SCAN_ROWS}) {{ item_id created_at updated_at replies {{ id }} }}
    activity_logs(from: $from, limit: {SCAN_LOGS}) {{ event data }}
  }}
  replies(board_ids: $ids, created_at_from: $since, limit: {SCAN_ROWS}) {{ id }}
}}
"""
    + _BOARD
)
OLDER_UPDATES = Query(
    f"""query OlderUpdates($ids: [ID!]!, $page: Int!) {{
  boards(ids: $ids) {{ updates(limit: {SCAN_ROWS}, page: $page) {{ item_id replies {{ id }} }} }}
}}"""
)
DOCS = Query(
    f"""query Docs($ids: [ID!]!) {{
  {_ME}
  docs(object_ids: $ids, limit: {MAX_IDS}) {{ id object_id name url updated_at }}
  boards(ids: $ids, state: all, limit: {MAX_IDS}) {{ ...BoardFields }}
}}
"""
    + _BOARD
)
DOC_ID = Query("query DocId($ids: [ID!]!) { docs(object_ids: $ids) { id object_id name } }")
DOC_TEXT = Query(
    "query DocText($id: ID!) { export_markdown_from_doc(docId: $id) { success markdown } }"
)
# Kept with a connection: which monday.com account it reads.
ACCOUNT_KEY = "monday_account_id"
OWN_ACCOUNT = Query("query OwnAccount { me { id status account { id } } }")
FILE = Query("query File($ids: [ID!]!) { assets(ids: $ids) { id name file_size public_url } }")
TEAM_PEOPLE = Query(
    f"""query TeamPeople($ids: [ID!]!, $page: Int!) {{
  teams(ids: $ids) {{ id users(limit: {PEOPLE_PER_PAGE}, page: $page) {{ ...Person }} }}
}}
"""
    + _PERSON
)
WORKSPACE_PEOPLE = Query(
    f"""query WorkspacePeople($ids: [ID!]!, $page: Int!) {{
  workspaces(ids: $ids) {{
    id
    owners_subscribers(limit: {PEOPLE_PER_PAGE}, page: $page) {{ ...Person }}
    users_subscribers(limit: {PEOPLE_PER_PAGE}, page: $page) {{ ...Person }}
    team_owners_subscribers(limit: {PEOPLE_PER_PAGE}, page: $page) {{ id }}
    teams_subscribers(limit: {PEOPLE_PER_PAGE}, page: $page) {{ id }}
  }}
}}
"""
    + _PERSON
)
EVERYONE = Query(
    f"""query Everyone($page: Int!) {{
  users(
    status: [ACTIVE], user_kind: {{ not_in: [GUEST] }}, limit: {PEOPLE_PER_PAGE}, page: $page
  ) {{ ...Person }}
}}
"""
    + _PERSON
)
