"""Login, registration, password reset, verification and account routes.

Paths, route names (and so OpenAPI operation ids), status codes, response
documentation and error codes match the fastapi-users routers that these
replace; ``tests/test_auth_contract.py`` pins them. Route functions have no
docstrings on purpose: FastAPI would publish them as OpenAPI descriptions.
"""

from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    Form,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import EmailStr

from miramedia.auth.db import User
from miramedia.auth.errors import ErrorCode, ErrorModel
from miramedia.auth.exceptions import (
    InvalidCurrentPasswordError,
    InvalidPasswordError,
    InvalidResetPasswordTokenError,
    InvalidUserIdError,
    InvalidVerifyTokenError,
    LastSuperuserError,
    SetupCompleteError,
    SetupRequiredError,
    UserAlreadyExistsError,
    UserAlreadyVerifiedError,
    UserInactiveError,
    UserNotFoundError,
)
from miramedia.auth.runtime import auth_runtime_store, password_accounts_enabled
from miramedia.auth.schemas import (
    OwnUserUpdate,
    SetupRequest,
    SetupStatus,
    UserCreate,
    UserRead,
    UserUpdate,
)
from miramedia.auth.second_factor import CODE_MAX_LENGTH
from miramedia.auth.transports import AuthenticationBackend, OpenAPIResponses
from miramedia.auth.users import (
    CachedJWTStrategy,
    UserManager,
    current_superuser_allow_unverified,
    current_user_allow_unverified,
    get_user_manager,
)

UserManagerDep = Annotated[UserManager, Depends(get_user_manager)]
AccountUserDep = Annotated[User, Depends(current_user_allow_unverified)]

# Copied as published, typo included, so the OpenAPI output does not change.
_INVALID_PASSWORD_EXAMPLE_REASON = "Password should beat least 3 characters"  # noqa: S105


def _bad_request(examples: dict[str, Any]) -> OpenAPIResponses:
    return {
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorModel,
            "content": {"application/json": {"examples": examples}},
        }
    }


def _invalid_password_example(code: ErrorCode, reason: str) -> dict[str, Any]:
    return {
        "summary": "Password validation failed.",
        "value": {"detail": {"code": code, "reason": reason}},
    }


_UNAUTHORIZED: OpenAPIResponses = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Missing token or inactive user."}
}
_ADMIN_TARGET: OpenAPIResponses = {
    **_UNAUTHORIZED,
    status.HTTP_403_FORBIDDEN: {"description": "Not a superuser."},
    status.HTTP_404_NOT_FOUND: {"description": "The user does not exist."},
}
_UPDATE_ERRORS = _bad_request(
    {
        ErrorCode.UPDATE_USER_EMAIL_ALREADY_EXISTS: {
            "summary": "A user with this email already exists.",
            "value": {"detail": ErrorCode.UPDATE_USER_EMAIL_ALREADY_EXISTS},
        },
        ErrorCode.UPDATE_USER_INVALID_PASSWORD: _invalid_password_example(
            ErrorCode.UPDATE_USER_INVALID_PASSWORD, _INVALID_PASSWORD_EXAMPLE_REASON
        ),
    }
)
_OWN_UPDATE_ERRORS = _bad_request(
    {
        **_UPDATE_ERRORS[status.HTTP_400_BAD_REQUEST]["content"]["application/json"][
            "examples"
        ],
        ErrorCode.UPDATE_USER_INVALID_CURRENT_PASSWORD: {
            "summary": "A new email or password needs the current password.",
            "value": {"detail": ErrorCode.UPDATE_USER_INVALID_CURRENT_PASSWORD},
        },
    }
)
_LAST_SUPERUSER: OpenAPIResponses = {
    status.HTTP_409_CONFLICT: {
        "model": ErrorModel,
        "description": "The change would leave no active administrator.",
    }
}


