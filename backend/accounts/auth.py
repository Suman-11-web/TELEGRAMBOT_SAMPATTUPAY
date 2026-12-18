"""JWT authentication with token_version revocation and merchant RBAC permissions."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone as dt_timezone

import jwt
from django.conf import settings
from rest_framework import authentication, exceptions, permissions

from accounts.models import Merchant, MerchantUser


def hash_verification_token(raw_token: str) -> str:
    return hashlib.sha256(f"{settings.SECRET_KEY}:{raw_token}".encode("utf-8")).hexdigest()


def sign_merchant_jwt(user: MerchantUser) -> str:
    now = datetime.now(dt_timezone.utc)
    payload = {
        "sub": str(user.id),
        "mid": str(user.merchant_id) if user.merchant_id else "",
        "email": user.email,
        "role": user.role,
        "tv": int(user.token_version),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=settings.JWT_EXPIRES_HOURS)).timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def decode_merchant_jwt(token: str) -> dict:
    return jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])


class MerchantJWTAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"

    def authenticate_header(self, request) -> str:
        return self.keyword

    def authenticate(self, request):
        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        if not auth_header.startswith(f"{self.keyword} "):
            return None
        raw_token = auth_header[len(self.keyword) + 1 :].strip()
        if not raw_token:
            return None
        try:
            payload = decode_merchant_jwt(raw_token)
        except jwt.ExpiredSignatureError:
            raise exceptions.AuthenticationFailed("Session expired. Please log in again.")
        except jwt.InvalidTokenError:
            raise exceptions.AuthenticationFailed("Invalid authentication token.")

        user = (
            MerchantUser.objects.select_related("merchant")
            .filter(id=payload.get("sub"), is_active=True)
            .first()
        )
        if not user or not user.merchant:
            raise exceptions.AuthenticationFailed("Account not found or inactive.")
        if int(user.token_version) != int(payload.get("tv", -1)):
            raise exceptions.AuthenticationFailed("Session has been revoked.")
        if user.merchant.status == Merchant.STATUS_SUSPENDED:
            raise exceptions.AuthenticationFailed("Merchant account is suspended.")
        return (user, payload)


class IsMerchantMember(permissions.BasePermission):
    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and getattr(user, "merchant_id", None))


def require_roles(*allowed_roles: str):
    class RolePermission(permissions.BasePermission):
        def has_permission(self, request, view) -> bool:
            user = getattr(request, "user", None)
            if not (user and user.is_authenticated and getattr(user, "merchant_id", None)):
                return False
            return user.role in allowed_roles

    return RolePermission
