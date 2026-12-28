"""Addresses an LTI 1.3 platform uses, mounted under /embed/lti/.

Keep in step with the paths in ``services/lti_service.py``.
"""

from django.urls import path

from .lti_views import lti_configuration, lti_jwks, lti_launch, lti_login

urlpatterns = [
    path("login/", lti_login, name="lti_login"),
    path("launch/", lti_launch, name="lti_launch"),
    path("jwks/", lti_jwks, name="lti_jwks"),
    path("config.json", lti_configuration, name="lti_configuration"),
]
