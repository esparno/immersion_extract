"""Short, unique file names for episodes, to fit LingQ's limit on lesson titles.

LingQ has cut lesson titles at 60 bytes of UTF-8 text (a letter with an accent takes two
bytes, and a Korean letter three), so names are kept within that. They are shortened by
keeping what tells episodes apart, such as "Series name. Episode title", and shortening the
series name that the episodes share. MAX_TITLE_BYTES is the one number to change if LingQ's
limit turns out to be different.
"""

from __future__ import annotations

import collections
import dataclasses
import re
import unicodedata

from ..files import safe_name
from ..limits import MAX_TITLE_BYTES

UNIQUE_CAP = 36  # the part that tells episodes apart is kept up to this size
OPENING_WORDS = 3  # titles with no separator are grouped by this many opening words
HEAD_KEEP = 33  # a series name up to this size is kept whole when there is room
SMALL_WORDS = {
    "a", "al", "con", "de", "del", "e", "el", "en", "la", "las", "lo", "los", "o", "para",
    "por", "que", "se", "sin", "sobre", "su", "sus", "u", "un", "una", "y",
}  # fmt: skip


def byte_size(text: str) -> int:
    """The size of text in bytes, which is what LingQ's limit counts."""
    return len(unicodedata.normalize("NFC", text).encode())


def tidy_title(title: str) -> str:
    """A title as a file name, without the "..." an uploader adds to a title that is too long.

    The dots cut the last word in half when they are attached to it, so that word goes too.
    """
    title = title.rstrip()
    if re.search(r"\w(\.\.\.|…)$", title):
        title = re.sub(r"\w+(\.\.\.|…)$", "", title)  # the word was cut in half
    else:
        title = re.sub(r"(\.\.\.|…)$", "", title)
    return safe_name(title).strip(" .,")


def _key(word: str) -> str:
    """A word as it is compared: without capitals or punctuation."""
    return word.casefold().strip(".,;:¿?¡!()“”'\"")


def _is_small(word: str) -> bool:
    return _key(word) in SMALL_WORDS or not _key(word)


def _cut_bytes(text: str, limit: int) -> str:
    """Cut text to the limit in the middle of a word, for a single word that is too long."""
    return unicodedata.normalize("NFC", text).encode()[:limit].decode(errors="ignore")


def _fit(words: list[str], budget: int, minimum: int = 0) -> str:
    """The most whole words that fit the budget (at least `minimum`), not ending on a small word."""
    kept = len(words)
    while kept > minimum and byte_size(" ".join(words[:kept])) > budget:
        kept -= 1
    while kept > max(minimum, 1) and _is_small(words[kept - 1]):
        kept -= 1
    return " ".join(words[:kept]).rstrip(",;:-–— .")


def _fit_text(text: str, limit: int) -> str:
    """Shorten plain text to the limit at a word boundary."""
    if byte_size(text) <= limit:
        return text
    return _fit(text.split(), limit) or _cut_bytes(text, limit).rstrip(" .")


def _common_start(first: list[str], second: list[str]) -> int:
    """How many words two lists of words start with in common."""
    count = 0
    for a, b in zip(first, second, strict=False):
        if _key(a) != _key(b):
            break
        count += 1
    return count


def _common_start_all(lists: list[list[str]]) -> int:
    count = 0
    for column in zip(*lists, strict=False):
        if len({_key(word) for word in column}) != 1:
            break
        count += 1
    return count


def _split_title(title: str) -> tuple[str | None, str]:
    """Split "Series. Episode" (or "Series: Episode", "Series | Episode") into its two parts."""
    for separator in (". ", ": ", " | ", " - "):
        head, found, tail = title.partition(separator)
        if found and tail.strip():
            return head, tail
    return None, title


def _head_room(head_size: int, unique_size: int, limit: int) -> int:
    """How many bytes the series name may use: what the episode part leaves, but not too little."""
    return max(limit - 2 - min(unique_size, UNIQUE_CAP), min(head_size, HEAD_KEEP))


