"""
Read-only JSON API over the vacancies Job Radar already stores.

It exists for programs rather than people: the MCP server (job-radar-mcp) and
anything else that wants to search DOU vacancies with the same rules as the site
and the bot. It reuses radar.search and radar.matching, so a query here returns
exactly what the same filters return on the website.

Only public vacancy data is exposed. Radars, chats and deliveries never leave
the database through this module.

    GET /api/vacancies/?q=react,next.js&remote=1&level=junior,middle&days=7
    GET /api/vacancies/<id>/
    GET /api/meta/
"""

from datetime import timedelta

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from .attributes import LEVELS, levels_of
from .matching import MAX_KEYWORD_LENGTH, MAX_KEYWORDS, Filters, parse_keywords
from .models import Source, Vacancy
from .search import popular_cities, search

DEFAULT_LIMIT = 20
MAX_LIMIT = 50
MAX_DAYS = 60
SNIPPET_LENGTH = 300
DESCRIPTION_LENGTH = 6000
CACHE_SECONDS = 60


class BadParam(ValueError):
    def __init__(self, param: str, message: str):
        super().__init__(message)
        self.param = param
        self.message = message


def _json(data, status: int = 200) -> JsonResponse:
    response = JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})
    if status == 200:
        response["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    # Public, read-only data: any origin may read it (browser-based agents too).
    response["Access-Control-Allow-Origin"] = "*"
    return response


def _error(err: BadParam) -> JsonResponse:
    return _json({"error": err.message, "param": err.param}, status=400)


def _list_param(request, name: str) -> list[str]:
    """`?level=junior,middle` and `?level=junior&level=middle` both work."""
    values = []
    for raw in request.GET.getlist(name):
        values.extend(part.strip() for part in raw.split(","))
    return [v for v in values if v]


def _keywords(request, name: str) -> tuple[str, ...]:
    keywords = parse_keywords(",".join(request.GET.getlist(name)))
    if len(keywords) > MAX_KEYWORDS:
        raise BadParam(name, f"At most {MAX_KEYWORDS} keywords.")
    if any(len(kw) > MAX_KEYWORD_LENGTH for kw in keywords):
        raise BadParam(name, f"A keyword can be at most {MAX_KEYWORD_LENGTH} characters.")
    return tuple(keywords)


def _bool_param(request, name: str, *, default: bool) -> bool:
    raw = request.GET.get(name)
    if raw is None or raw == "":
        return default
    if raw.lower() in ("1", "true", "yes"):
        return True
    if raw.lower() in ("0", "false", "no"):
        return False
    raise BadParam(name, "Use 1 or 0.")


def _int_param(request, name: str, *, default: int, low: int, high: int) -> int:
    raw = request.GET.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise BadParam(name, "Must be a whole number.") from None
    if not low <= value <= high:
        raise BadParam(name, f"Must be between {low} and {high}.")
    return value


def known_categories() -> list[str]:
    return sorted(
        Source.objects.filter(is_enabled=True).values_list("category", flat=True).distinct()
    )


def filters_from_request(request) -> Filters:
    categories = _list_param(request, "category")
    if categories:
        known = {c.lower(): c for c in known_categories()}
        unknown = [c for c in categories if c.lower() not in known]
        if unknown:
            raise BadParam("category", f"Unknown category: {', '.join(unknown)}. See /api/meta/.")
        categories = [known[c.lower()] for c in categories]

    levels = [level.lower() for level in _list_param(request, "level")]
    if unknown := [level for level in levels if level not in LEVELS]:
        raise BadParam("level", f"Unknown level: {', '.join(unknown)}. Use {', '.join(LEVELS)}.")

    return Filters(
        include=_keywords(request, "q"),
        exclude=_keywords(request, "exclude"),
        categories=frozenset(categories),
        remote_only=_bool_param(request, "remote", default=False),
        cities=frozenset(_list_param(request, "city")),
        levels=frozenset(levels),
        salary_min=_int_param(request, "salary_min", default=0, low=0, high=100_000),
        salary_unknown=_bool_param(request, "salary_unknown", default=True),
    )


def _snippet(text: str, length: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= length:
        return text
    return text[:length].rsplit(" ", 1)[0] + "…"


def vacancy_summary(vacancy: Vacancy) -> dict:
    return {
        "id": vacancy.pk,
        "title": vacancy.title,
        "company": vacancy.company,
        "url": vacancy.url,
        "location": vacancy.location,
        "is_remote": vacancy.is_remote,
        "salary": vacancy.salary_text or None,
        "levels": sorted(levels_of(vacancy.title), key=LEVELS.index),
        "categories": vacancy.categories,
        "published_at": vacancy.published_at.isoformat(),
        "snippet": _snippet(vacancy.description_text, SNIPPET_LENGTH),
    }


@require_GET
def vacancies(request):
    try:
        filters = filters_from_request(request)
        limit = _int_param(request, "limit", default=DEFAULT_LIMIT, low=1, high=MAX_LIMIT)
        offset = _int_param(request, "offset", default=0, low=0, high=10_000)
        days = _int_param(request, "days", default=0, low=0, high=MAX_DAYS)
    except BadParam as err:
        return _error(err)

    published_after = timezone.now() - timedelta(days=days) if days else None
    page = search(filters, offset=offset, limit=limit, published_after=published_after)
    return _json(
        {
            "total": page.total,
            "has_more": page.has_more,
            "next_offset": page.next_offset if page.has_more else None,
            "results": [vacancy_summary(v) for v in page.vacancies],
        }
    )


@require_GET
def vacancy(request, pk: int):
    found = Vacancy.objects.prefetch_related("sources").filter(pk=pk).first()
    if found is None:
        return _json({"error": "Vacancy not found.", "param": "id"}, status=404)
    data = vacancy_summary(found)
    del data["snippet"]
    data.update(
        {
            "description": _snippet(found.description_text, DESCRIPTION_LENGTH),
            "is_active": found.is_active,
            "first_seen_at": found.first_seen_at.isoformat(),
        }
    )
    return _json(data)


@require_GET
def meta(request):
    """What the filters accept, so a client never has to guess category names."""
    last = Source.objects.filter(is_enabled=True).order_by("-last_fetched_at").first()
    return _json(
        {
            "categories": known_categories(),
            "levels": list(LEVELS),
            "cities": popular_cities(limit=30),
            "max_limit": MAX_LIMIT,
            "max_days": MAX_DAYS,
            "last_fetched_at": last.last_fetched_at.isoformat()
            if last and last.last_fetched_at
            else None,
        }
    )
