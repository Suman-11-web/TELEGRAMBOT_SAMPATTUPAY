"""Merchant-scoped CRUD APIs for Categories, Products, Multi-Image Galleries, and Variants."""

from __future__ import annotations

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.auth import IsMerchantMember
from accounts.models import MerchantUser, record_audit_log
from catalog.models import Category, Product, ProductImage, ProductVariant
from core.validators import validate_uploaded_image


def _parse_paise(data: dict, key_paise: str = "price_paise", key_inr: str = "price_inr") -> int | None:
    if key_paise in data and data[key_paise] not in (None, ""):
        return int(data[key_paise])
    if key_inr in data and data[key_inr] not in (None, ""):
        return int(round(float(data[key_inr]) * 100))
    return None


def _can_edit_catalog(user: MerchantUser) -> bool:
    return user.role in (MerchantUser.ROLE_OWNER, MerchantUser.ROLE_MANAGER)


class CategoryListCreateView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        qs = Category.objects.filter(merchant=request.user.merchant)
        return Response({"categories": [c.to_dict(request) for c in qs]})

    def post(self, request):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        name = str(request.data.get("name") or "").strip()[:120]
        if not name:
            return Response({"error": "Category name is required."}, status=status.HTTP_400_BAD_REQUEST)
        image = request.FILES.get("image")
        if image:
            ok, err = validate_uploaded_image(image)
            if not ok:
                return Response({"error": err}, status=status.HTTP_400_BAD_REQUEST)
        cat = Category.objects.create(
            merchant=request.user.merchant,
            name=name,
            description=str(request.data.get("description") or "").strip()[:1000],
            sort_order=int(request.data.get("sort_order") or 0),
            is_active=str(request.data.get("is_active", "true")).lower() not in ("false", "0", "no"),
            image=image,
        )
        record_audit_log(
            request.user.merchant,
            "catalog.category_created",
            actor_email=request.user.email,
            resource_type="category",
            resource_id=str(cat.id),
            request=request,
        )
        return Response({"category": cat.to_dict(request)}, status=status.HTTP_201_CREATED)


