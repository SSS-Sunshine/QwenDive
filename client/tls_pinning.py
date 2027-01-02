"""TLS Certificate SHA-256 Pinning & Safe Update URL Helpers for QwenDive Desktop Clients.

Eliminates blind `CERT_NONE` MITM exposure when connecting to self-signed bare-IP gateways:
  - Set `QWENDIVE_CERT_SHA256=<64-hex-sha256>` (colons/spaces/prefix allowed) in `.env` or build args.
  - Verifies the peer leaf certificate DER SHA-256 in constant time (`hmac.compare_digest`)
    IMMEDIATELY after the TLS handshake — before sending any HTTP request, Bearer token, or WS frame.
  - Enforces TLS 1.2+ and safe HTTPS update URLs (loopback HTTP allowed for local unit tests only).
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import os
import re
import ssl
import urllib.request
from typing import Any
from urllib.parse import urlsplit

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def normalize_cert_sha256(raw: str | None) -> str:
    """Normalize a SHA-256 certificate fingerprint to 64 lowercase hex chars (empty if unset)."""
    s = (raw or "").strip().lower()
    if not s:
        return ""
    if s.startswith("sha256:") or s.startswith("sha-256:"):
        s = s.split(":", 1)[1]
    cleaned = re.sub(r"[\s:_-]+", "", s)
    if not _HEX64_RE.fullmatch(cleaned):
        raise ValueError("Invalid QWENDIVE_CERT_SHA256 fingerprint (expected 64 hex characters)")
    return cleaned


def resolve_pinned_cert_sha256() -> str:
    raw = os.environ.get("QWENDIVE_CERT_SHA256", "").strip()
    if not raw:
        return ""
    return normalize_cert_sha256(raw)


def is_safe_update_url(url: str) -> bool:
    """Allow HTTPS update URLs (plus loopback HTTP for local development/testing only)."""
    sp = urlsplit((url or "").strip())
    scheme = sp.scheme.lower()
    host = (sp.hostname or "").lower()
    if scheme == "https" and bool(host):
        return True
    if scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


def make_ssl_context(*, allow_self_signed: bool = False, cert_sha256: str = "") -> ssl.SSLContext:
    """Build a TLSv1.2+ SSLContext. When `cert_sha256` is supplied, caller MUST invoke `verify_peer_cert_pin`."""
    pin = normalize_cert_sha256(cert_sha256)
    ctx = ssl.create_default_context()
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except Exception:
        pass
    if pin or allow_self_signed:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def verify_peer_cert_pin(ssl_obj: Any, expected_sha256: str) -> str:
    """Verify the negotiated peer certificate's DER SHA-256 matches `expected_sha256` in constant time."""
    pin = normalize_cert_sha256(expected_sha256)
    if not pin:
        return ""
    if ssl_obj is None:
        raise ssl.SSLCertVerificationError("TLS socket missing SSL object for certificate pin verification")
    der = ssl_obj.getpeercert(binary_form=True)
    if not der:
        raise ssl.SSLCertVerificationError("Peer did not present a TLS certificate")
    actual = hashlib.sha256(der).hexdigest().lower()
    if not hmac.compare_digest(actual, pin):
        raise ssl.SSLCertVerificationError(
            f"Server TLS certificate SHA-256 pin mismatch (expected {pin[:12]}..., got {actual[:12]}...)"
        )
    return actual


def verify_ws_cert_pin(ws: Any, expected_sha256: str) -> str:
    """Verify TLS pin on an established `websockets` client connection before sending any frames."""
    pin = normalize_cert_sha256(expected_sha256)
    if not pin:
        return ""
    transport = getattr(ws, "transport", None)
    ssl_obj = transport.get_extra_info("ssl_object") if transport is not None else None
    return verify_peer_cert_pin(ssl_obj, pin)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int | None = None, *, expected_sha256: str = "", **kwargs: Any):
        super().__init__(host, port=port, **kwargs)
        self._expected_sha256 = normalize_cert_sha256(expected_sha256)

    def connect(self) -> None:
        super().connect()
        if self._expected_sha256:
            try:
                verify_peer_cert_pin(self.sock, self._expected_sha256)
            except Exception:
                self.close()
                raise


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """urllib HTTPSHandler enforcing leaf-cert SHA-256 pinning before transmitting HTTP requests."""

    def __init__(self, *, context: ssl.SSLContext, expected_sha256: str = ""):
        super().__init__(context=context)
        self._expected_sha256 = normalize_cert_sha256(expected_sha256)

    def https_open(self, req: urllib.request.Request) -> Any:
        def _factory(host: str, **kwargs: Any) -> _PinnedHTTPSConnection:
            return _PinnedHTTPSConnection(host, expected_sha256=self._expected_sha256, **kwargs)

        return self.do_open(_factory, req, context=self._context)


def urlopen_pinned(
    req: urllib.request.Request | str,
    *,
    timeout: float = 8.0,
    allow_self_signed: bool = False,
    cert_sha256: str = "",
) -> Any:
    """Open an HTTP(S) request using leaf-cert SHA-256 pinning whenever `cert_sha256` is configured."""
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    pin = normalize_cert_sha256(cert_sha256)
    if url.lower().startswith("https://") and pin:
        ctx = make_ssl_context(allow_self_signed=True, cert_sha256=pin)
        opener = urllib.request.build_opener(PinnedHTTPSHandler(context=ctx, expected_sha256=pin))
        return opener.open(req, timeout=timeout)
    ctx = make_ssl_context(allow_self_signed=allow_self_signed) if url.lower().startswith("https://") else None
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)
