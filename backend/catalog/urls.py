"""URL routes for categories, products, images, and variants."""

from django.urls import path

from catalog import views

urlpatterns = [
    path("categories", views.CategoryListCreateView.as_view()),
    path("categories/<uuid:category_id>", views.CategoryDetailView.as_view()),
    path("products", views.ProductListCreateView.as_view()),
    path("products/<uuid:product_id>", views.ProductDetailView.as_view()),
    path("products/<uuid:product_id>/images", views.ProductImageUploadView.as_view()),
    path("products/<uuid:product_id>/images/<uuid:image_id>", views.ProductImageDetailView.as_view()),
    path("products/<uuid:product_id>/variants", views.ProductVariantListCreateView.as_view()),
    path("products/<uuid:product_id>/variants/<uuid:variant_id>", views.ProductVariantDetailView.as_view()),
]
