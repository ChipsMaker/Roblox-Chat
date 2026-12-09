from __future__ import annotations

import re

_URL_RE = re.compile(r"(?i)\b(?:https?|wss?)://[^\s<>\"'`]+")
_DOMAIN_RE = re.compile(
    r"(?i)(?<![@\w.-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}"
    r"(?::\d+)?(?:/[^\s<>\"'`)]*)?"
)
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:/[^\s<>\"'`)]*)?")
_RELATIVE_URL_RE = re.compile(r"(?i)(\burl:\s*)(?:/[^\s<>\"'`]*)")


def safe_error_text(error, fallback: str = "Произошла ошибка. Повторите попытку.", limit: int = 280) -> str:
    if error is None:
        return fallback

    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        known = {
            400: "Сервер не смог обработать запрос (HTTP 400).",
            401: "Требуется повторная авторизация (HTTP 401).",
            403: "Сервер отклонил запрос (HTTP 403).",
            404: "Запрошенный ресурс не найден (HTTP 404).",
            409: "Операция конфликтует с текущим состоянием (HTTP 409).",
            413: "Файл превышает допустимый размер (максимум 1 ГБ).",
            422: "Сервер отклонил данные запроса (HTTP 422).",
            429: "Слишком много запросов. Попробуйте позже (HTTP 429).",
        }
        if status in known:
            return known[status]
        if 500 <= status <= 599:
            return f"Внутренняя ошибка сервера (HTTP {status})."
        return f"Ошибка запроса (HTTP {status})."

    kind = type(error).__name__.lower()
    if "timeout" in kind:
        return "Время ожидания ответа сервера истекло."
    if "connection" in kind or "network" in kind:
        return "Не удалось установить соединение с сервером."
    if "toomanyredirects" in kind:
        return "Сервер вернул недопустимое перенаправление."

    text = str(error).strip()
    if not text:
        return fallback
    text = _URL_RE.sub("[адрес скрыт]", text)
    text = _DOMAIN_RE.sub("[адрес скрыт]", text)
    text = _IPV4_RE.sub("[адрес скрыт]", text)
    text = _RELATIVE_URL_RE.sub(r"\1[адрес скрыт]", text)
    text = re.sub(r"(?i)\s+for url:\s*\[адрес скрыт\]", "", text)
    text = re.sub(r"(?i)\bhost\s*=\s*['\"]?\[адрес скрыт\]['\"]?", "host=[адрес скрыт]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] if text else fallback
