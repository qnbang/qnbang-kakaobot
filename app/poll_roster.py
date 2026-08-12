"""Room-member reconstruction and safe non-participant calculation."""
from __future__ import annotations

import plistlib
import re
import unicodedata
from dataclasses import dataclass


class RosterError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResolvedMember:
    """A unique, safe resolution of a human-facing name to a room member."""

    user_id: int
    display_name: str
    matched_by: str


def normalize_name(value: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFC", value).strip()
        if ch not in {"\u200b", "\ufeff"}
    )


def member_ids(display_member_ids: bytes | None) -> list[int]:
    if not display_member_ids:
        return []
    try:
        value = plistlib.loads(display_member_ids)
    except (ValueError, TypeError, plistlib.InvalidFileException) as exc:
        raise RosterError("방 멤버 plist를 읽지 못했어") from exc
    if not isinstance(value, list) or not all(isinstance(item, int) for item in value):
        raise RosterError("방 멤버 plist 형식이 예상과 달라")
    return value


def nonparticipants(members: dict[int, str], voters: set[str]) -> list[str]:
    """Return unique member names absent from voters; never guess on duplicates."""
    names = [normalize_name(name) for name in members.values() if normalize_name(name)]
    if len(set(names)) != len(names):
        raise RosterError("동일한 표시 이름이 있어 미참여자를 추측할 수 없어")
    voter_names = {normalize_name(name) for name in voters}
    return [name for name in names if name not in voter_names]


_HONORIFIC_SUFFIX = re.compile(
    r"(?:[이이]?\s*(?:형|오빠|누나|언니|님|씨|아|야)|\s+)+$"
)


def _aliases(name: str) -> set[str]:
    """Conservative aliases for a Korean display name.

    We only derive the common two-syllable given name from a 3+ syllable Korean
    full name.  This deliberately refuses broad substring matching: an @mention
    sent to the wrong person is worse than asking the room to disambiguate.
    """
    full = normalize_name(name).replace(" ", "")
    aliases = {full}
    if len(full) >= 3 and full.isalpha():
        aliases.add(full[1:])
    return aliases


def _requested_alias(value: str) -> str:
    cleaned = normalize_name(value).replace("@", "").strip()
    cleaned = _HONORIFIC_SUFFIX.sub("", cleaned).strip()
    return cleaned.replace(" ", "")


def resolve_member(members: dict[int, str], requested_name: str) -> ResolvedMember:
    """Resolve a spoken name such as ``준엽이 형`` without unsafe guessing.

    Exact display names and a unique Korean given-name alias are accepted.  A
    missing or ambiguous alias raises :class:`RosterError`, so callers can ask
    the user instead of mentioning an arbitrary member.
    """
    wanted = _requested_alias(requested_name)
    if not wanted:
        raise RosterError("부를 이름이 비어 있어")

    exact = [
        (int(user_id), normalize_name(name))
        for user_id, name in members.items()
        if normalize_name(name).replace(" ", "") == wanted
    ]
    if len(exact) == 1:
        return ResolvedMember(exact[0][0], exact[0][1], "표시 이름")
    if len(exact) > 1:
        raise RosterError(f"'{requested_name}' 이름이 같은 사람이 여러 명이야")

    aliases = [
        (int(user_id), normalize_name(name))
        for user_id, name in members.items()
        if wanted in _aliases(name)
    ]
    if len(aliases) == 1:
        return ResolvedMember(aliases[0][0], aliases[0][1], "고유한 이름 별칭")
    if len(aliases) > 1:
        raise RosterError(f"'{requested_name}'에 해당하는 사람이 여러 명이야")
    raise RosterError(f"'{requested_name}'에 해당하는 방 멤버를 찾지 못했어")