def get_auth_router(backend: AuthenticationBackend) -> APIRouter:
    router = APIRouter()
    login_responses: OpenAPIResponses = {
        **_bad_request(
            {
                ErrorCode.LOGIN_BAD_CREDENTIALS: {
                    "summary": "Bad credentials or the user is inactive.",
                    "value": {"detail": ErrorCode.LOGIN_BAD_CREDENTIALS},
                },
                ErrorCode.LOGIN_USER_NOT_VERIFIED: {
                    "summary": "The user is not verified.",
                    "value": {"detail": ErrorCode.LOGIN_USER_NOT_VERIFIED},
                },
                ErrorCode.LOGIN_SECOND_FACTOR_REQUIRED: {
                    "summary": "The password is correct, but `code` is missing.",
                    "value": {"detail": ErrorCode.LOGIN_SECOND_FACTOR_REQUIRED},
                },
                ErrorCode.LOGIN_SECOND_FACTOR_INVALID: {
                    "summary": "The code of the second factor is wrong or used.",
                    "value": {"detail": ErrorCode.LOGIN_SECOND_FACTOR_INVALID},
                },
            }
        ),
        **backend.transport.openapi_login_responses(),
    }

    @router.post("/login", name=f"auth:{backend.name}.login", responses=login_responses)
    async def login(
        request: Request,
        credentials: Annotated[OAuth2PasswordRequestForm, Depends()],
        user_manager: UserManagerDep,
        strategy: Annotated[CachedJWTStrategy, Depends(backend.get_strategy)],
        code: Annotated[str, Form(max_length=CODE_MAX_LENGTH)] = "",
    ) -> Response:
        user = await user_manager.authenticate(credentials)
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ErrorCode.LOGIN_BAD_CREDENTIALS,
            )
        if error := await user_manager.second_factor_error(user, code):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=error)
        response = await backend.login(
            strategy, user, user_manager, request.headers.get("user-agent")
        )
        await user_manager.on_after_login(user)
        return response

    @router.post(
        "/logout",
        name=f"auth:{backend.name}.logout",
        dependencies=[Depends(current_user_allow_unverified)],
        responses={**_UNAUTHORIZED, **backend.transport.openapi_logout_responses()},
    )
    async def logout(
        user_manager: UserManagerDep,
        token: Annotated[str | None, Depends(backend.transport.scheme)],
        strategy: Annotated[CachedJWTStrategy, Depends(backend.get_strategy)],
    ) -> Response:
        if token is not None:
            await strategy.destroy_token(token, user_manager)
        return await backend.logout()

    return router


def get_setup_router() -> APIRouter:
    router = APIRouter()

    @router.get("/setup", name="setup:status")
    async def get_setup_status(user_manager: UserManagerDep) -> SetupStatus:
        # Only while someone can do it: with the form, or with a provider login.
        possible = (
            password_accounts_enabled() or auth_runtime_store.get_active().oidc_enabled
        )
        return SetupStatus(
            setup_required=possible and await user_manager.user_db.is_empty()
        )

    @router.post(
        "/setup",
        status_code=status.HTTP_201_CREATED,
        name="setup:create_admin",
        responses={
            **_bad_request(
                {
                    ErrorCode.SETUP_INVALID_PASSWORD: _invalid_password_example(
                        ErrorCode.SETUP_INVALID_PASSWORD,
                        "Password must be at least 8 characters",
                    ),
                }
            ),
            status.HTTP_403_FORBIDDEN: {
                "model": ErrorModel,
                "description": "Password login is disabled.",
            },
            status.HTTP_409_CONFLICT: {
                "model": ErrorModel,
                "description": "The setup is already complete.",
                "content": {
                    "application/json": {
                        "example": {"detail": ErrorCode.SETUP_ALREADY_COMPLETE}
                    }
                },
            },
        },
    )
    async def create_setup_admin(
        setup: SetupRequest, user_manager: UserManagerDep
    ) -> UserRead:
        try:
            user = await user_manager.create_first_admin(setup.email, setup.password)
        except SetupCompleteError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=ErrorCode.SETUP_ALREADY_COMPLETE,
            ) from exc
        except InvalidPasswordError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": ErrorCode.SETUP_INVALID_PASSWORD,
                    "reason": exc.reason,
                },
            ) from exc
        return UserRead.model_validate(user)

    return router


