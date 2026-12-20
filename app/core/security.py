import asyncio
import ipaddress
import re
import secrets
import socket
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, urlunparse

from app.core.config import Settings
from app.core.errors import FluxaError

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.internal",
}

UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
MULTI_SPACE_RE = re.compile(r"\s+")
MULTI_UNDERSCORE_RE = re.compile(r"_{2,}")

RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def normalize_url(raw_url: str) -> str:
    trimmed = raw_url.strip()
    if not trimmed or len(trimmed) > 2048:
        raise FluxaError(
            code="INVALID_URL",
            message="The supplied URL is empty or exceeds the maximum allowed length.",
            status_code=400,
            recovery="Paste a valid HTTP or HTTPS video URL under 2048 characters.",
        )

    parsed = urlparse(trimmed)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise FluxaError(
            code="INVALID_URL",
            message="Only HTTP and HTTPS URLs are supported.",
            status_code=400,
            recovery="Make sure your link begins with https:// or http://.",
        )

    if not parsed.hostname:
        raise FluxaError(
            code="INVALID_URL",
            message="The supplied URL does not contain a valid hostname.",
            status_code=400,
            recovery="Copy the complete link including the domain name.",
        )

    if parsed.username or parsed.password:
        raise FluxaError(
            code="INVALID_URL",
            message="URLs containing embedded credentials are not allowed.",
            status_code=400,
            recovery="Remove any username or password from the URL and try again.",
        )

    # Drop fragment identifier; keep scheme, lowercased host, port, path, query
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        netloc = f"[{host}]"
    else:
        netloc = host
    if parsed.port is not None:
        default_port = 443 if scheme == "https" else 80
        if parsed.port != default_port:
            netloc = f"{netloc}:{parsed.port}"

    return urlunparse((scheme, netloc, parsed.path or "/", parsed.params, parsed.query, ""))


async def validate_remote_url(raw_url: str, settings: Settings) -> str:
    """Validate URL format, HTTPS policy, hostname rules, and resolved IPs against SSRF."""
    normalized = normalize_url(raw_url)
    parsed = urlparse(normalized)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower().rstrip(".")

    if settings.require_https and scheme != "https":
        raise FluxaError(
            code="HTTPS_REQUIRED",
            message="Only HTTPS URLs are permitted by server policy.",
            status_code=400,
            recovery="Use an https:// URL for this media source.",
        )

    if not settings.allow_private_urls:
        if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
            raise FluxaError(
                code="SSRF_BLOCKED",
                message="Local or internal hostnames are blocked for security.",
                status_code=403,
                recovery="Provide a publicly accessible HTTP or HTTPS media URL.",
            )

        # If hostname is a literal IP, validate directly
        try:
            literal_ip = ipaddress.ip_address(hostname)
            if _is_forbidden_ip(literal_ip):
                raise FluxaError(
                    code="SSRF_BLOCKED",
                    message="Private, loopback, or reserved IP addresses are blocked.",
                    status_code=403,
                    recovery="Provide a publicly accessible video URL.",
                )
            return normalized
        except ValueError:
            pass

        # Resolve DNS asynchronously in thread pool and verify every returned IP
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            loop = asyncio.get_running_loop()
            addr_info = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise FluxaError(
                code="DNS_RESOLUTION_FAILED",
                message=f"Could not resolve hostname '{hostname}'.",
                status_code=502,
                recovery="Verify the URL domain is spelled correctly and reachable.",
            ) from exc

        if not addr_info:
            raise FluxaError(
                code="DNS_RESOLUTION_FAILED",
                message=f"Hostname '{hostname}' did not resolve to any IP address.",
                status_code=502,
                recovery="Check the URL and try again.",
            )

        for info in addr_info:
            ip_str = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if _is_forbidden_ip(ip_obj):
                raise FluxaError(
                    code="SSRF_BLOCKED",
                    message="The target host resolves to a restricted or private network address.",
                    status_code=403,
                    recovery="Provide a publicly accessible media URL.",
                )

    return normalized


def sanitize_filename(raw_name: str, fallback: str = "fluxa_media", max_len: int = 120) -> str:
    cleaned = UNSAFE_FILENAME_RE.sub("_", raw_name or "")
    cleaned = cleaned.replace("..", "_").strip(" ._-")
    cleaned = MULTI_SPACE_RE.sub(" ", cleaned)
    cleaned = MULTI_UNDERSCORE_RE.sub("_", cleaned)
    if not cleaned:
        cleaned = fallback
    stem_upper = cleaned.upper().split(".")[0]
    if stem_upper in RESERVED_WINDOWS_NAMES:
        cleaned = f"media_{cleaned}"
    return cleaned[:max_len].strip(" ._") or fallback


def ensure_safe_child(base_dir: Path, filename: str) -> Path:
    base_resolved = base_dir.resolve()
    target = (base_resolved / filename).resolve()
    if not target.is_relative_to(base_resolved) or target == base_resolved:
        raise FluxaError(
            code="INVALID_PATH",
            message="Requested file path is outside managed storage.",
            status_code=403,
        )
    return target


def verify_auth_token(provided: Optional[str], settings: Settings) -> bool:
    expected = settings.api_auth_token.strip()
    if not expected:
        return True
    if not provided:
        return False
    return secrets.compare_digest(provided.strip(), expected)
