"""API routes of the embed app, mounted under /api/embed/."""

from django.urls import path

from .views import (
    EmbedConsentView,
    EmbedLastSubmissionView,
    EmbedLtiGradeView,
    EmbedProblemView,
    EmbedScoreView,
    EmbedSessionView,
)

urlpatterns = [
    path("session/", EmbedSessionView.as_view(), name="embed_session"),
    path("consent/", EmbedConsentView.as_view(), name="embed_consent"),
    path("problem/", EmbedProblemView.as_view(), name="embed_problem"),
    path(
        "last-submission/",
        EmbedLastSubmissionView.as_view(),
        name="embed_last_submission",
    ),
    path("score/", EmbedScoreView.as_view(), name="embed_score"),
    path("lti/grade/", EmbedLtiGradeView.as_view(), name="embed_lti_grade"),
]
