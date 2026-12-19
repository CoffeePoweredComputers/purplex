"""
Shared request utility functions for the users_app.
"""

import ipaddress
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

_warned_cloudflare_mismatch = False


def _normalized_ip(value: str | None) -> str | None:
    """The address in canonical form, or None if ``value`` is not one."""
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def get_client_ip(request, default: str = "127.0.0.1") -> str:
    """The client's IP address, trusting only the headers TRUSTED_PROXY_MODE names.

    Modes (settings.TRUSTED_PROXY_MODE, docs/deployment/CONFIGURATION.md):

    - ``x-forwarded-for``: the first X-Forwarded-For entry, else REMOTE_ADDR.
      The behaviour before the setting existed. A client can forge it.
    - ``none``: REMOTE_ADDR only. Behind a proxy this is the proxy's address,
      so every client shares one IP.
    - ``cloudflare``: nginx sets X-Real-IP to its ``$remote_addr`` on every
      proxied location, overwriting anything the client sent. With the
      Cloudflare real_ip include enabled (nginx/nginx.conf), ``$remote_addr``
      is CF-Connecting-IP when the connection came from a trusted Cloudflare
      address and the peer's own address otherwise. So CF-Connecting-IP is
      used only when it equals X-Real-IP, i.e. when nginx accepted it; a
      forged CF-Connecting-IP yields the sender's real address (X-Real-IP).
      Without X-Real-IP (not through nginx), REMOTE_ADDR.

    Args:
        request: Django request.
        default: Returned when no address is known.
    """
    meta = request.META
    mode = settings.TRUSTED_PROXY_MODE

    if mode == "x-forwarded-for":
        x_forwarded_for = meta.get("HTTP_X_FORWARDED_FOR")
        if x_forwarded_for:
            return x_forwarded_for.split(",")[0].strip()
        return meta.get("REMOTE_ADDR") or default

    if mode == "cloudflare":
        real_ip = _normalized_ip(meta.get("HTTP_X_REAL_IP"))
        if real_ip:
            cf_ip = _normalized_ip(meta.get("HTTP_CF_CONNECTING_IP"))
            if cf_ip and cf_ip != real_ip:
                _warn_cloudflare_mismatch()
            return real_ip

    return _normalized_ip(meta.get("REMOTE_ADDR")) or default


def _warn_cloudflare_mismatch() -> None:
    """Log once per process that nginx did not accept CF-Connecting-IP.

    Expected now and then (a forged header from a non-Cloudflare peer). On
    every request it means nginx's real_ip include is not active and every
    client shares the proxy's address.
    """
    global _warned_cloudflare_mismatch
    if not _warned_cloudflare_mismatch:
        _warned_cloudflare_mismatch = True
        logger.warning(
            "TRUSTED_PROXY_MODE=cloudflare but CF-Connecting-IP differs from "
            "X-Real-IP: nginx did not accept it (non-Cloudflare peer, or the "
            "real_ip include is not enabled). Using X-Real-IP."
        )