class CategoryDetailView(APIView):
    permission_classes = [IsMerchantMember]

    def _get(self, request, category_id):
        return Category.objects.filter(id=category_id, merchant=request.user.merchant).first()

    def get(self, request, category_id):
        cat = self._get(request, category_id)
        if not cat:
            return Response({"error": "Category not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"category": cat.to_dict(request)})

    def patch(self, request, category_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        cat = self._get(request, category_id)
        if not cat:
            return Response({"error": "Category not found."}, status=status.HTTP_404_NOT_FOUND)
        if "name" in request.data:
            cat.name = str(request.data.get("name") or "").strip()[:120] or cat.name
        if "description" in request.data:
            cat.description = str(request.data.get("description") or "").strip()[:1000]
        if "sort_order" in request.data:
            cat.sort_order = int(request.data.get("sort_order") or 0)
        if "is_active" in request.data:
            cat.is_active = str(request.data.get("is_active")).lower() not in ("false", "0", "no")
        if "image" in request.FILES:
            ok, err = validate_uploaded_image(request.FILES["image"])
            if not ok:
                return Response({"error": err}, status=status.HTTP_400_BAD_REQUEST)
            cat.image = request.FILES["image"]
        cat.save()
        return Response({"category": cat.to_dict(request)})

    def delete(self, request, category_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        cat = self._get(request, category_id)
        if not cat:
            return Response({"error": "Category not found."}, status=status.HTTP_404_NOT_FOUND)
        cat.delete()
        return Response({"ok": True})


class ProductListCreateView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request):
        qs = (
            Product.objects.filter(merchant=request.user.merchant)
            .select_related("category")
            .prefetch_related("images", "variants")
        )
        cat_id = request.query_params.get("category_id")
        if cat_id:
            qs = qs.filter(category_id=cat_id)
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        return Response({"products": [p.to_dict(request) for p in qs]})

    def post(self, request):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        name = str(request.data.get("name") or "").strip()[:200]
        if not name:
            return Response({"error": "Product name is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            price_paise = _parse_paise(request.data)
        except (TypeError, ValueError):
            return Response({"error": "Invalid price."}, status=status.HTTP_400_BAD_REQUEST)
        if price_paise is None or price_paise <= 0:
            return Response({"error": "Price must be greater than 0."}, status=status.HTTP_400_BAD_REQUEST)

        category = None
        cat_id = request.data.get("category_id")
        if cat_id:
            category = Category.objects.filter(id=cat_id, merchant=request.user.merchant).first()
            if not category:
                return Response({"error": "Category not found for your store."}, status=status.HTTP_404_NOT_FOUND)

        prod_status = str(request.data.get("status") or Product.STATUS_ACTIVE).strip().lower()
        if prod_status not in (Product.STATUS_ACTIVE, Product.STATUS_DRAFT, Product.STATUS_ARCHIVED):
            prod_status = Product.STATUS_ACTIVE

        cust_opts = request.data.get("customization_options")
        if not isinstance(cust_opts, list):
            cust_opts = []

        product = Product.objects.create(
            merchant=request.user.merchant,
            category=category,
            name=name,
            description=str(request.data.get("description") or "").strip()[:4000],
            sku=str(request.data.get("sku") or "").strip()[:80],
            price_paise=price_paise,
            stock_quantity=max(0, int(request.data.get("stock_quantity") or 0)),
            low_stock_threshold=max(0, int(request.data.get("low_stock_threshold") or 5)),
            is_available=bool(request.data.get("is_available", True)),
            status=prod_status,
            customization_options=cust_opts,
        )
        record_audit_log(
            request.user.merchant,
            "catalog.product_created",
            actor_email=request.user.email,
            resource_type="product",
            resource_id=str(product.id),
            request=request,
        )
        return Response({"product": product.to_dict(request)}, status=status.HTTP_201_CREATED)


class ProductDetailView(APIView):
    permission_classes = [IsMerchantMember]

    def _get(self, request, product_id):
        return (
            Product.objects.filter(id=product_id, merchant=request.user.merchant)
            .select_related("category")
            .prefetch_related("images", "variants")
            .first()
        )

    def get(self, request, product_id):
        product = self._get(request, product_id)
        if not product:
            return Response({"error": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"product": product.to_dict(request)})

    def patch(self, request, product_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        product = self._get(request, product_id)
        if not product:
            return Response({"error": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        if "name" in request.data:
            product.name = str(request.data.get("name") or "").strip()[:200] or product.name
        if "description" in request.data:
            product.description = str(request.data.get("description") or "").strip()[:4000]
        if "sku" in request.data:
            product.sku = str(request.data.get("sku") or "").strip()[:80]
        if "price_paise" in request.data or "price_inr" in request.data:
            p = _parse_paise(request.data)
            if p is None or p <= 0:
                return Response({"error": "Price must be greater than 0."}, status=status.HTTP_400_BAD_REQUEST)
            product.price_paise = p
        if "stock_quantity" in request.data:
            product.stock_quantity = max(0, int(request.data.get("stock_quantity") or 0))
        if "low_stock_threshold" in request.data:
            product.low_stock_threshold = max(0, int(request.data.get("low_stock_threshold") or 5))
        if "is_available" in request.data:
            product.is_available = bool(request.data.get("is_available"))
        if "status" in request.data:
            st = str(request.data.get("status") or "").strip().lower()
            if st in (Product.STATUS_ACTIVE, Product.STATUS_DRAFT, Product.STATUS_ARCHIVED):
                product.status = st
        if "category_id" in request.data:
            cid = request.data.get("category_id")
            if cid:
                cat = Category.objects.filter(id=cid, merchant=request.user.merchant).first()
                if not cat:
                    return Response({"error": "Category not found."}, status=status.HTTP_404_NOT_FOUND)
                product.category = cat
            else:
                product.category = None
        if "customization_options" in request.data and isinstance(request.data["customization_options"], list):
            product.customization_options = request.data["customization_options"]
        product.save()
        record_audit_log(
            request.user.merchant,
            "catalog.product_updated",
            actor_email=request.user.email,
            resource_type="product",
            resource_id=str(product.id),
            request=request,
        )
        return Response({"product": product.to_dict(request)})

    def delete(self, request, product_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        product = self._get(request, product_id)
        if not product:
            return Response({"error": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        # Safe delete: archive instead of breaking historical orders
        product.status = Product.STATUS_ARCHIVED
        product.is_available = False
        product.save(update_fields=["status", "is_available", "updated_at"])
        record_audit_log(
            request.user.merchant,
            "catalog.product_archived",
            actor_email=request.user.email,
            resource_type="product",
            resource_id=str(product.id),
            request=request,
        )
        return Response({"ok": True, "archived": True})


class ProductImageUploadView(APIView):
    permission_classes = [IsMerchantMember]

    def post(self, request, product_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        product = Product.objects.filter(id=product_id, merchant=request.user.merchant).first()
        if not product:
            return Response({"error": "Product not found."}, status=status.HTTP_404_NOT_FOUND)

        files = request.FILES.getlist("images") or (
            [request.FILES["image"]] if "image" in request.FILES else []
        )
        if not files:
            return Response({"error": "Provide at least one image file."}, status=status.HTTP_400_BAD_REQUEST)

        existing_count = product.images.count()
        if existing_count + len(files) > ProductImage.MAX_IMAGES_PER_PRODUCT:
            return Response(
                {"error": f"A product can have at most {ProductImage.MAX_IMAGES_PER_PRODUCT} images."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        for f in files:
            ok, err = validate_uploaded_image(f)
            if not ok:
                return Response({"error": err}, status=status.HTTP_400_BAD_REQUEST)

        created = []
        for idx, f in enumerate(files):
            img = ProductImage.objects.create(
                product=product,
                image=f,
                alt_text=str(request.data.get("alt_text") or product.name)[:160],
                sort_order=existing_count + idx,
                is_primary=(existing_count == 0 and idx == 0),
            )
            created.append(img.to_dict(request))
        return Response({"images": created, "total_images": product.images.count()}, status=status.HTTP_201_CREATED)


class ProductImageDetailView(APIView):
    permission_classes = [IsMerchantMember]

    def patch(self, request, product_id, image_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        img = ProductImage.objects.filter(
            id=image_id, product_id=product_id, product__merchant=request.user.merchant
        ).first()
        if not img:
            return Response({"error": "Image not found."}, status=status.HTTP_404_NOT_FOUND)
        if "image" in request.FILES:
            ok, err = validate_uploaded_image(request.FILES["image"])
            if not ok:
                return Response({"error": err}, status=status.HTTP_400_BAD_REQUEST)
            img.image = request.FILES["image"]
        if "alt_text" in request.data:
            img.alt_text = str(request.data.get("alt_text") or "")[:160]
        if "sort_order" in request.data:
            img.sort_order = int(request.data.get("sort_order") or 0)
        if "is_primary" in request.data and bool(request.data.get("is_primary")):
            ProductImage.objects.filter(product_id=product_id).update(is_primary=False)
            img.is_primary = True
        img.save()
        return Response({"image": img.to_dict(request)})

    def delete(self, request, product_id, image_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        img = ProductImage.objects.filter(
            id=image_id, product_id=product_id, product__merchant=request.user.merchant
        ).first()
        if not img:
            return Response({"error": "Image not found."}, status=status.HTTP_404_NOT_FOUND)
        img.delete()
        return Response({"ok": True})


class ProductVariantListCreateView(APIView):
    permission_classes = [IsMerchantMember]

    def get(self, request, product_id):
        product = Product.objects.filter(id=product_id, merchant=request.user.merchant).first()
        if not product:
            return Response({"error": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"variants": [v.to_dict() for v in product.variants.all()]})

    def post(self, request, product_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        product = Product.objects.filter(id=product_id, merchant=request.user.merchant).first()
        if not product:
            return Response({"error": "Product not found."}, status=status.HTTP_404_NOT_FOUND)
        name = str(request.data.get("name") or "").strip()[:160]
        if not name:
            return Response({"error": "Variant name is required."}, status=status.HTTP_400_BAD_REQUEST)
        price_paise = _parse_paise(request.data)
        custom_opts = request.data.get("custom_options")
        if not isinstance(custom_opts, dict):
            custom_opts = {}
        variant = ProductVariant.objects.create(
            product=product,
            name=name,
            size=str(request.data.get("size") or "").strip()[:64],
            color=str(request.data.get("color") or "").strip()[:64],
            quantity_label=str(request.data.get("quantity_label") or "").strip()[:64],
            custom_options=custom_opts,
            sku=str(request.data.get("sku") or "").strip()[:80],
            price_paise=price_paise,
            stock_quantity=max(0, int(request.data.get("stock_quantity") or 0)),
            is_active=bool(request.data.get("is_active", True)),
        )
        return Response({"variant": variant.to_dict()}, status=status.HTTP_201_CREATED)


class ProductVariantDetailView(APIView):
    permission_classes = [IsMerchantMember]

    def patch(self, request, product_id, variant_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        variant = ProductVariant.objects.filter(
            id=variant_id, product_id=product_id, product__merchant=request.user.merchant
        ).first()
        if not variant:
            return Response({"error": "Variant not found."}, status=status.HTTP_404_NOT_FOUND)
        for field, max_len in [("name", 160), ("size", 64), ("color", 64), ("quantity_label", 64), ("sku", 80)]:
            if field in request.data:
                setattr(variant, field, str(request.data.get(field) or "").strip()[:max_len])
        if "price_paise" in request.data or "price_inr" in request.data:
            variant.price_paise = _parse_paise(request.data)
        if "stock_quantity" in request.data:
            variant.stock_quantity = max(0, int(request.data.get("stock_quantity") or 0))
        if "is_active" in request.data:
            variant.is_active = bool(request.data.get("is_active"))
        if "custom_options" in request.data and isinstance(request.data["custom_options"], dict):
            variant.custom_options = request.data["custom_options"]
        variant.save()
        return Response({"variant": variant.to_dict()})

    def delete(self, request, product_id, variant_id):
        if not _can_edit_catalog(request.user):
            return Response({"error": "Owner or Manager role required."}, status=status.HTTP_403_FORBIDDEN)
        variant = ProductVariant.objects.filter(
            id=variant_id, product_id=product_id, product__merchant=request.user.merchant
        ).first()
        if not variant:
            return Response({"error": "Variant not found."}, status=status.HTTP_404_NOT_FOUND)
        variant.delete()
        return Response({"ok": True})
