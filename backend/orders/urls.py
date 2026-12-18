from django.urls import path

from orders import views

urlpatterns = [
    path("orders", views.orders_list_view, name="orders-list"),
    path("orders/<uuid:order_id>", views.order_detail_view, name="order-detail"),
    path("orders/<uuid:order_id>/fulfilment", views.order_fulfilment_update_view, name="order-fulfilment"),
    path("orders/<uuid:order_id>/sync-payment", views.order_payment_sync_view, name="order-sync-payment"),
    path("pay/<uuid:order_id>", views.pay_launcher_view, name="order-pay-launcher"),
    path("payments/sampattupay/webhook/<uuid:webhook_uid>", views.sampattupay_webhook_view, name="sampattupay-webhook"),
    path("notifications", views.notifications_log_view, name="notifications-list"),
    path("support/enquiries", views.support_enquiries_view, name="support-enquiries"),
    path("support/enquiries/<uuid:enquiry_id>/reply", views.support_enquiry_reply_view, name="support-enquiry-reply"),
    path("analytics/overview", views.analytics_overview_view, name="analytics-overview"),
]
