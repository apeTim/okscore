from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="methodology"),
    path("<slug:slug>/", views.term, name="methodology_term"),
]
