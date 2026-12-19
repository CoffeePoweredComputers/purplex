"""API routes of the embed app, mounted under /api/embed/."""

from django.urls import path

from .views import EmbedConsentView, EmbedSessionView

urlpatterns = [
    path("session/", EmbedSessionView.as_view(), name="embed_session"),
    path("consent/", EmbedConsentView.as_view(), name="embed_consent"),
]
