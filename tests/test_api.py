from datetime import timedelta

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db


def get(client, path, **params):
    response = client.get(path, params)
    return response, response.json()


def test_search_uses_the_same_filters_as_the_site(client, make_vacancy):
    hit = make_vacancy(title="Junior React Developer", is_remote=True, categories=["Front End"])
    make_vacancy(title="Junior React Developer", is_remote=False, categories=["Front End"])
    make_vacancy(title="Senior React Developer", is_remote=True, categories=["Front End"])
    make_vacancy(title="Junior Vue Developer", is_remote=True, categories=["Front End"])

    response, data = get(
        client, "/api/vacancies/", q="react", remote="1", level="junior", category="Front End"
    )

    assert response.status_code == 200
    assert [v["id"] for v in data["results"]] == [hit.pk]
    assert data["total"] == 1
    assert data["has_more"] is False
    assert data["next_offset"] is None


def test_result_shape(client, make_vacancy):
    make_vacancy(
        title="Middle Python Developer",
        company="Acme",
        is_remote=True,
        salary_text="$2000–3000",
        description_text="We build   things.\n\nWith Django.",
    )

    _, data = get(client, "/api/vacancies/")

    item = data["results"][0]
    assert item["title"] == "Middle Python Developer"
    assert item["company"] == "Acme"
    assert item["salary"] == "$2000–3000"
    assert item["levels"] == ["middle"]
    assert item["categories"] == ["Python"]
    assert item["snippet"] == "We build things. With Django."
    assert item["url"].startswith("https://jobs.dou.ua/")


def test_pagination(client, make_vacancy):
    for _ in range(5):
        make_vacancy()

    _, first = get(client, "/api/vacancies/", limit=2)
    _, second = get(client, "/api/vacancies/", limit=2, offset=first["next_offset"])

    assert first["total"] == 5 and first["has_more"] is True
    assert {v["id"] for v in first["results"]}.isdisjoint(v["id"] for v in second["results"])


def test_days_limits_by_publication_date(client, make_vacancy):
    fresh = make_vacancy()
    make_vacancy(published_at=timezone.now() - timedelta(days=10))

    _, data = get(client, "/api/vacancies/", days=7)

    assert [v["id"] for v in data["results"]] == [fresh.pk]


def test_closed_vacancies_are_not_searched(client, make_vacancy):
    make_vacancy(is_active=False)

    _, data = get(client, "/api/vacancies/")

    assert data["results"] == []


@pytest.mark.parametrize(
    ("params", "param"),
    [
        ({"level": "guru"}, "level"),
        ({"category": "Cobol"}, "category"),
        ({"limit": "500"}, "limit"),
        ({"limit": "ten"}, "limit"),
        ({"remote": "maybe"}, "remote"),
        ({"q": ",".join(f"word{i}" for i in range(20))}, "q"),
    ],
)
def test_bad_params_answer_400_naming_the_param(client, params, param):
    response, data = get(client, "/api/vacancies/", **params)

    assert response.status_code == 400
    assert data["param"] == param
    assert data["error"]


def test_category_is_case_insensitive(client, make_vacancy):
    hit = make_vacancy(categories=["Front End"])

    _, data = get(client, "/api/vacancies/", category="front end")

    assert [v["id"] for v in data["results"]] == [hit.pk]


def test_detail(client, make_vacancy):
    vacancy = make_vacancy(title="Junior Node.js Developer", description_text="Full text")

    response, data = get(client, f"/api/vacancies/{vacancy.pk}/")

    assert response.status_code == 200
    assert data["description"] == "Full text"
    assert data["is_active"] is True
    assert "snippet" not in data


def test_detail_not_found(client):
    response, data = get(client, "/api/vacancies/999999/")

    assert response.status_code == 404
    assert data["param"] == "id"


def test_meta_lists_what_filters_accept(client):
    _, data = get(client, "/api/meta/")

    assert "Python" in data["categories"]
    assert data["levels"] == ["intern", "junior", "middle", "senior", "lead"]
    assert data["max_limit"] == 50


def test_api_is_read_only_and_public(client, make_vacancy):
    response = client.post("/api/vacancies/")
    assert response.status_code == 405

    response = client.get("/api/vacancies/")
    assert response["Access-Control-Allow-Origin"] == "*"
    assert "max-age" in response["Cache-Control"]


def test_api_never_exposes_radars(client, make_vacancy):
    make_vacancy()

    _, data = get(client, "/api/vacancies/")

    keys = set(data) | set(data["results"][0])
    assert not keys & {"token", "chat_id", "subscription", "deliveries"}
