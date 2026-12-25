"""How a session token reaches the client: a cookie or a bearer token.

Cookie and response shapes match what fastapi-users sent, so existing
browsers and API clients keep working.
"""

import uuid
from collections.abc import Callable
from typing import Any, Literal, Protocol

from fastapi import Response, status
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie, OAuth2PasswordBearer

from miramedia.auth.db import User
from miramedia.core.schemas import ResponseModel

SESSION_COOKIE_NAME = "fastapiusersauth"

OpenAPIResponses = dict[int | str, dict[str, Any]]


class BearerResponse(ResponseModel):
    access_token: str
    token_type: str


class _Strategy(Protocol):
    async def write_token(self, user: User) -> str: ...


class _SessionRecorder(Protocol):
    async def record_login_session(
        self, user_id: uuid.UUID, token: str, user_agent: str | None
    ) -> None: ...


class CookieTransport:
    def __init__(
        self,
        cookie_name: str = SESSION_COOKIE_NAME,
        cookie_max_age: int | None = None,
        cookie_path: str = "/",
        cookie_domain: str | None = None,
        cookie_secure: bool = True,
        cookie_httponly: bool = True,
        cookie_samesite: Literal["lax", "strict", "none"] = "lax",
    ) -> None:
        self.cookie_name = cookie_name
        self.cookie_max_age = cookie_max_age
        self.cookie_path = cookie_path
        self.cookie_domain = cookie_domain
        self.cookie_secure = cookie_secure
        self.cookie_httponly = cookie_httponly
        self.cookie_samesite = cookie_samesite
        self.scheme = APIKeyCookie(name=self.cookie_name, auto_error=False)

    async def get_login_response(self, token: str) -> Response:
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        return self._set_login_cookie(response, token)

    async def get_logout_response(self) -> Response:
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        response.set_cookie(
            self.cookie_name,
            "",
            max_age=0,
            path=self.cookie_path,
            domain=self.cookie_domain,
            secure=self.cookie_secure,
            httponly=self.cookie_httponly,
            samesite=self.cookie_samesite,
        )
        return response

    def _set_login_cookie(self, response: Response, token: str) -> Response:
        response.set_cookie(
            self.cookie_name,
            token,
            max_age=self.cookie_max_age,
            path=self.cookie_path,
            domain=self.cookie_domain,
            secure=self.cookie_secure,
            httponly=self.cookie_httponly,
            samesite=self.cookie_samesite,
        )
        return response

    @staticmethod
    def openapi_login_responses() -> OpenAPIResponses:
        return {status.HTTP_204_NO_CONTENT: {"model": None}}

    @staticmethod
    def openapi_logout_responses() -> OpenAPIResponses:
        return {status.HTTP_204_NO_CONTENT: {"model": None}}


class BearerTransport:
    def __init__(self, token_url: str, *, name: str) -> None:
        self.scheme = OAuth2PasswordBearer(
            token_url, scheme_name=name, auto_error=False
        )

    async def get_login_response(self, token: str) -> Response:
        body = BearerResponse(access_token=token, token_type="bearer")  # noqa: S106
        return JSONResponse(body.model_dump())

    async def get_logout_response(self) -> Response:
        # A bearer token is not stored by the client for us to clear.
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @staticmethod
    def openapi_login_responses() -> OpenAPIResponses:
        return {
            status.HTTP_200_OK: {
                "model": BearerResponse,
                "content": {
                    "application/json": {
                        "example": {
                            "access_token": "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJ1"
                            "c2VyX2lkIjoiOTIyMWZmYzktNjQwZi00MzcyLTg2Z"
                            "DMtY2U2NDJjYmE1NjAzIiwiYXVkIjoiZmFzdGFwaS"
                            "11c2VyczphdXRoIiwiZXhwIjoxNTcxNTA0MTkzfQ."
                            "M10bjOe45I5Ncu_uXvOmVV8QxnL-nZfcH96U90JaocI",
                            "token_type": "bearer",
                        }
                    }
                },
            },
        }

    @staticmethod
    def openapi_logout_responses() -> OpenAPIResponses:
        return {}


class AuthenticationBackend:
    """A named pair of transport and token strategy, used by login routes."""

    def __init__(
        self,
        name: str,
        transport: CookieTransport | BearerTransport,
        get_strategy: Callable[[], _Strategy],
    ) -> None:
        self.name = name
        self.transport = transport
        self.get_strategy = get_strategy

    async def login(
        self,
        strategy: _Strategy,
        user: User,
        user_manager: _SessionRecorder,
        user_agent: str | None,
    ) -> Response:
        token = await strategy.write_token(user)
        await user_manager.record_login_session(user.id, token, user_agent)
        return await self.transport.get_login_response(token)

    async def logout(self) -> Response:
        return await self.transport.get_logout_response()
