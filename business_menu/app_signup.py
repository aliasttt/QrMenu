"""Native QRMenu registration and owner-scoped, deferred email verification."""
import math
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import get_connection
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _, get_supported_language_variant, override
from django.utils.translation.trans_real import parse_accept_lang_header
from rest_framework import permissions, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.email_safety import fingerprint, get_client_ip, safe_send_mail
from .identity import normalize_business_email, normalize_business_phone
from .models import AppSignupRateLimit, BusinessAdmin


MESSAGES = {
    "email_taken": "An account with this email already exists. Please sign in.",
    "email_invalid": "Enter a valid email address.",
    "phone_taken": "An account with this phone number already exists.",
    "phone_invalid": "Enter a valid international phone number with its country code.",
    "password_weak": "Use a password with at least 8 characters.",
    "terms_required": "You must accept the terms and conditions.",
    "b2b_required": "You must confirm that you are acting as a business customer (B2B).",
    "request_invalid": "Check the platform and language and try again.",
    "rate_limited": "Too many requests. Please try again later.",
    "already_verified": "Your email address is already verified.",
    "resend_cooldown": "Please wait before requesting another code.",
    "code_invalid": "The verification code is invalid.",
    "code_expired": "The verification code has expired. Request a new code.",
    "code_too_many_attempts": "Too many incorrect attempts. Request a new code.",
    "email_unavailable": "Email delivery is temporarily unavailable. Please try again later.",
    "account_not_found": "Business admin account not found.",
    "signup_unavailable": "Sign-up is temporarily unavailable. Please try signing in before retrying registration.",
}


def request_language(request):
    # API language comes from the app header, independently of website cookies.
    for language, _quality in parse_accept_lang_header(request.META.get("HTTP_ACCEPT_LANGUAGE", "")):
        try:
            return get_supported_language_variant(language)
        except LookupError:
            continue
    return "en"


def failure(code, field=None, status=400, retry_after=None):
    message = _(MESSAGES[code])
    data = {"success": False, "code": code, "message": message}
    if field:
        data["errors"] = {field: [message]}
    if retry_after is not None:
        data["retry_after"] = retry_after
    response = Response(data, status=status)
    if retry_after is not None:
        response["Retry-After"] = str(retry_after)
    return response


class AppSignupSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    phone = serializers.CharField(max_length=64)
    password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False, write_only=True)
    accept_terms = serializers.BooleanField()
    b2b_confirmation = serializers.BooleanField()
    platform = serializers.ChoiceField(choices=("ios", "android"))
    language = serializers.ChoiceField(choices=("en", "de", "ar", "tr"))


@transaction.atomic
def signup_retry_after(request):
    now = timezone.now()
    email = str(request.data.get("email") or "").strip().lower()
    # Local-part limit also bounds repeated attempts across disposable domains.
    rules = (("ip-hour", get_client_ip(request), 3600, 5),
             ("ip-day", get_client_ip(request), 86400, 20),
             ("email-day", email.split("@")[0], 86400, 3))
    for scope, identity, seconds, limit in rules:
        key = scope + ":" + fingerprint(identity, "native-signup")
        row, _created = AppSignupRateLimit.objects.get_or_create(key=key, defaults={"started_at": now})
        row = AppSignupRateLimit.objects.select_for_update().get(pk=row.pk)
        if (now - row.started_at).total_seconds() >= seconds:
            row.started_at, row.count = now, 0
        if row.count >= limit:
            return math.ceil(seconds - (now - row.started_at).total_seconds())
        row.count += 1
        row.save(update_fields=["count", "started_at"])
    return 0


def signup(request):
    with override(request_language(request)):
        retry = signup_retry_after(request)
        if retry:
            return failure("rate_limited", status=429, retry_after=retry)
        serializer = AppSignupSerializer(data=request.data)
        if not serializer.is_valid():
            field = next(iter(serializer.errors))
            code = {"email": "email_invalid", "phone": "phone_invalid", "password": "password_weak",
                    "accept_terms": "terms_required", "b2b_confirmation": "b2b_required"}.get(field, "request_invalid")
            response = failure(code, field)
            if field == "password":
                response.data["errors"][field] = serializer.errors[field]
                response.data["message"] = " ".join(str(error) for error in serializer.errors[field])
            return response
        data = serializer.validated_data
        for field, normalizer in (("email", normalize_business_email), ("phone", normalize_business_phone)):
            try:
                data[field] = normalizer(data[field])
            except ValidationError:
                return failure(field + "_invalid", field)
        for field, code in (("accept_terms", "terms_required"), ("b2b_confirmation", "b2b_required")):
            if data[field] is not True:
                return failure(code, field)
        for field in ("email", "phone"):
            if BusinessAdmin.objects.filter(**{field: data[field]}).exists():
                return failure(field + "_taken", field)
        try:
            validate_password(data["password"], User(email=data["email"], username=data["email"].split("@")[0]))
        except ValidationError as exc:
            response = failure("password_weak", "password")
            response.data["message"] = " ".join(exc.messages)
            response.data["errors"]["password"] = exc.messages
            return response
        from .views import LoginView, _create_account_from_signup_data
        data["source"] = "app"
        try:
            with transaction.atomic():
                user, admin = _create_account_from_signup_data(data, get_client_ip(request))
                return LoginView()._login_response(request, admin, user)
        except IntegrityError:
            for field in ("email", "phone"):
                if BusinessAdmin.objects.filter(**{field: data[field]}).exists():
                    return failure(field + "_taken", field)
            raise


