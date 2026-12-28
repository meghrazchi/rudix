"""Writes ``docs/CONNECTORS.md`` and the connector table of ``README.md`` from the registry.

    make connector-catalog

Names, sign-in, and access come from the code of the connectors. Only the group of a connector
and the sentence on what can be searched are kept here; rendering fails when one is missing.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.services.provider_registry import default_provider_registry

ROOT = Path(__file__).parents[3]
PAGE = ROOT / "docs" / "CONNECTORS.md"
README = ROOT / "README.md"
PAGES = ROOT / "docs" / "connectors"
_PACKAGES = ROOT / "backend" / "app" / "domains" / "connectors" / "providers"
_START, _END = "<!-- connectors:start -->", "<!-- connectors:end -->"

# What can be searched, by purpose. "Optional" is off until an administrator turns it on.
GROUPS: dict[str, dict[str, str]] = {
    "Files and storage": {
        "amazon_s3": "Documents in one bucket or folder",
        "azure_blob_storage": "Documents in the chosen containers",
        "box": "Documents in the chosen folders",
        "docusign": "Completed envelopes and their documents",
        "dropbox": "Documents in the chosen folders",
        "egnyte": "Documents in the chosen shared folders",
        "google_cloud_storage": "Documents in one bucket or folder",
        "google_drive": "Google Docs, Sheets, and Slides, and PDF, Word, and text files",
        "microsoft-sharepoint-onedrive": (
            "Word, Excel, PowerPoint, PDF, and text files of the chosen sites and folders"
        ),
    },
    "Documents and wikis": {
        "coda": "Pages and table rows of the chosen docs",
        "confluence": "Pages of the chosen spaces",
        "contentful": "Published entries of the chosen content types; files optional",
        "gitbook": "Pages of the chosen spaces and collections",
        "guru": "Published cards of the chosen collections",
        "notion": "Chosen pages and databases with everything below them",
    },
    "Projects and tasks": {
        "aha": "Features, epics, releases, goals, and documents; ideas optional",
        "airtable": "Records and attached files of the chosen bases",
        "asana": "Projects, tasks with comments, and files of the chosen projects",
        "basecamp": "Messages, documents, to-dos, and files of the chosen projects",
        "clickup": "Tasks with comments and files of the chosen spaces; Docs optional",
        "jira": "Issues with comments of the chosen projects; attachments optional",
        "linear": "Issues, projects, and documents of the chosen teams",
        "monday": "Items with updates, docs, and files of the chosen boards",
        "productboard": "Products, features, objectives, and releases; notes optional",
        "shortcut": "Stories, epics, iterations, and objectives",
        "smartsheet": "Rows, discussions, and attached files of the chosen sheets",
        "trello": "Open cards with comments and files of the chosen boards",
        "wrike": "Tasks, projects, and files of the chosen locations",
    },
    "Customer support and service desk": {
        "freshdesk": "Solution articles; tickets optional",
        "freshservice": "Solution articles; tickets optional",
        "front": "Knowledge base articles; conversations of shared inboxes optional",
        "help_scout": "Docs articles; conversations of shared inboxes optional",
        "intercom": "Help center and internal articles; closed conversations optional",
        "servicenow": "Knowledge articles and incidents; problems and changes optional",
        "zendesk": "Help center articles and tickets",
    },
    "Sales and customers": {
        "dynamics_365": "Knowledge articles; cases, accounts, and opportunities optional",
        "gong": "Transcripts of recorded calls",
        "hubspot": "Companies, deals, and tickets with their notes",
        "pipedrive": "Deals, organizations, and leads with notes and files",
        "salesforce": "Knowledge articles, cases, accounts, and opportunities",
        "zoho_crm": "Deals, accounts, leads, and solutions with their notes",
    },
    "Software development": {
        "azure_devops": "Wiki pages, work items, and documentation; pull requests optional",
        "bitbucket": "Pull requests and documentation; source code optional",
        "github": "Issues, pull requests, and documentation; source code optional",
        "gitlab": "Issues, merge requests, wikis, and documentation; source code optional",
        "stack_overflow": "Questions with answers, articles, and collections",
    },
    "Messages, meetings, and forums": {
        "discourse": "Topics of the chosen categories",
        "microsoft-teams": "Posts and replies in the chosen standard channels",
        "slack": "Messages, threads, and files of the chosen channels",
        "zoom": "Transcripts of the cloud recordings of the person who signs in",
    },
    "Design and whiteboards": {
        "canva": "Text of the designs in the chosen folders",
        "figma": "Text and comments of design files",
        "miro": "Text and uploaded files of the chosen boards",
    },
    "Websites": {
        "web_pages": "Pages of a public website",
    },
}

# Chosen by docs/roadmap/CONNECTOR_EXPANSION_PLAN.md: the ranked apps, then its first wave.
POPULAR = (
    "amazon_s3",
    "confluence",
    "docusign",
    "dropbox",
    "figma",
    "github",
    "google_drive",
    "hubspot",
    "jira",
    "microsoft-sharepoint-onedrive",
    "microsoft-teams",
    "notion",
    "salesforce",
    "slack",
    "zendesk",
    "zoom",
)

_INTRO = """# Connectors

