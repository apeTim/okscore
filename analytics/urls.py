from django.urls import path

from . import views

urlpatterns = [
    path("", views.analysis_list, name="analysis_list"),
    path("signup/", views.signup, name="signup"),
    path("profile/", views.profile, name="profile"),
    path("new/", views.analysis_create, name="analysis_create"),
    path("<int:pk>/", views.analysis_detail, name="analysis_detail"),
    path("<int:pk>/model/", views.analysis_model, name="analysis_model"),
    path("<int:pk>/pdf/", views.analysis_pdf, name="analysis_pdf"),
    path("methodology/", views.methodology_index, name="methodology"),
    path("methodology/<slug:slug>/", views.methodology_term, name="methodology_term"),
    path("<int:pk>/delete/", views.analysis_delete, name="analysis_delete"),
]