def get_register_router() -> APIRouter:
    router = APIRouter()

    @router.post(
        "/register",
        status_code=status.HTTP_201_CREATED,
        name="register:register",
        responses=_bad_request(
            {
                ErrorCode.REGISTER_USER_ALREADY_EXISTS: {
                    "summary": "A user with this email already exists.",
                    "value": {"detail": ErrorCode.REGISTER_USER_ALREADY_EXISTS},
                },
                ErrorCode.REGISTER_INVALID_PASSWORD: _invalid_password_example(
                    ErrorCode.REGISTER_INVALID_PASSWORD,
                    _INVALID_PASSWORD_EXAMPLE_REASON,
                ),
            }
        ),
    )
    async def register(
        user_create: UserCreate, user_manager: UserManagerDep
    ) -> UserRead:
        try:
            created_user = await user_manager.create(user_create, safe=True)
        except SetupRequiredError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=ErrorCode.SETUP_REQUIRED,
            ) from exc
        except UserAlreadyExistsError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ErrorCode.REGISTER_USER_ALREADY_EXISTS,
            ) from exc
        except InvalidPasswordError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": ErrorCode.REGISTER_INVALID_PASSWORD,
                    "reason": exc.reason,
                },
            ) from exc
        return UserRead.model_validate(created_user)

    return router


def get_reset_password_router() -> APIRouter:
    router = APIRouter()

    @router.post(
        "/forgot-password",
        status_code=status.HTTP_202_ACCEPTED,
        name="reset:forgot_password",
    )
    async def forgot_password(
        email: Annotated[EmailStr, Body(embed=True)],
        user_manager: UserManagerDep,
        background_tasks: BackgroundTasks,
    ) -> None:
        # Same response for unknown and inactive users: no account enumeration.
        try:
            user = await user_manager.get_by_email(email)
        except UserNotFoundError:
            return
        if user.is_active:
            # Hash and send after the answer, so its time does not reveal accounts.
            background_tasks.add_task(user_manager.forgot_password, user)

    @router.post(
        "/reset-password",
        name="reset:reset_password",
        responses=_bad_request(
            {
                ErrorCode.RESET_PASSWORD_BAD_TOKEN: {
                    "summary": "Bad or expired token.",
                    "value": {"detail": ErrorCode.RESET_PASSWORD_BAD_TOKEN},
                },
                ErrorCode.RESET_PASSWORD_INVALID_PASSWORD: _invalid_password_example(
                    ErrorCode.RESET_PASSWORD_INVALID_PASSWORD,
                    "Password should be at least 3 characters",
                ),
            }
        ),
    )
    async def reset_password(
        token: Annotated[str, Body()],
        password: Annotated[str, Body()],
        user_manager: UserManagerDep,
    ) -> None:
        try:
            await user_manager.reset_password(token, password)
        except (
            InvalidResetPasswordTokenError,
            UserNotFoundError,
            UserInactiveError,
        ) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ErrorCode.RESET_PASSWORD_BAD_TOKEN,
            ) from exc
        except InvalidPasswordError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": ErrorCode.RESET_PASSWORD_INVALID_PASSWORD,
                    "reason": exc.reason,
                },
            ) from exc

    return router


def get_verify_router() -> APIRouter:
    router = APIRouter()

    @router.post(
        "/request-verify-token",
        status_code=status.HTTP_202_ACCEPTED,
        name="verify:request-token",
    )
    async def request_verify_token(
        email: Annotated[EmailStr, Body(embed=True)],
        user_manager: UserManagerDep,
    ) -> None:
        try:
            user = await user_manager.get_by_email(email)
            await user_manager.request_verify(user)
        except (UserNotFoundError, UserInactiveError, UserAlreadyVerifiedError):
            pass

    @router.post(
        "/verify",
        name="verify:verify",
        responses=_bad_request(
            {
                ErrorCode.VERIFY_USER_BAD_TOKEN: {
                    "summary": "Bad token, not existing user or"
                    " not the e-mail currently set for the user.",
                    "value": {"detail": ErrorCode.VERIFY_USER_BAD_TOKEN},
                },
                ErrorCode.VERIFY_USER_ALREADY_VERIFIED: {
                    "summary": "The user is already verified.",
                    "value": {"detail": ErrorCode.VERIFY_USER_ALREADY_VERIFIED},
                },
            }
        ),
    )
    async def verify(
        token: Annotated[str, Body(embed=True)],
        user_manager: UserManagerDep,
    ) -> UserRead:
        try:
            user = await user_manager.verify(token)
        except (InvalidVerifyTokenError, UserNotFoundError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ErrorCode.VERIFY_USER_BAD_TOKEN,
            ) from exc
        except UserAlreadyVerifiedError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ErrorCode.VERIFY_USER_ALREADY_VERIFIED,
            ) from exc
        return UserRead.model_validate(user)

    return router


