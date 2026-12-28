"""Memory keys made of secrets."""

from app.domains.connectors.sdk.memory import ScopedMemory, SecretKey


def test_another_secret_is_another_entry() -> None:
    memory: ScopedMemory[str] = ScopedMemory()
    credential = {"connection_scope": "org:connection"}
    memory.put(credential, SecretKey("token-1", "app"), "first")
    assert memory.get(credential, SecretKey("token-1", "app")) == "first"
    assert memory.get(credential, SecretKey("token-2", "app")) is None
    assert SecretKey("token-1") != "token-1"


def test_a_key_never_shows_its_secret() -> None:
    assert "token-1" not in f"{SecretKey('token-1')} {[SecretKey('token-1')]!r}"