def shorten_title(title: str, limit: int = MAX_TITLE_BYTES) -> str:
    """Shorten one title, on its own, to fit the limit.

    A title written as "Series. Episode" with a long series name keeps the end of the episode
    part and gives the series name only the room that is left. Any other title loses its end.
    """
    text = tidy_title(title)
    if byte_size(text) <= limit:
        return text or "Untitled"
    head, tail = _split_title(title)
    if head is None or byte_size(tidy_title(head)) <= HEAD_KEEP:
        return _fit_text(text, limit)  # a short name before the colon is the point of the title
    head_words, tail_words = tidy_title(head).split(), tidy_title(tail).split()
    short_head = _fit(
        head_words,
        _head_room(byte_size(" ".join(head_words)), byte_size(" ".join(tail_words)), limit),
    )
    if not short_head:
        return _fit_text(text, limit)
    return f"{short_head}. {_fit_text(' '.join(tail_words), limit - 2 - byte_size(short_head))}"


def _shared_ending(tails: list[list[str]]) -> list[str]:
    """Words, such as "por Ana Ruiz", that end at least half of a series' episode titles."""
    needed = max(3, (len(tails) + 1) // 2)
    best: list[str] = []
    for length in range(1, 8):
        counts = collections.Counter(
            tuple(_key(w) for w in t[-length:]) for t in tails if len(t) > length
        )
        if not counts:
            break
        ending, count = counts.most_common(1)[0]
        if count < needed:
            break
        best = next(
            t[-length:]
            for t in tails
            if len(t) > length and tuple(_key(w) for w in t[-length:]) == ending
        )
    return best if len(best) >= 2 else []


def _opening_words_needed(head: list[str], other_heads: list[list[str]]) -> int:
    """How many opening words keep a series name different from every other series."""
    needed = 1
    for other in other_heads:
        if [_key(w) for w in other] != [_key(w) for w in head]:
            needed = max(needed, _common_start(head, other) + 1)
    needed = min(needed, len(head))
    while needed < len(head) and _is_small(head[needed - 1]):
        needed += 1  # don't stop on a small word like "en" or "y"
    return needed


def _shorten_series(
    members: list[str],
    tails: dict[str, list[str]],
    head_words: list[str],
    needed: int,
    limit: int,
    joiner: str = ". ",
) -> dict[str, str]:
    """Names for the episodes of one series, which all share their series name.

    `tails` has each episode's words after the series name. The joiner goes between the
    series name and the rest: ". " when the title had a separator, a space when it didn't.
    """
    shared = _common_start_all(list(tails.values()))
    shared = max(0, min(shared, min(len(t) - 1 for t in tails.values())))  # each keeps its end
    common = tails[members[0]][:shared]
    uniques = {m: t[shared:] for m, t in tails.items()}
    ending = _shared_ending(list(uniques.values()))

    def core(words: list[str]) -> list[str]:
        """The words without the ending the series shares, which tells episodes nothing."""
        if (
            ending
            and len(words) > len(ending)
            and [_key(w) for w in words[-len(ending) :]] == [_key(w) for w in ending]
        ):
            return words[: -len(ending)]
        return words

    unique_size = max(byte_size(" ".join(core(u))) for u in uniques.values())
    head_size = byte_size(" ".join(head_words))
    while True:
        head = _fit(head_words, _head_room(head_size, unique_size, limit), needed)
        if byte_size(head) <= _head_room(head_size, unique_size, limit) or unique_size <= 12:
            break
        unique_size -= 4
    room = limit - len(joiner) - byte_size(head)
    spare = room - min(unique_size, UNIQUE_CAP) - 1
    middle = _fit(common, spare) if common and spare > 0 else ""
    prefix = f"{head}{joiner}" + (f"{middle} " if middle else "")
    names = {}
    for member, unique in uniques.items():
        if byte_size(prefix + " ".join(unique)) > limit:
            unique = core(unique)  # drop the shared ending first
        text = " ".join(unique)
        names[member] = prefix + (
            text if byte_size(prefix + text) <= limit else _fit(unique, limit - byte_size(prefix))
        )
    return names


def _make_unique(names: dict[str, str], titles: dict[str, str], limit: int) -> dict[str, str]:
    """If shortening made different titles collide, number them; the one not cut keeps its name."""
    seen: dict[str, list[str]] = collections.defaultdict(list)
    for key, name in names.items():
        seen[name.casefold()].append(key)
    for keys in seen.values():
        if len(keys) < 2 or len({tidy_title(titles[k]) for k in keys}) < 2:
            continue  # no collision, or the same title twice (told apart by video ID later)
        whole = [k for k in keys if names[k] == tidy_title(titles[k])]
        for number, key in enumerate(sorted(set(keys) - set(whole[:1])), 2 if whole else 1):
            names[key] = f"{_fit_text(names[key], limit - 4)} ({number})"
    return names


@dataclasses.dataclass
class _Group:
    """Episodes that share their opening words, and so are named together."""

    members: list[str]
    head: list[str]  # the shared opening words
    tails: dict[str, list[str]]  # each episode's words after them
    joiner: str  # what goes between the two parts of a name


def _separated_groups(titles: dict[str, str]) -> dict[str, _Group]:
    """Groups of titles written as "Series. Episode" with the same series name."""
    members_of: dict[str, list[str]] = collections.defaultdict(list)
    for key, title in titles.items():
        head, _ = _split_title(title)
        if head is not None:
            members_of[" ".join(tidy_title(head).split()).casefold()].append(key)
    groups = {}
    for name, members in members_of.items():
        if len(members) >= 2:
            head = tidy_title(_split_title(titles[members[0]])[0] or "").split()
            tails = {m: tidy_title(_split_title(titles[m])[1]).split() for m in members}
            groups[name] = _Group(members, head, tails, ". ")
    return groups


def _open_groups(titles: dict[str, str]) -> dict[str, _Group]:
    """Groups of titles with no separator that open with the same few words."""
    by_opening: dict[str, list[str]] = collections.defaultdict(list)
    for key, title in titles.items():
        if _split_title(title)[0] is None:
            words = tidy_title(title).split()
            if len(words) > OPENING_WORDS:
                by_opening[" ".join(_key(w) for w in words[:OPENING_WORDS])].append(key)
    groups = {}
    for opening, members in by_opening.items():
        if len(members) < 2:
            continue
        lists = {m: tidy_title(titles[m]).split() for m in members}
        shortest = min(len(words) for words in lists.values())
        count = min(_common_start_all(list(lists.values())), shortest - 1)
        groups[opening] = _Group(
            members,
            lists[members[0]][:count],
            {m: words[count:] for m, words in lists.items()},
            " ",
        )
    return groups


def tagged_name(title: str, tags: list[str | None], taken: set[str]) -> str:
    """The title with the first of these tags in brackets that makes the name unique.

    The tags run from the most readable (a podcast episode's date) to the episode's ID, which
    is last. If none is enough, the name made with the last one is returned.
    """
    name = ""
    for tag in dict.fromkeys(t for t in tags if t):
        suffix = f" [{tag}]"
        name = shorten_title(title, MAX_TITLE_BYTES - byte_size(suffix)) + suffix
        if name.casefold() not in taken:
            break
    return name


def plan_names(titles: dict[str, str], limit: int = MAX_TITLE_BYTES) -> dict[str, str]:
    """Names for a group of episodes, such as a playlist, that fit the limit and differ.

    `titles` maps an ID to the episode's full title. A playlist can mix several series, so
    episodes are grouped by what they open with: a series name before a separator, or else
    the same first few words. Each group's shared opening is shortened, and what tells the
    episodes apart is kept. A title that belongs to no group loses its end.
    """
    groups = _separated_groups(titles) | _open_groups(titles)
    names: dict[str, str] = {}
    for name, group in groups.items():
        if all(byte_size(tidy_title(titles[m])) <= limit for m in group.members):
            continue  # nothing in this group is too long
        others = [g.head for other, g in groups.items() if other != name]
        needed = _opening_words_needed(group.head, others)
        names.update(
            _shorten_series(group.members, group.tails, group.head, needed, limit, group.joiner)
        )
    for key, title in titles.items():
        if key not in names:
            names[key] = _fit_text(tidy_title(title), limit) or "Untitled"
    return _make_unique(names, titles, limit)
