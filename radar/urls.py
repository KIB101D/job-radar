from django.urls import path

from . import api

app_name = "api"

urlpatterns = [
    path("vacancies/", api.vacancies, name="vacancies"),
    path("vacancies/<int:pk>/", api.vacancy, name="vacancy"),
    path("meta/", api.meta, name="meta"),
]
