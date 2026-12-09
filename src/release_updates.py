from __future__ import annotations

import re
from urllib.parse import quote, urlparse

import requests

from .config import GITHUB_REPO, version_key
from .download_window import is_trusted_release_url, normalize_release_digest

_SEMVER_TAG = re.compile(r"^v?((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))(?:(_critical))?$", re.IGNORECASE)
_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _parse_tag(tag: str):
    match = _SEMVER_TAG.fullmatch(str(tag or "").strip())
    if not match:
        return None
    return match.group(1), bool(match.group(2))


def _github_json(url: str, timeout=(3, 8)) -> dict:
    response = requests.get(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "RobloxChat-UpdateChecker/1.1.0",
        },
        timeout=timeout,
        allow_redirects=False,
    )
    try:
        if 300 <= response.status_code < 400:
            raise RuntimeError("GitHub API returned an unexpected redirect")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("GitHub API returned an invalid release response")
        return payload
    finally:
        response.close()


def _candidate_from_release(release: dict, *, expected_version: str | None = None,
                            expected_critical: bool | None = None):
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise RuntimeError("GitHub Release is not a published stable release")
    tag = str(release.get("tag_name") or "").strip()
    parsed = _parse_tag(tag)
    if not parsed:
        raise RuntimeError("GitHub Release tag is not a supported semantic version")
    version, is_critical_tag = parsed
    if expected_version is not None and version_key(version) != version_key(expected_version):
        raise RuntimeError("GitHub critical release version does not match the required version")
    if expected_critical is not None and is_critical_tag is not expected_critical:
        raise RuntimeError("GitHub Release tag does not match the expected release type")

    assets = release.get("assets")
    if not isinstance(assets, list):
        assets = []
    installer = next((asset for asset in assets if isinstance(asset, dict)
                     and str(asset.get("name", "")).casefold() == "robloxchat.exe"), None)
    if installer is None:
        raise RuntimeError("GitHub Release does not contain RobloxChat.exe")

    url = installer.get("browser_download_url")
    digest = normalize_release_digest(installer.get("digest"))
    if not url or not is_trusted_release_url(url, expected_version=version):
        raise RuntimeError("GitHub Release installer URL is outside the configured trusted repository")
    asset_path = [part for part in urlparse(str(url)).path.split("/") if part]
    if len(asset_path) != 6 or asset_path[4] != tag or asset_path[5].casefold() != "robloxchat.exe":
        raise RuntimeError("GitHub Release installer URL does not match its release tag")
    if not digest:
        raise RuntimeError("GitHub Release installer has no valid SHA-256 digest")
    return {
        "version": version,
        "url": str(url),
        "digest": digest,
        "is_critical": bool(is_critical_tag),
        "tag": tag,
    }


def _server_minimum(route: str, session) -> tuple[str | None, str | None]:
    route = str(route or "").rstrip("/")
    if not route:
        return None, None
    response = session.get(
        f"{route}/update_info", timeout=(4, 10), allow_redirects=False
    )
    try:
        if 300 <= response.status_code < 400:
            raise RuntimeError("Update metadata endpoint returned an unexpected redirect")
        response.raise_for_status()
        info = response.json()
        if not isinstance(info, dict):
            raise RuntimeError("Update metadata response is invalid")
        minimum = str(info.get("minimum_version") or "").strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+", minimum):
            return None, None
        tag = str(info.get("critical_tag") or "").strip()
        parsed = _parse_tag(tag)
        if not parsed or not parsed[1] or version_key(parsed[0]) != version_key(minimum):
            tag = f"{minimum}_critical"
        return minimum, tag
    finally:
        response.close()


def _fetch_critical_release(minimum_version: str, tag: str):
    parsed = _parse_tag(tag)
    if not parsed or not parsed[1] or version_key(parsed[0]) != version_key(minimum_version):
        raise RuntimeError("Server supplied an invalid critical release tag")
    repo = str(GITHUB_REPO or "").strip()
    if not _REPO_PATTERN.fullmatch(repo):
        raise RuntimeError("Client release repository configuration is invalid")
    url = f"https://api.github.com/repos/{repo}/releases/tags/{quote(tag, safe='')}"
    try:
        release = _github_json(url)
    except requests.HTTPError as exc:
        if tag.startswith("v"):
            raise
        alternate = f"v{tag}"
        url = f"https://api.github.com/repos/{repo}/releases/tags/{quote(alternate, safe='')}"
        release = _github_json(url)
    candidate = _candidate_from_release(
        release, expected_version=minimum_version, expected_critical=True
    )
    return candidate


def _fetch_latest_candidate():
    repo = str(GITHUB_REPO or "").strip()
    if not _REPO_PATTERN.fullmatch(repo):
        raise RuntimeError("Client release repository configuration is invalid")
    latest_url = f"https://api.github.com/repos/{repo}/releases/latest"
    latest_release = _github_json(latest_url)
    return _candidate_from_release(latest_release)


def get_update_candidate(current_version: str, route: str, session):
    current_key = version_key(str(current_version))
    minimum = None
    critical_tag = None
    try:
        minimum, critical_tag = _server_minimum(route, session)
    except Exception as exc:
        print(f"Проверка обязательной версии недоступна: {type(exc).__name__}")

    if minimum and version_key(minimum) > current_key:
        try:
            return _fetch_critical_release(minimum, critical_tag)
        except Exception as critical_error:
            latest = _fetch_latest_candidate()
            if version_key(latest["version"]) >= version_key(minimum):
                latest["is_critical"] = True
                return latest
            raise RuntimeError("Mandatory update could not be verified") from critical_error

    candidate = _fetch_latest_candidate()
    if version_key(candidate["version"]) > current_key:
        return candidate
    return None
