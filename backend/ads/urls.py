from django.urls import path

from ads import views

urlpatterns = [
    path("api/health", views.health),
    path("api/slots", views.slots),
    path("c/<uuid:imp_id>", views.click),
    path("api/dismiss", views.dismiss),
    path("api/pause", views.pause),
    path("api/resume", views.resume),
    path("api/leave", views.leave),
    path("api/stats", views.stats_view),
    path("api/experiments", views.experiment_list),
    path("api/experiments/<int:exp_id>/activate", views.experiment_activate),
    path("api/experiments/<int:exp_id>", views.experiment_delete),
    path("api/bots", views.bots),
    path("api/admin/check", views.admin_check),
]