async def _get_user_or_404(
    id: str,  # noqa: A002 -- path parameter name is part of the API
    user_manager: UserManagerDep,
) -> User:
    try:
        return await user_manager.get(user_manager.parse_id(id))
    except (UserNotFoundError, InvalidUserIdError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND) from exc


TargetUserDep = Annotated[User, Depends(_get_user_or_404)]


def _update_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LastSuperuserError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=ErrorCode.LAST_SUPERUSER
        )
    if isinstance(exc, InvalidCurrentPasswordError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ErrorCode.UPDATE_USER_INVALID_CURRENT_PASSWORD,
        )
    if isinstance(exc, InvalidPasswordError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": ErrorCode.UPDATE_USER_INVALID_PASSWORD,
                "reason": exc.reason,
            },
        )
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=ErrorCode.UPDATE_USER_EMAIL_ALREADY_EXISTS,
    )


def get_users_router() -> APIRouter:
    router = APIRouter()

    @router.get(
        "/me",
        name="users:current_user",
        responses=_UNAUTHORIZED,
    )
    async def me(user: AccountUserDep) -> UserRead:
        return UserRead.model_validate(user)

    @router.patch(
        "/me",
        dependencies=[Depends(current_user_allow_unverified)],
        name="users:patch_current_user",
        responses={**_UNAUTHORIZED, **_OWN_UPDATE_ERRORS},
    )
    async def update_me(
        user_update: OwnUserUpdate,
        user: AccountUserDep,
        user_manager: UserManagerDep,
    ) -> UserRead:
        # The auth dependency can return a cached, detached copy of the user.
        # Write to the row from this request's session instead.
        try:
            stored = await user_manager.get(user.id)
        except UserNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED) from exc
        try:
            updated = await user_manager.update_own(user_update, stored)
        except (
            InvalidCurrentPasswordError,
            InvalidPasswordError,
            UserAlreadyExistsError,
        ) as exc:
            raise _update_error(exc) from exc
        return UserRead.model_validate(updated)

    @router.get(
        "/{id}",
        dependencies=[Depends(current_superuser_allow_unverified)],
        name="users:user",
        responses=_ADMIN_TARGET,
    )
    async def get_user(user: TargetUserDep) -> UserRead:
        return UserRead.model_validate(user)

    @router.patch(
        "/{id}",
        dependencies=[Depends(current_superuser_allow_unverified)],
        name="users:patch_user",
        responses={**_ADMIN_TARGET, **_UPDATE_ERRORS, **_LAST_SUPERUSER},
    )
    async def update_user(
        user_update: UserUpdate,
        user: TargetUserDep,
        user_manager: UserManagerDep,
    ) -> UserRead:
        try:
            updated = await user_manager.update(user_update, user, safe=False)
        except (
            InvalidPasswordError,
            LastSuperuserError,
            UserAlreadyExistsError,
        ) as exc:
            raise _update_error(exc) from exc
        return UserRead.model_validate(updated)

    @router.delete(
        "/{id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        dependencies=[Depends(current_superuser_allow_unverified)],
        name="users:delete_user",
        responses={**_ADMIN_TARGET, **_LAST_SUPERUSER},
    )
    async def delete_user(user: TargetUserDep, user_manager: UserManagerDep) -> None:
        try:
            await user_manager.delete(user)
        except LastSuperuserError as exc:
            raise _update_error(exc) from exc

    return router
