"""Root URL configuration for PayLoom-Store."""

from __future__ import annotations

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def health_view(request):
    return JsonResponse(
        {
            "service": "PayLoom-Store Multi-Merchant Telegram Commerce",
            "status": "ok",
            "payment_engine": "SampattuPay v6.0 / Engine v5.0 / Universal UPI AutoSync v1.5",
        }
    )


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health", health_view, name="health"),
    path("api/", include("accounts.urls")),
    path("api/", include("telegram_bots.urls")),
    path("api/", include("catalog.urls")),
    path("api/", include("commerce.urls")),
    path("api/", include("orders.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
