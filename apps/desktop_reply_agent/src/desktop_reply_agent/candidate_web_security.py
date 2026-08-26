from __future__ import annotations

from http.cookies import CookieError, SimpleCookie
import secrets
from urllib.parse import urlsplit


class CandidateWebSessionSecurity:
    """In-memory browser session boundary for the loopback candidate UI."""

    SESSION_COOKIE_NAME = "candidate_web_session"
    CSRF_HEADER_NAME = "X-CSRF-Token"

    def __init__(self, *, port: int) -> None:
        if not 0 < port < 65_536:
            raise ValueError("candidate web port must be valid")
        self._session_token = secrets.token_urlsafe(48)
        self._csrf_token = secrets.token_urlsafe(48)
        self._allowed_hosts = frozenset(
            {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
                f"[::1]:{port}",
            }
        )

    @property
    def csrf_token(self) -> str:
        return self._csrf_token

    @property
    def session_cookie_header(self) -> str:
        return (
            f"{self.SESSION_COOKIE_NAME}={self._session_token}; "
            "Path=/api; HttpOnly; SameSite=Strict"
        )

    def host_is_allowed(self, host_header: str | None) -> bool:
        if not host_header:
            return False
        return host_header.strip().casefold() in self._allowed_hosts

    def origin_is_allowed(
        self,
        origin_header: str | None,
        *,
        host_header: str | None,
        required: bool,
    ) -> bool:
        if not origin_header:
            return not required
        if not self.host_is_allowed(host_header):
            return False
        try:
            origin = urlsplit(origin_header.strip())
            invalid_origin = (
                origin.scheme.casefold() != "http"
                or origin.username is not None
                or origin.password is not None
                or origin.query
                or origin.fragment
                or bool(origin.path)
            )
        except ValueError:
            return False
        if invalid_origin:
            return False
        return origin.netloc.casefold() == str(host_header).strip().casefold()

    def session_is_authenticated(self, cookie_header: str | None) -> bool:
        if not cookie_header:
            return False
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except CookieError:
            return False
        morsel = cookie.get(self.SESSION_COOKIE_NAME)
        if morsel is None:
            return False
        try:
            return secrets.compare_digest(morsel.value, self._session_token)
        except TypeError:
            return False

    def csrf_is_valid(self, csrf_header: str | None) -> bool:
        if not csrf_header:
            return False
        try:
            return secrets.compare_digest(str(csrf_header), self._csrf_token)
        except TypeError:
            return False
