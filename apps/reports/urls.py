from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("comptes-rendus/", views.report_list, name="list"),
    path("agenda/<int:pk>/compte-rendu/", views.edit, name="edit"),
    path("comptes-rendus/<int:pk>/fichier/", views.attachment, name="attachment"),
    path(
        "comptes-rendus/<int:pk>/versions/<int:version_id>/fichier/",
        views.attachment,
        name="version_attachment",
    ),
    path("comptes-rendus/<int:pk>/publier/", views.publish, name="publish"),
    path("comptes-rendus/<int:pk>/masquer/", views.hide, name="hide"),
    path("comptes-rendus/<int:pk>/retablir/<int:version_id>/", views.restore, name="restore"),
    path("p/comptes-rendus/<int:pk>/fichier/", views.public_attachment, name="public_attachment"),
]
