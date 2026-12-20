"""A column that holds a secret uses an encrypted type, so the database file
alone never reveals it. Hashes are one-way and stay plain."""
from __future__ import annotations

import re

from bacpack.models import Base
from bacpack.secrets_store import EncryptedHeaders, EncryptedText

_SECRET_SHAPED = re.compile(r"password|passwd|token|secret|api_?key|credential|cookie|headers|(^|_)pw($|_)|(^|_)key($|_)", re.I)

# Hashes and the like, never a value a client could present.
_PLAIN_ON_PURPOSE = {
    ("devices", "bacnet_password_hash"),
    ("server_settings", "auth_password_hash"),
    ("server_settings", "login_password_hash"),
    ("web_sessions", "token_hash"),
    ("api_keys", "key_hash"),
}

# Names that match the pattern but hold no secret, each with what it is.
_NOT_A_SECRET = {
    ("object_runtime", "fault_sequence_start_token"): "a counter that tells one start of a sequence from the next",
}


def _secret_columns():
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if _SECRET_SHAPED.search(column.name):
                yield table.name, column


def test_secret_shaped_columns_are_encrypted_or_a_known_hash():
    found = 0
    for table, column in _secret_columns():
        found += 1
        if (table, column.name) in _PLAIN_ON_PURPOSE:
            assert column.name.endswith("_hash"), (table, column.name)
            continue
        if (table, column.name) in _NOT_A_SECRET:
            continue
        assert isinstance(column.type, (EncryptedText, EncryptedHeaders)), (table, column.name)
    assert found >= 8


def test_every_plain_exemption_is_a_real_column():
    columns = {(table, column.name) for table, column in _secret_columns()}
    assert _PLAIN_ON_PURPOSE <= columns
    assert set(_NOT_A_SECRET) <= columns
