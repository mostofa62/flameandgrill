"""Signed-cursor paging, so a long order history pages without offsets.

`?page=3` is the wrong shape for a list that grows every day: new rows push the old ones along
between hops, so page 3 is never quite the page you meant to open, and a hand-typed `?page=9000`
makes the database walk nine thousand rows to throw them away. A cursor remembers the row the
window ended on and asks for the rows beside it, so each hop is one indexed comparison and the
token is signed - nobody can craft a deep one.
"""

from dataclasses import dataclass
from datetime import datetime

from django.core import signing
from django.db.models import Q
from django.utils import timezone

CURSOR_SALT = "foods.pagination.cursor"
NEWER = "newer"
OLDER = "older"


@dataclass
class CursorPage:
    """One window of rows plus the two query strings that walk it.

    The links are query strings, not URLs, so the template keeps building its own path through
    `{% url %}` and the site's `/flameandgrill` prefix stays correct.
    """

    items: list
    has_newer: bool
    has_older: bool
    newer_query: str = ""
    older_query: str = ""


def _fields(ordering):
    return [name.lstrip("-") for name in ordering]


def _upside_down(ordering):
    return tuple(name[1:] if name.startswith("-") else f"-{name}" for name in ordering)


def _beyond(ordering, values, toward_head):
    """Rows past the cursor, reading away from it - or back up toward the newest.

    The cursor carries the whole ordering key, so a row is past it when the leading keys tie and
    the next one is strictly further along - the comparison the ordering itself would make.
    """
    steps = Q()
    ties = Q()
    for name, value in zip(ordering, values):
        field = name.lstrip("-")
        descending = name.startswith("-")
        # Reading away from the cursor follows the page order; reading back up the list flips it.
        greater = descending if toward_head else not descending
        steps |= ties & Q(**{f"{field}__{'gt' if greater else 'lt'}": value})
        ties = ties & Q(**{field: value})
    return steps


def _token_for(row, ordering):
    payload = {}
    for name in _fields(ordering):
        value = getattr(row, name)
        payload[name] = value.isoformat() if isinstance(value, datetime) else value
    return signing.dumps(payload, salt=CURSOR_SALT)


def _read_token(request, model, ordering):
    token = request.GET.get("cursor", "").strip()
    if not token:
        return None
    try:
        payload = signing.loads(token, salt=CURSOR_SALT)
    except signing.BadSignature:
        # A link from a stale tab, or a made-up one: start again from the newest rather than 500.
        return None
    values = []
    for name in _fields(ordering):
        if name not in payload:
            return None
        value = model._meta.get_field(name).to_python(payload[name])
        if isinstance(value, datetime) and timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        values.append(value)
    return values


def paginate(request, queryset, per_page, ordering=("-created_at", "-id")):
    """The window of `queryset` the request points at, newest first by default.

    Reads `?cursor=` and `?dir=newer|older` straight off the request, so a page-size or search
    change resets the walk on its own: the new query simply carries no cursor.
    """
    values = _read_token(request, queryset.model, ordering)
    going_newer = values is not None and request.GET.get("dir") == NEWER

    if values is None:
        rows = list(queryset.order_by(*ordering)[: per_page + 1])
        has_older = len(rows) > per_page
        has_newer = False
        rows = rows[:per_page]
    elif going_newer:
        # Oldest-of-the-newer first, so the batch hugs the cursor; then put the window back
        # newest-first for display and drop the row that reached past it.
        rows = list(
            queryset.filter(_beyond(ordering, values, toward_head=True))
            .order_by(*_upside_down(ordering))[: per_page + 1]
        )
        has_newer = len(rows) > per_page
        has_older = True
        rows = list(reversed(rows[:per_page]))
    else:
        rows = list(
            queryset.filter(_beyond(ordering, values, toward_head=False))
            .order_by(*ordering)[: per_page + 1]
        )
        has_older = len(rows) > per_page
        has_newer = True
        rows = rows[:per_page]

    base = request.GET.copy()
    base.pop("cursor", None)
    base.pop("dir", None)

    def query(direction, anchor):
        params = base.copy()
        params["cursor"] = _token_for(anchor, ordering)
        params["dir"] = direction
        return params.urlencode()

    return CursorPage(
        items=rows,
        has_newer=has_newer,
        has_older=has_older,
        newer_query=query(NEWER, rows[0]) if has_newer and rows else "",
        older_query=query(OLDER, rows[-1]) if has_older and rows else "",
    )
