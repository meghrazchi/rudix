"""Azure Blob Storage connector: which SAS and settings are accepted. No network."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.azure_blob_storage.adapter import (
    AzureBlobStorageAdapter,
)
from app.domains.connectors.providers.azure_blob_storage.config import parse_config
from app.domains.connectors.providers.azure_blob_storage.registration import REGISTRATION
from app.domains.connectors.providers.azure_blob_storage.sas import parse_sas
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)
from tests.test_connector_azure_blob_storage_fake import (
    LATER,
    SIGNATURE,
    credential,
    full,
    listing,
    sas_url,
)

# -- the end of the key ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "ends"),
    [
        ({"se": "2999-03-01"}, datetime(2999, 3, 1, tzinfo=UTC)),
        ({"se": "2999-03-01T10:00:00Z"}, datetime(2999, 3, 1, 10, tzinfo=UTC)),
        # The key behind it ends first.
        ({"se": "2999-03-01", "ske": "2999-02-01T00:00Z"}, datetime(2999, 2, 1, tzinfo=UTC)),
    ],
)
def test_admins_can_be_told_when_the_sas_ends(changes: dict[str, str], ends: datetime) -> None:
    adapter = AzureBlobStorageAdapter()
    assert adapter.key_expires_at(credential(sas_url("docs", **changes))) == ends


# -- the SAS ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        sas_url("docs"),
        sas_url("docs").replace("?", "/?"),
        sas_url(),
        sas_url(host="exampleaccount.blob.core.usgovcloudapi.net"),
        sas_url(host="exampleaccount.blob.core.chinacloudapi.cn"),
        sas_url(host="exampleaccount.z12.blob.storage.azure.net"),
        # An account SAS for one container, without listing the containers.
        sas_url("docs", sr=None, ss="b", srt="co"),
        sas_url("docs", sp="lr", sip="198.51.100.1-198.51.100.9", ses="scope", st="2026-01-01"),
        sas_url("docs", skoid="a", sktid="b", skt="2026-01-01", ske=LATER, sks="b", skv="2022"),
    ],
)
def test_read_only_sas(url: str) -> None:
    sas = parse_sas(credential(f" {url}\n"))
    assert url.startswith(f"https://{sas.host}/")
    assert sas.container == ("docs" if "/docs" in url else None)
    assert sas.query() == url.partition("?")[2]
    assert SIGNATURE not in repr(sas) and "sig" not in repr(sas)
    # The form of the setup page accepts the same.
    assert REGISTRATION.sign_in is not None
    (field,) = REGISTRATION.sign_in.fields
    assert field.secret and re.fullmatch(field.pattern or "", url) and len(url) < field.max_length


@pytest.mark.parametrize(
    "url",
    [
        "placeholder-account-key==",
        "DefaultEndpointsProtocol=https;AccountName=exampleaccount;AccountKey=placeholder==",
        sas_url().replace("https:", "http:"),
        sas_url().partition("?")[0],
        sas_url() + "#part",
        sas_url("docs").replace("/docs", "/docs/file.txt"),
        sas_url("docs").replace("/docs", "/$web"),
        *(
            sas_url(host=host)
            for host in (
                "evil.test",
                "exampleaccount.blob.core.windows.net.evil.test",
                "evil.test/exampleaccount.blob.core.windows.net",
                "user@exampleaccount.blob.core.windows.net",
                "exampleaccount.blob.core.windows.net:8443",
                "a.b.blob.core.windows.net",
                "Exampleaccount.blob.core.windows.net",
                "ab.blob.core.windows.net",
                f"{'a' * 25}.blob.core.windows.net",
                "exampleaccount.dfs.core.windows.net",
                "exampleaccount-secondary.blob.core.windows.net",
                "127.0.0.1",
            )
        ),
    ],
)
def test_only_a_sas_url_of_azure(url: str) -> None:
    with pytest.raises(ConnectorAuthError, match="not the SAS URL") as caught:
        parse_sas(credential(url))
    assert "example" not in str(caught.value) and "evil" not in str(caught.value)


@pytest.mark.parametrize("permissions", [*"racwdxyltfmeopi", "rwl", "rld", "racwdl", "RL", "rlx"])
def test_a_sas_that_can_do_more_or_less_is_refused(permissions: str) -> None:
    for url in (sas_url("docs", sp=permissions), sas_url(sp=permissions)):
        with pytest.raises(ConnectorPermissionError, match="Read and List and no other"):
            parse_sas(credential(url))


@pytest.mark.parametrize(
    ("url", "expected", "said"),
    [
        (sas_url("docs", si="policy", sp=None, se=None), ConnectorPermissionError, "policy"),
        (sas_url("docs", rsct="text/plain"), ConnectorPermissionError, "parameters"),
        (sas_url("docs", comp="acl"), ConnectorPermissionError, "parameters"),
        (sas_url("docs", srh="x-ms-date"), ConnectorPermissionError, "parameters"),
        (sas_url("docs") + "&sp=rwdl", ConnectorPermissionError, "parameters"),
        (sas_url("docs", sig=None), ConnectorAuthError, "not complete"),
        (sas_url("docs", sig=""), ConnectorAuthError, "not complete"),
        (sas_url("docs", se="soon"), ConnectorAuthError, "not complete"),
        (sas_url("docs", se="2026-01-01"), ConnectorAuthError, "expired"),
        (sas_url("docs", ske="2026-01-01T00:00Z"), ConnectorAuthError, "expired"),
        (sas_url("a--b"), ConnectorAuthError, "container name"),
        (sas_url("docs", sr="b"), ConnectorPermissionError, "whole container"),
        (sas_url("docs", sr="d"), ConnectorPermissionError, "whole container"),
        (sas_url(sr="c", ss=None, srt=None), ConnectorPermissionError, "whole container"),
        (sas_url("docs", ss="b", srt="sco"), ConnectorPermissionError, "whole container"),
        (sas_url(ss="bfqt"), ConnectorPermissionError, "Blob service only"),
        (sas_url(ss=None), ConnectorPermissionError, "Blob service only"),
        (sas_url(srt="so"), ConnectorPermissionError, "Blob service only"),
        (sas_url(srt="scox"), ConnectorPermissionError, "Blob service only"),
        (sas_url(srt="co"), ConnectorPermissionError, "cannot list the containers"),
    ],
)
def test_other_sas_are_refused(url: str, expected: type[Exception], said: str) -> None:
    with pytest.raises(expected, match=said) as caught:
        parse_sas(credential(url))
    assert SIGNATURE not in str(caught.value) and "docs" not in str(caught.value)


@pytest.mark.parametrize("given", [{}, {"service_account_json": "x"}, credential(" ")])
def test_not_connected(given: dict[str, Any]) -> None:
    with pytest.raises(ConnectorAuthError, match="not connected"):
        parse_sas(given)


async def test_the_sas_is_added_after_error_tracking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sentry wraps ``send`` and notes the address of the request it gets."""
    noted: list[str] = []
    sent: list[httpx.Request] = []
    real = httpx.AsyncClient.send

    async def send(self: httpx.AsyncClient, request: httpx.Request, **more: Any) -> Any:
        noted.append(str(request.url))
        return await real(self, request, **more)

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return listing()

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    await full(handler)
    assert noted and "sig" not in noted[0] and "se=" not in noted[0]
    assert sent[0].url.params["sig"] == SIGNATURE
    assert "placeholder" not in str(sent[0].headers)


