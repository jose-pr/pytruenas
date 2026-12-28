"""What TLS certificates the client trusts -- one decision for every leg.

The API websocket, the web shell and the HTTP side channels (upload, download)
all build their context here, so they cannot disagree. ``verify=True`` trusts
what the operating system trusts, as ``syshttp.tls`` builds it: the platform's
own verifier on Python 3.10+ (Windows CryptoAPI, the macOS Security framework,
OpenSSL with the system's CA paths elsewhere) and OpenSSL over the OS store on
3.9 -- what hostctl's own ``verify=True`` means. A CA
bundle, named by ``verify`` or by an environment variable, replaces that
trust; a caller's ``ssl.SSLContext`` is used as it is. certifi is never used.
"""

from __future__ import annotations

import os as _os
import ssl as _ssl
import typing as _ty

__all__ = ["Verify", "check", "context", "sslopt"]

#: Environment variables naming a CA bundle, in precedence order; the first one
#: set (non-empty) replaces the OS trust. ``REQUESTS_CA_BUNDLE``/``CURL_CA_BUNDLE``
#: are the ones ``requests`` honours and ``WEBSOCKET_CLIENT_CA_BUNDLE`` the one
#: websocket-client does. The platform verifiers of Windows and macOS ignore
#: ``SSL_CERT_FILE``, so it is read here for every platform.
CA_BUNDLE_ENV = (
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "WEBSOCKET_CLIENT_CA_BUNDLE",
)

#: ``True`` (the OS trust), ``False`` (no verification), a CA bundle path (a
#: file or an OpenSSL hashed directory), or a ready ``ssl.SSLContext``.
Verify = _ty.Union[bool, str, "_os.PathLike[str]", _ssl.SSLContext]


def check(verify: object) -> "bool | str | _ssl.SSLContext":
    """``verify`` validated and normalized: a path becomes ``str``.

    An empty string, or a spelling of a boolean given as a string, is a
    ``ValueError``: as a path it would name a bundle that verifies nothing.
    """
    if isinstance(verify, (bool, _ssl.SSLContext)):
        return verify
    if not isinstance(verify, (str, _os.PathLike)):
        raise TypeError(
            "verify must be a bool, a CA bundle path or an ssl.SSLContext, "
            f"not {type(verify).__name__}"
        )
    path = _os.fspath(verify)
    if not path.strip() or path.strip().casefold() in _BOOLEAN_WORDS:
        raise ValueError(f"verify={path!r} is not a CA bundle path; pass True or False")
    return path


_BOOLEAN_WORDS = frozenset(
    ("0", "1", "true", "false", "yes", "no", "on", "off", "none")
)


def context(verify: object) -> "_ssl.SSLContext | None":
    """A verifying client context for ``verify``, or ``None`` when it is off.

    No client certificate of the OS store is offered: a caller who wants one
    passes a context of their own.
    """
    from syshttp import tls

    return tls.client_context(
        check(verify), bundle_variables=CA_BUNDLE_ENV, client_certificates=False
    )


def sslopt(verify: object) -> "dict[str, object]":
    """websocket-client's ``sslopt`` for ``verify``."""
    ctx = context(verify)
    return {"cert_reqs": _ssl.CERT_NONE} if ctx is None else {"context": ctx}
