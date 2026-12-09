from __future__ import annotations

import websockets


class NoRedirectWebSocketConnect(websockets.connect):

    def process_redirect(self, exc):
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        headers = getattr(response, "headers", None)

        if status is None:
            status = getattr(exc, "status_code", None)
        if headers is None:
            headers = getattr(exc, "headers", None)

        try:
            location = headers.get("Location") if headers is not None else None
        except Exception:
            location = None

        if status in {300, 301, 302, 303, 307, 308} and location:
            return ValueError("WebSocket HTTP redirects are disabled to protect device credentials")

        return exc
