from __future__ import annotations

from urllib.parse import urljoin, urlsplit
import requests


def _origin(url: str):
    parsed = urlsplit(str(url or ""))
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return None
    if parsed.username or parsed.password:
        return None
    if not scheme or not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else None
    return scheme, host, port


class SameOriginSession(requests.Session):

    def get_redirect_target(self, resp):
        target = super().get_redirect_target(resp)
        if not target:
            return None
        resolved = urljoin(resp.url, target)
        source_origin = _origin(resp.url)
        target_origin = _origin(resolved)
        if (source_origin is None or target_origin is None
                or source_origin != target_origin or source_origin[0] != "https"):
            raise requests.exceptions.TooManyRedirects(
                "Cross-origin or non-HTTPS redirect blocked to protect device credentials",
                response=resp,
            )
        return target
