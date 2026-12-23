from django.urls import path

from . import views

urlpatterns = [
    path("workspaces/<int:pk>/switch/", views.switch, name="workspace_switch"),
    path("teams/new/", views.team_create, name="team_create"),
    path("team/", views.team, name="team"),
    path("team/leave/", views.team_leave, name="team_leave"),
    path("team/invites/", views.invite_create, name="invite_create"),
    path("team/invites/<int:pk>/revoke/", views.invite_revoke, name="invite_revoke"),
    path("team/members/<int:pk>/role/", views.member_role, name="member_role"),
    path("team/members/<int:pk>/remove/", views.member_remove, name="member_remove"),
    path("invite/<str:token>/", views.invite_accept, name="invite_accept"),
]