def send_verification_code(admin_id):
    with transaction.atomic():
        admin = BusinessAdmin.objects.select_for_update().get(pk=admin_id)
        if admin.email_verified:
            return failure("already_verified")
        now = timezone.now()
        if admin.email_code_sent_at and (now - admin.email_code_sent_at).total_seconds() < 60:
            return failure("resend_cooldown", status=429,
                           retry_after=math.ceil(60 - (now - admin.email_code_sent_at).total_seconds()))
        if not admin.email_send_window or (now - admin.email_send_window).total_seconds() >= 600:
            admin.email_send_window, admin.email_send_count = now, 0
        if admin.email_send_count >= 3:
            return failure("rate_limited", status=429,
                           retry_after=math.ceil(600 - (now - admin.email_send_window).total_seconds()))
        code = f"{secrets.randbelow(1000000):06d}"
        # Reserve the send under the owner lock; delivery failures must not allow mail flooding.
        admin.email_code_hash = make_password(code)
        admin.email_code_expires_at = now + timedelta(minutes=10)
        admin.email_code_sent_at = now
        admin.email_code_attempts = 0
        admin.email_send_count += 1
        admin.save(update_fields=["email_code_hash", "email_code_expires_at", "email_code_sent_at",
                                  "email_code_attempts", "email_send_count", "email_send_window"])
        email = admin.email
    try:
        # Console/file backends would disclose verification codes in production logs.
        if settings.EMAIL_BACKEND in {"django.core.mail.backends.console.EmailBackend", "django.core.mail.backends.filebased.EmailBackend"}:
            return failure("email_unavailable", status=503)
        sent = safe_send_mail(
            action="business_email_verification", subject=_("Verify your QRMenu Pro email"),
            message=_("Your QRMenu Pro verification code is %(code)s. It expires in 10 minutes.") % {"code": code},
            from_email=settings.DEFAULT_FROM_EMAIL, recipient_list=[email], fail_silently=False,
            connection=get_connection(timeout=30),
        )
    except Exception:
        sent = 0
    if not sent:
        return failure("email_unavailable", status=503)
    return Response({"success": True, "retry_after": 60})


class AdminEmailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def dispatch(self, request, *args, **kwargs):
        with override(request_language(request)):
            return super().dispatch(request, *args, **kwargs)


class AdminEmailSendCodeView(AdminEmailView):
    def post(self, request):
        from .views import _get_business_admin_for_user
        admin = _get_business_admin_for_user(request.user)
        if not admin:
            return failure("account_not_found", status=404)
        return send_verification_code(admin.pk)


class AdminEmailVerifyView(AdminEmailView):
    def post(self, request):
        from .views import _get_business_admin_for_user
        owner = _get_business_admin_for_user(request.user)
        if not owner:
            return failure("account_not_found", status=404)
        with transaction.atomic():
            admin = BusinessAdmin.objects.select_for_update().get(pk=owner.pk)
            if admin.email_verified:
                return failure("already_verified")
            if admin.email_code_attempts >= 5:
                return failure("code_too_many_attempts")
            if not admin.email_code_expires_at or admin.email_code_expires_at <= timezone.now():
                return failure("code_expired")
            code = request.data.get("code")
            valid = (isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()
                     and check_password(code, admin.email_code_hash))
            if not valid:
                admin.email_code_attempts += 1
                admin.save(update_fields=["email_code_attempts"])
                return failure("code_too_many_attempts" if admin.email_code_attempts >= 5 else "code_invalid")
            admin.email_verified = True
            admin.email_code_hash = ""
            admin.email_code_expires_at = None
            admin.save(update_fields=["email_verified", "email_code_hash", "email_code_expires_at"])
        return Response({"success": True, "email_verified": True})
