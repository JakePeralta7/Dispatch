"""Pure @mention token parsing: no database, no HTTP.

Mentions are plain text, so the parser owns the charset and the
sentence-punctuation normalization the server resolves against usernames.
"""

from __future__ import annotations

from app.services.comments import mention_usernames


def test_sentence_punctuation_is_not_part_of_the_name() -> None:
    assert mention_usernames("Hi @alice.") == {"alice"}
    assert mention_usernames("@bob, please look") == {"bob"}
    assert mention_usernames("@carol-_") == {"carol"}


def test_internal_hyphens_dots_and_underscores_are_kept() -> None:
    assert mention_usernames("@alice-bob") == {"alice-bob"}
    assert mention_usernames("@a.b_c-d") == {"a.b_c-d"}


def test_matching_is_case_insensitive_and_deduplicated() -> None:
    assert mention_usernames("@Alice and @alice and @ALICE") == {"alice"}


def test_email_addresses_are_not_mentions() -> None:
    assert mention_usernames("write to a@b.com or x.y@z.org") == set()


def test_bare_at_sign_is_ignored() -> None:
    assert mention_usernames("@") == set()
    assert mention_usernames("") == set()
