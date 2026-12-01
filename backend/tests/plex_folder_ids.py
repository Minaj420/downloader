"""Test helper: Plex Music folder identity for legacy readable fixture IDs.

Older collection fixtures use readable IDs (``"parent"``, ``"child-2"``),
while production IDs are always ``uuid4().hex``, which the Plex Music folder
helper requires (ARCHITECTURE §31 N2; anything else fails closed). For tests
about other placement semantics (library copy, cancel, shutdown), map such an
ID to a stable 32-hex identity and still go through the real name helper and
storage validation. Folder layout tests use real hex IDs without this helper.
"""

import hashlib
import re

import pytest

from app.services import collection_child_runner

_HEX_ID = re.compile(r"[0-9a-f]{32}")


def stable_hex_id(identity: str) -> str:
    """Return ``identity`` if already 32 lowercase hex, else a stable hex stand-in."""
    if _HEX_ID.fullmatch(identity):
        return identity
    return hashlib.sha256(identity.encode()).hexdigest()[:32]


def map_legacy_plex_folder_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    real = collection_child_runner.plex_music_folder_name

    def mapped(scope: str, identity: str, title: str | None) -> str:
        return real(scope, stable_hex_id(identity), title)

    monkeypatch.setattr(collection_child_runner, "plex_music_folder_name", mapped)