This page is generated from the code. Do not edit it; run `make connector-catalog` after a change.

A connector brings the content of another service into Rudix, so that people can search it and get
answers with citations that link back to the source. Rudix has {total} connectors.

## Good to know

- **Read only.** A connector never creates, changes, or deletes content at the source.
- **Separate organizations.** Every connection, item, and document belongs to one organization and
  is never shown to another one.
- **Permissions.** Where the source tells who may read an item, Rudix follows it for new
  connections: people find only what they may open there. Owners and admins of the organization can
  see everything that is synced. See [Who may read](#who-may-read).
- **You choose the content.** An administrator picks what is synced. Changes and deletions follow
  with later syncs; the page of each connector says when.

## Connect a source in three steps

1. **Prepare the sign-in.** For a source with OAuth, the operator of the Rudix server registers an
   app at the provider once, puts its client id and secret into `CONNECTOR_OAUTH_CLIENTS` (see
   [`.env.example`](../.env.example)), and restarts the backend. In production this setting and
   `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY` belong in a secret manager. For the other sources an
   administrator creates a key at the provider, and no app is needed.
2. **Sign in.** An owner or admin opens **Connectors** in Rudix, picks the source, and signs in or
   enters the key. Tokens and keys are stored encrypted.
3. **Choose what to sync** and start. Every other setting has a default.

The page of each connector has the scopes, the settings, and the callback address. Running and
fixing syncs is described in the [operations runbook](./17_CONNECTOR_OPERATIONS_RUNBOOK.md).

## Before you rely on a connector

- **Not yet tried with real accounts.** Every connector is tested against a simulated service that
  is written from the provider's API documentation: [what is tested](./connectors/TEST_COVERAGE.md).
  Start with a small, harmless selection, and use the
  [live check](./connectors/LIVE_CHECK.md) with an account of your own.
- **Terms of the provider.** Check them before you offer a connector to customers. These pages name
  terms to read first: {terms}.
  That a connector is not in this list does not mean that its terms were cleared.

## Who may read

The last column of the tables says whether the source tells Rudix who may read an item.

| Value | What it means in Rudix |
| --- | --- |
| Yes | Only the people who may open the item at the source find it. An item whose readers the source does not tell stays closed; with some sources, such as Wrike, that is most items at first |
| No, closed | The source does not tell. Only owners, admins, and the person who connected it find the content, until an administrator opens the source to all members; read its page before that. What the source shows to everybody can be open, such as public Azure DevOps projects |
| No, Rudix decides | The connector does not report readers. Everybody whose role may view documents finds the content; narrow it with collections and access rules |
| Public | The content is open on the internet, so everybody in the organization finds it |

People are matched by the email address the source reports. For {linked}, members can also link
their own account under **Profile, Linked accounts**. Details:
[Authorization system](./22_AUTHORIZATION_SYSTEM.md), "Source Access".

## All connectors

"Optional" content is off until an administrator turns it on.
"""
_OUTRO = """
## Build another one

[Building a connector](./39_BUILDING_A_CONNECTOR.md) describes the contract, the simulated service,
and the tests.
"""


def _all() -> dict[str, ProviderRegistration]:
    return {provider.key: provider for provider in default_provider_registry.list()}


def _by_name(keys: list[str]) -> list[str]:
    providers = _all()
    return sorted(keys, key=lambda key: providers[key].display_name.lower())


def package(key: str) -> str:
    """Name of the provider's package, and of its page."""
    return key.replace("-", "_")


def texts() -> dict[str, str]:
    """What can be searched, by key. ValueError when the groups and the registry differ."""
    keys = [key for group in GROUPS.values() for key in group]
    if sorted(keys) != sorted(_all()):
        difference = sorted(set(keys) ^ set(_all())) or "a key that is in two groups"
        raise ValueError(f"GROUPS in {Path(__file__).name} does not fit the registry: {difference}")
    return {key: text for group in GROUPS.values() for key, text in group.items()}


def sign_in(provider: ProviderRegistration) -> str:
    console = provider.app_console_url
    if provider.sign_in is None:
        return f"OAuth ([app settings]({console}))" if console else "OAuth"
    fields = ", ".join(field.title for field in provider.sign_in.fields)
    if not provider.sign_in.needs_secret:
        return f"No sign-in: {fields}"
    return f"Key: {fields} ([where to get it]({console}))" if console else f"Key: {fields}"


def readers(provider: ProviderRegistration) -> str:
    """Whether the source tells who may read, as the code of the connector uses it."""
    if not provider.reports_access:
        return "No, Rudix decides"
    files = (_PACKAGES / package(provider.key)).glob("*.py")
    code = "".join(path.read_text(encoding="utf-8") for path in files)
    if "ItemAccess.restricted(" in code:
        return "Yes"
    return "No, closed" if "ItemAccess.unknown(" in code else "Public"


def terms_pages() -> list[str]:
    """Connectors whose page has a section on the terms of the provider."""
    heading = re.compile(r"^## .*(\bterms\b|before offering)", re.IGNORECASE | re.MULTILINE)
    return [
        key
        for key in _by_name(list(_all()))
        if heading.search((PAGES / f"{package(key)}.md").read_text(encoding="utf-8"))
    ]


def _link(key: str, folder: str) -> str:
    return f"[{_all()[key].display_name}]({folder}/{package(key)}.md)"


def render() -> str:
    text_of, providers = texts(), _all()
    linked = [key for key in providers if providers[key].account_link is not None]
    names = [providers[key].display_name for key in _by_name(linked)]
    intro = _INTRO.format(
        total=len(providers),
        terms=", ".join(_link(key, "./connectors") for key in terms_pages()),
        linked=f"{', '.join(names[:-1])}, and {names[-1]}",
    )
    lines = [intro]
    for group, members in GROUPS.items():
        lines += [
            f"### {group}",
            "",
            "| Connector | What can be searched | Sign-in | Tells who may read |",
            "| --- | --- | --- | --- |",
        ]
        for key in _by_name(list(members)):
            cells = (
                _link(key, "./connectors"),
                text_of[key],
                sign_in(providers[key]),
                readers(providers[key]),
            )
            lines.append(f"| {' | '.join(cells)} |")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n" + _OUTRO


def readme_block() -> str:
    text_of = texts()
    lines = [
        _START,
        "",
        f"Rudix has {len(text_of)} read-only connectors. Some popular ones are listed here;",
        f"**[see all {len(text_of)} connectors](docs/CONNECTORS.md)**.",
        "",
        "| Source | What can be searched |",
        "| --- | --- |",
    ]
    lines += [
        f"| {_link(key, 'docs/connectors')} | {text_of[key]} |" for key in _by_name([*POPULAR])
    ]
    return "\n".join([*lines, "", _END])


def with_block(readme: str) -> str:
    """The README with a current connector table. ValueError without its two marks."""
    before, start, rest = readme.partition(_START)
    _, end, after = rest.partition(_END)
    if not start or not end:
        raise ValueError(f"README.md needs the marks {_START} and {_END}")
    return f"{before}{readme_block()}{after}"


def write() -> None:
    PAGE.write_text(render(), encoding="utf-8")
    README.write_text(with_block(README.read_text(encoding="utf-8")), encoding="utf-8")
