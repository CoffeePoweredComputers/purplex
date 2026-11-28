"""
Settings initialization for Purplex.
Automatically selects the appropriate settings module based on PURPLEX_ENV.

Nothing here writes to stdout: this module is imported by every management
command, and a print() would end up in the output of commands such as
``dumpdata``. Messages go through ``logging``. Django has not configured
logging yet when this runs, so warnings and errors reach stderr through
logging's last-resort handler and INFO messages are dropped unless the
process configured logging beforehand.
"""

import logging
import os
import sys

# Import configuration manager first
from purplex.config.environment import Environment, config

logger = logging.getLogger(__name__)

# One branch per Environment value. tests/unit/test_settings_hygiene.py imports
# the settings under every value the enum allows, so a value added to the enum
# without a branch (and a settings module) here fails the tests.
if config.env is Environment.PRODUCTION:
    from .production import *  # noqa: F401, F403
elif config.env is Environment.DEVELOPMENT:
    from .development import *  # noqa: F401, F403
else:
    raise ValueError(f"No settings module for environment: {config.env.value}")


def validate_settings():
    """Validate critical settings for the current environment"""
    errors = []

    # Get settings from globals
    settings = globals()

    # Helper function to safely get settings
    def get_setting(name, default=None):
        return settings.get(name, default)

    # Check SECRET_KEY
    secret_key = get_setting("SECRET_KEY", "")
    if not secret_key or secret_key == "development-key-change-in-production":
        if not config.is_development:
            errors.append("DJANGO_SECRET_KEY must be set to a secure value")

    # Check DEBUG setting matches environment
    debug_mode = get_setting("DEBUG", False)
    if config.is_production and debug_mode:
        errors.append("DEBUG must be False in production")
    elif config.is_development and not debug_mode:
        logger.warning("DEBUG is False in development environment")

    # Check database configuration
    databases = get_setting("DATABASES", {})
    if not databases.get("default"):
        errors.append("Database is not configured")

    # Check authentication classes
    rest_framework = get_setting("REST_FRAMEWORK", {})
    auth_classes = rest_framework.get("DEFAULT_AUTHENTICATION_CLASSES", [])
    if not auth_classes:
        errors.append("No authentication classes configured")

    # Check Firebase configuration if not using mock
    if not config.use_mock_firebase:
        # Check if Firebase is properly configured
        firebase_path = config.firebase_credentials_path
        if not firebase_path:
            errors.append("Firebase credentials path not configured for production")
        elif not os.path.exists(firebase_path):
            errors.append(f"Firebase credentials file not found at {firebase_path}")

    # Check OpenAI configuration if not using mock
    if not config.use_mock_openai:
        openai_key = get_setting("OPENAI_API_KEY", "")
        if not openai_key:
            errors.append("OPENAI_API_KEY not configured")

    # Check allowed hosts in production
    if config.is_production:
        allowed_hosts = get_setting("ALLOWED_HOSTS", [])
        if "*" in allowed_hosts:
            errors.append("ALLOWED_HOSTS cannot contain '*' in production")
        if not allowed_hosts:
            errors.append("ALLOWED_HOSTS must be configured in production")

    # Check CORS configuration in production
    if config.is_production:
        installed_apps = get_setting("INSTALLED_APPS", [])
        if "corsheaders" in installed_apps:
            cors_allowed_origins = get_setting("CORS_ALLOWED_ORIGINS", [])
            cors_allow_all = get_setting("CORS_ALLOW_ALL_ORIGINS", False)
            if cors_allow_all:
                errors.append("CORS_ALLOW_ALL_ORIGINS should not be True in production")
            elif not cors_allowed_origins:
                logger.warning("No CORS_ALLOWED_ORIGINS configured in production")

    # Raise error if any critical issues found
    if errors:
        error_msg = "Settings validation failed:\n" + "\n".join(
            f"  - {e}" for e in errors
        )
        if config.is_production:
            raise ValueError(error_msg)
        else:
            logger.warning(error_msg)


# Run validation
try:
    validate_settings()
except ValueError as e:
    logger.error("%s", e)
    if config.is_production:
        sys.exit(1)

logger.info(
    "Loaded %s settings (database: %s, firebase: %s, debug: %s)",
    config.env.value,
    config.database_url.split("@")[-1] if config.database_url else "not configured",
    "mock" if config.use_mock_firebase else "real",
    DEBUG,  # noqa: F405
)
