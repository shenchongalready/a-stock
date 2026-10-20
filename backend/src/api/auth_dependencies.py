from __future__ import annotations

from fastapi import Cookie, Depends, Header, HTTPException, Request, status

from src.services.ops.auth_service import (
    AUTH_COOKIE_NAME,
    CurrentUser,
    api_token_allows_request,
    get_user_by_api_token,
    get_user_by_session_token,
)


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


def current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    session_cookie: str | None = Cookie(default=None, alias=AUTH_COOKIE_NAME),
) -> CurrentUser:
    token = _bearer_token(authorization)
    if not token:
        # PERF-AUDIT ④：session 路下,http 中间件(main.py)已鉴权 + 设 request.state.current_user → 复用,
        # 免每受保护请求重复 session 查询 + idle touch 写(鉴权 2×→1×)。仅 session 路:api-token 需逐路由
        # scope 校验(中间件不做 route-specific),故走原逻辑。
        cached = getattr(request.state, "current_user", None)
        if cached is not None:
            return cached
    user = get_user_by_api_token(token) if token else None
    if user is not None and not api_token_allows_request(user.api_token_scopes, method=request.method, path=request.url.path):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="api token scope not permitted")
    if user is None:
        user = get_user_by_session_token(session_cookie)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    request.state.current_user = user
    return user


def optional_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    session_cookie: str | None = Cookie(default=None, alias=AUTH_COOKIE_NAME),
) -> CurrentUser | None:
    token = _bearer_token(authorization)
    user = get_user_by_api_token(token) if token else None
    if user is not None and not api_token_allows_request(user.api_token_scopes, method=request.method, path=request.url.path):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="api token scope not permitted")
    if user is None:
        user = get_user_by_session_token(session_cookie)
    request.state.current_user = user
    return user


def admin_user(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin permission required")
    return user
