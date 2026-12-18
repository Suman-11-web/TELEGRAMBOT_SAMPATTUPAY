"""URL routes for accounts & merchant profile management."""

from django.urls import path

from accounts import views

urlpatterns = [
    path("auth/register", views.RegisterView.as_view()),
    path("auth/login", views.LoginView.as_view()),
    path("auth/logout", views.LogoutView.as_view()),
    path("auth/verify-email", views.VerifyEmailView.as_view()),
    path("merchant/profile", views.MerchantProfileView.as_view()),
    path("merchant/logo", views.MerchantLogoUploadView.as_view()),
    path("merchant/sampattupay-config", views.SampattuPayConfigView.as_view()),
    path("merchant/notifications", views.NotificationPrefsView.as_view()),
    path("merchant/bot-config", views.BotConfigView.as_view()),
    path("merchant/audit-logs", views.AuditLogsView.as_view()),
    path("merchant/team", views.TeamMembersView.as_view()),
]
