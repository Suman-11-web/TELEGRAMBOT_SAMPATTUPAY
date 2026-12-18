"""Merchant registration, login/logout, email verification, profile, SampattuPay config, and audit views."""

from __future__ import annotations

import secrets

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from accounts.auth import (
    IsMerchantMember,
    hash_verification_token,
    require_roles,
    sign_merchant_jwt,
)
from accounts.models import AuditLog, Merchant, MerchantUser, record_audit_log
from core.validators import validate_strong_password, validate_uploaded_image


class RegisterView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        email = str(request.data.get("email") or "").strip().lower()
        password = str(request.data.get("password") or "")
        store_name = str(request.data.get("store_name") or "").strip()[:160]
        full_name = str(request.data.get("full_name") or "").strip()[:120]
        contact_phone = str(request.data.get("contact_phone") or "").strip()[:32]

        if not email or "@" not in email:
            return Response({"error": "Valid email address is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not store_name:
            return Response({"error": "Store name is required."}, status=status.HTTP_400_BAD_REQUEST)
        ok_pw, err_pw = validate_strong_password(password)
        if not ok_pw:
            return Response({"error": err_pw}, status=status.HTTP_400_BAD_REQUEST)
        if MerchantUser.objects.filter(email__iexact=email).exists():
            return Response({"error": "An account with this email already exists."}, status=status.HTTP_409_CONFLICT)

        raw_verify_token = secrets.token_urlsafe(24)
        with transaction.atomic():
            merchant = Merchant.objects.create(
                store_name=store_name,
                contact_email=email,
                contact_phone=contact_phone,
                sampattupay_base_url=settings.SAMPATTUPAY_DEFAULT_BASE_URL,
            )
            user = MerchantUser.objects.create_user(
                email=email,
                password=password,
                merchant=merchant,
                full_name=full_name or store_name,
                role=MerchantUser.ROLE_OWNER,
                email_verified=False,
                email_verification_token_hash=hash_verification_token(raw_verify_token),
                last_login_at=timezone.now(),
            )
            record_audit_log(
                merchant,
                "merchant.registered",
                actor_email=user.email,
                resource_type="merchant",
                resource_id=str(merchant.id),
                request=request,
            )

        token = sign_merchant_jwt(user)
        resp_data = {
            "token": token,
            "user": user.to_dict(),
            "merchant": merchant.to_profile_dict(request),
        }
        if settings.DEBUG:
            resp_data["dev_email_verification_token"] = raw_verify_token
        return Response(resp_data, status=status.HTTP_201_CREATED)


class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        email = str(request.data.get("email") or "").strip().lower()
        password = str(request.data.get("password") or "")
        user = MerchantUser.objects.select_related("merchant").filter(email__iexact=email, is_active=True).first()
        if not user or not user.check_password(password) or not user.merchant:
            return Response({"error": "Invalid email or password."}, status=status.HTTP_401_UNAUTHORIZED)
        if user.merchant.status == Merchant.STATUS_SUSPENDED:
            return Response({"error": "Merchant account is suspended."}, status=status.HTTP_403_FORBIDDEN)

        user.last_login_at = timezone.now()
        user.save(update_fields=["last_login_at", "updated_at"])
        record_audit_log(
            user.merchant,
            "merchant.login",
            actor_email=user.email,
            resource_type="user",
            resource_id=str(user.id),
            request=request,
        )
        return Response(
            {
                "token": sign_merchant_jwt(user),
                "user": user.to_dict(),
                "merchant": user.merchant.to_profile_dict(request),
            }
        )


class LogoutView(APIView):
    permission_classes = [IsMerchantMember]

    def post(self, request):
        user: MerchantUser = request.user
        user.token_version += 1
        user.save(update_fields=["token_version", "updated_at"])
        record_audit_log(
            user.merchant,
            "merchant.logout",
            actor_email=user.email,
            resource_type="user",
            resource_id=str(user.id),
            request=request,
        )
        return Response({"ok": True, "message": "Logged out and session revoked."})


class VerifyEmailView(APIView):
    permission_classes = [IsMerchantMember]

    def post(self, request):
        user: MerchantUser = request.user
        token = str(request.data.get("token") or "").strip()
        if not token or user.email_verification_token_hash != hash_verification_token(token):
            return Response({"error": "Invalid verification token."}, status=status.HTTP_400_BAD_REQUEST)
        user.email_verified = True
        user.email_verification_token_hash = ""
        user.save(update_fields=["email_verified", "email_verification_token_hash", "updated_at"])
        record_audit_log(
            user.merchant,
            "merchant.email_verified",
            actor_email=user.email,
            resource_type="user",
            resource_id=str(user.id),
            request=request,
        )
        return Response({"ok": True, "user": user.to_dict()})


class MerchantProfileView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        return Response(
            {
                "user": request.user.to_dict(),
                "merchant": request.user.merchant.to_profile_dict(request),
            }
        )

    def patch(self, request):
        if request.user.role not in (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        merchant: Merchant = request.user.merchant
        for field, max_len in [
            ("store_name", 160),
            ("description", 2000),
            ("contact_email", 254),
            ("contact_phone", 32),
            ("support_telegram_handle", 64),
        ]:
            if field in request.data:
                setattr(merchant, field, str(request.data.get(field) or "").strip()[:max_len])
        merchant.save()
        record_audit_log(
            merchant,
            "merchant.profile_updated",
            actor_email=request.user.email,
            resource_type="merchant",
            resource_id=str(merchant.id),
            request=request,
        )
        return Response({"merchant": merchant.to_profile_dict(request)})


class MerchantLogoUploadView(APIView):
    permission_classes = [require_roles(MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER)]

    def post(self, request):
        uploaded = request.FILES.get("logo")
        ok, err = validate_uploaded_image(uploaded)
        if not ok:
            return Response({"error": err}, status=status.HTTP_400_BAD_REQUEST)
        merchant: Merchant = request.user.merchant
        merchant.logo = uploaded
        merchant.save(update_fields=["logo", "updated_at"])
        record_audit_log(
            merchant,
            "merchant.logo_updated",
            actor_email=request.user.email,
            resource_type="merchant",
            resource_id=str(merchant.id),
            request=request,
        )
        return Response({"merchant": merchant.to_profile_dict(request)})


class SampattuPayConfigView(APIView):
    permission_classes = [require_roles(MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER)]

    def get(self, request):
        base = settings.PUBLIC_BASE_URL or request.build_absolute_uri("/").rstrip("/")
        return Response(request.user.merchant.to_sampattupay_config_dict(base))

    def patch(self, request):
        merchant: Merchant = request.user.merchant
        if "sampattupay_base_url" in request.data:
            raw_url = str(request.data.get("sampattupay_base_url") or "").strip().rstrip("/")
            if raw_url and not (raw_url.startswith("https://") or raw_url.startswith("http://")):
                return Response({"error": "sampattupay_base_url must be an http(s) URL."}, status=status.HTTP_400_BAD_REQUEST)
            merchant.sampattupay_base_url = raw_url or settings.SAMPATTUPAY_DEFAULT_BASE_URL
        if "checkout_mode" in request.data:
            mode = str(request.data.get("checkout_mode") or "").strip()
            if mode not in (Merchant.CHECKOUT_MODE_SESSION, Merchant.CHECKOUT_MODE_EMBED):
                return Response({"error": "Invalid checkout_mode."}, status=status.HTTP_400_BAD_REQUEST)
            merchant.sampattupay_checkout_mode = mode
        if "api_key" in request.data and str(request.data.get("api_key") or "").strip():
            merchant.set_sampattupay_api_key(str(request.data["api_key"]).strip())
        if "webhook_secret" in request.data and str(request.data.get("webhook_secret") or "").strip():
            merchant.set_sampattupay_webhook_secret(str(request.data["webhook_secret"]).strip())
        merchant.save()
        record_audit_log(
            merchant,
            "merchant.sampattupay_config_updated",
            actor_email=request.user.email,
            resource_type="merchant",
            resource_id=str(merchant.id),
            request=request,
            metadata={"checkout_mode": merchant.sampattupay_checkout_mode},
        )
        base = settings.PUBLIC_BASE_URL or request.build_absolute_uri("/").rstrip("/")
        return Response(merchant.to_sampattupay_config_dict(base))


class NotificationPrefsView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        return Response({"notification_prefs": request.user.merchant.notification_prefs})

    def patch(self, request):
        if request.user.role not in (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        merchant: Merchant = request.user.merchant
        prefs = dict(merchant.notification_prefs or {})
        bool_fields = (
            "notify_new_order",
            "notify_payment_success",
            "notify_payment_failed",
            "notify_low_stock",
            "notify_order_cancelled",
            "notify_customer_enquiry",
        )
        for bf in bool_fields:
            if bf in request.data:
                prefs[bf] = bool(request.data[bf])
        if "merchant_telegram_chat_id" in request.data:
            prefs["merchant_telegram_chat_id"] = str(request.data.get("merchant_telegram_chat_id") or "").strip()[:64]
        merchant.notification_prefs = prefs
        merchant.save(update_fields=["notification_prefs", "updated_at"])
        record_audit_log(
            merchant,
            "merchant.notifications_updated",
            actor_email=request.user.email,
            resource_type="merchant",
            resource_id=str(merchant.id),
            request=request,
        )
        return Response({"notification_prefs": merchant.notification_prefs})


class BotConfigView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        return Response({"bot_config": request.user.merchant.bot_config})

    def patch(self, request):
        if request.user.role not in (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        merchant: Merchant = request.user.merchant
        cfg = dict(merchant.bot_config or {})
        if "welcome_message" in request.data:
            cfg["welcome_message"] = str(request.data.get("welcome_message") or "").strip()[:1000]
        if "support_message" in request.data:
            cfg["support_message"] = str(request.data.get("support_message") or "").strip()[:1000]
        if "show_out_of_stock" in request.data:
            cfg["show_out_of_stock"] = bool(request.data["show_out_of_stock"])
        if "require_phone_at_checkout" in request.data:
            cfg["require_phone_at_checkout"] = bool(request.data["require_phone_at_checkout"])
        merchant.bot_config = cfg
        merchant.save(update_fields=["bot_config", "updated_at"])
        record_audit_log(
            merchant,
            "merchant.bot_config_updated",
            actor_email=request.user.email,
            resource_type="merchant",
            resource_id=str(merchant.id),
            request=request,
        )
        return Response({"bot_config": merchant.bot_config})


class AuditLogsView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        logs = AuditLog.objects.filter(merchant=request.user.merchant)[:100]
        return Response({"audit_logs": [log.to_dict() for log in logs]})


class TeamMembersView(APIView):
    permission_classes = [require_roles(MerchantUser.ROLE_OWNER)]

    def get(self, request):
        members = MerchantUser.objects.filter(merchant=request.user.merchant).order_by("created_at")
        return Response({"members": [m.to_dict() for m in members]})

    def post(self, request):
        email = str(request.data.get("email") or "").strip().lower()
        password = str(request.data.get("password") or "")
        full_name = str(request.data.get("full_name") or "").strip()[:120]
        role = str(request.data.get("role") or MerchantUser.ROLE_STAFF).strip().lower()
        if role not in (MerchantUser.ROLE_MANAGER, MerchantUser.ROLE_STAFF):
            return Response({"error": "Role must be manager or staff."}, status=status.HTTP_400_BAD_REQUEST)
        ok_pw, err_pw = validate_strong_password(password)
        if not ok_pw:
            return Response({"error": err_pw}, status=status.HTTP_400_BAD_REQUEST)
        if MerchantUser.objects.filter(email__iexact=email).exists():
            return Response({"error": "Email already registered."}, status=status.HTTP_409_CONFLICT)
        member = MerchantUser.objects.create_user(
            email=email,
            password=password,
            merchant=request.user.merchant,
            full_name=full_name,
            role=role,
            email_verified=True,
        )
        record_audit_log(
            request.user.merchant,
            "merchant.team_member_added",
            actor_email=request.user.email,
            resource_type="user",
            resource_id=str(member.id),
            request=request,
            metadata={"role": role},
        )
        return Response({"member": member.to_dict()}, status=status.HTTP_201_CREATED)