# -- settings ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"containers": None}, "Choose 1 to 50"),
        ({"containers": []}, "Choose 1 to 50"),
        ({"containers": "docs"}, "Choose 1 to 50"),
        ({"containers": [f"box{number}" for number in range(51)]}, "Choose 1 to 50"),
        *(
            ({"containers": [name]}, "container name")
            for name in ("", "ab", "a" * 64, "Upper", "a--b", "-ab", "ab-", "a/b", "$web", "a?b")
        ),
        ({"prefix": 5}, "folder"),
        ({"prefix": "a/../b"}, "folder"),
        ({"prefix": "x" * 1024}, "folder"),
        ({"prefix": "a\nb"}, "folder"),
        ({"prefix": "\ud800"}, "folder"),
        ({"file_types": ["exe"]}, "file types"),
        ({"file_types": "pdf"}, "file types"),
        ({"max_file_size_mb": "many"}, "file size"),
    ],
)
def test_bad_settings_are_said_plainly(settings: dict[str, Any], said: str) -> None:
    with pytest.raises(ConnectorPermissionError, match=said):
        parse_config(credential(**settings))


def test_a_container_sas_opens_no_other_container() -> None:
    url = sas_url("docs")
    assert parse_config(credential(url)).containers == ("docs",)
    for given, source in ((["docs", "team"], None), (["docs"], "team")):
        with pytest.raises(ConnectorPermissionError, match="one container only"):
            parse_config(credential(url, containers=given), source_id=source)


@pytest.mark.parametrize(
    ("given", "prefix"),
    [(None, ""), ("", ""), (" / ", ""), ("hr", "hr/"), ("/hr/2026/", "hr/2026/")],
)
def test_a_folder_is_a_whole_folder(given: str | None, prefix: str) -> None:
    assert parse_config(credential(prefix=given)).prefix == prefix


def test_settings_and_defaults() -> None:
    config = parse_config(credential(containers=["team", " docs ", "team"]))
    assert config.containers == ("docs", "team")
    assert config.file_types == ("docx", "md", "pdf", "txt")
    assert config.max_bytes == 25 * 1024 * 1024
    assert parse_config(credential(max_file_size_mb=5000)).max_bytes == 100 * 1024 * 1024
    assert SIGNATURE not in repr(config)
    changed = {
        parse_config(credential(url, **settings)).fingerprint()
        for url, settings in (
            (None, {}),
            (None, {"containers": ["team"]}),
            (None, {"prefix": "a"}),
            (None, {"file_types": ["md"]}),
            (None, {"max_file_size_mb": 1}),
            (sas_url(host="otheraccount.blob.core.windows.net"), {}),
        )
    }
    assert len(changed) == 6
    # A new SAS for the same account goes on where the old one stopped.
    renewed = parse_config(credential(sas_url(sig="another=")))
    assert renewed.fingerprint() == parse_config(credential()).fingerprint()
