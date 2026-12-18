from django.urls import path

from commerce import views

urlpatterns = [
    path("coupons", views.coupons_view, name="coupons-list-create"),
    path("coupons/<uuid:coupon_id>", views.coupon_detail_view, name="coupon-detail"),
    path("shipping-rules", views.shipping_rules_view, name="shipping-rules-list-create"),
    path("shipping-rules/<uuid:rule_id>", views.shipping_rule_detail_view, name="shipping-rule-detail"),
    path("customers", views.customers_view, name="customers-list"),
]
