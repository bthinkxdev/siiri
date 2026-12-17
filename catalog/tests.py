"""Tests for the catalog app."""

from __future__ import annotations

import json
from decimal import Decimal

from django.db.models import ProtectedError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.services import register_customer_email
from catalog.models import Product, ProductImage, ProductVariant
from core.models import Currency
from orders.models import Order, OrderItem, OrderStatus


class ProductDiscountPercentTests(SimpleTestCase):
    def percent(self, price, mrp, variants=()):
        product = Product(base_price=price, mrp=mrp)
        product.variant_list = list(variants)
        return product.effective_discount_percent

    def test_rounds_down_like_the_pdp(self):
        self.assertEqual(self.percent(Decimal("3740"), Decimal("4240")), 11)

    def test_zero_without_a_higher_mrp(self):
        self.assertEqual(self.percent(Decimal("500"), None), 0)
        self.assertEqual(self.percent(Decimal("500"), Decimal("500")), 0)
        self.assertEqual(self.percent(Decimal("500"), Decimal("400")), 0)

    def test_uses_the_display_variant_prices(self):
        variant = ProductVariant(base_price=Decimal("750"), mrp=Decimal("1000"), stock_quantity=1)
        self.assertEqual(self.percent(Decimal("500"), Decimal("500"), [variant]), 25)


class ProductDisplayVariantTests(TestCase):
    """Product.display_variant drives storefront price/stock display and (via
    dashboard.views.catalog._render_product_form) the admin's product-level
    price/stock sync — both must agree on which variant is authoritative."""

    def setUp(self) -> None:
        self.product = Product.objects.create(
            name="Variant Yarn",
            slug="variant-yarn",
            sku="SKU-VARIANT-1",
            base_price="100.00",
            mrp="100.00",
            purchase_price="60.00",
        )

    def test_display_variant_prefers_is_default_over_first_in_stock(self) -> None:
        default_but_out_of_stock = ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="90.00", mrp="90.00", purchase_price="50.00",
            stock_quantity=0, is_default=True,
        )
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="M",
            base_price="110.00", mrp="110.00", purchase_price="70.00",
            stock_quantity=5, is_default=False,
        )
        self.assertEqual(self.product.display_variant.pk, default_but_out_of_stock.pk)

    def test_display_variant_falls_back_to_first_in_stock_when_no_default(self) -> None:
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="90.00", mrp="90.00", purchase_price="50.00",
            stock_quantity=0,
        )
        in_stock = ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="M",
            base_price="110.00", mrp="110.00", purchase_price="70.00",
            stock_quantity=5,
        )
        self.assertEqual(self.product.display_variant.pk, in_stock.pk)


class ProductVariantDeleteProtectionTests(TestCase):
    """A variant referenced by an existing OrderItem must not be deletable —
    OrderItem.variant is PROTECT (not SET_NULL) precisely so historical order
    data can't silently go missing."""

    def setUp(self) -> None:
        self.product = Product.objects.create(
            name="Protect Yarn",
            slug="protect-yarn",
            sku="SKU-PROTECT-1",
            base_price="100.00",
            mrp="100.00",
            purchase_price="60.00",
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="90.00", mrp="90.00", purchase_price="50.00",
            stock_quantity=5,
        )
        self.currency, _ = Currency.objects.get_or_create(
            code="INR",
            defaults={"symbol": "₹", "exchange_rate_to_base": "1.00000000", "is_default": True},
        )
        self.profile = register_customer_email(
            email="protect-test@example.com", password="testpass12345", name="Protect Test"
        )
        order = Order.objects.create(
            customer_profile=self.profile,
            order_number="#PROTECT-1",
            idempotency_key="protect-1",
            order_status=OrderStatus.PLACED_COD,
            subtotal="90.00",
            total_amount="90.00",
            currency=self.currency,
        )
        OrderItem.objects.create(
            order=order, product=self.product, variant=self.variant,
            variant_name=self.variant.name, variant_sku="SKU-PROTECT-1",
            quantity=1, unit_price="90.00",
        )

    def test_deleting_variant_referenced_by_order_raises_protected_error(self) -> None:
        with self.assertRaises(ProtectedError):
            self.variant.delete()

    def test_force_delete_variant_also_deletes_the_referencing_order(self) -> None:
        from catalog.services import delete_variant_with_orders

        order_id = OrderItem.objects.get(variant=self.variant).order_id
        deleted_count = delete_variant_with_orders(variant=self.variant)
        self.assertEqual(deleted_count, 1)
        self.assertFalse(ProductVariant.objects.filter(pk=self.variant.pk).exists())
        self.assertFalse(Order.objects.filter(pk=order_id).exists())

    def test_force_delete_product_also_deletes_orders_through_its_variant(self) -> None:
        from catalog.services import delete_product_with_orders

        order_id = OrderItem.objects.get(variant=self.variant).order_id
        deleted_count = delete_product_with_orders(product=self.product)
        self.assertEqual(deleted_count, 1)
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())
        self.assertFalse(Order.objects.filter(pk=order_id).exists())

    def test_force_delete_product_with_no_orders_is_a_plain_delete(self) -> None:
        from catalog.services import delete_product_with_orders

        unrelated_product = Product.objects.create(
            name="No Orders Yarn", slug="no-orders-yarn", sku="SKU-NOORDERS-1",
            base_price="50.00", mrp="50.00", purchase_price="30.00",
        )
        deleted_count = delete_product_with_orders(product=unrelated_product)
        self.assertEqual(deleted_count, 0)
        self.assertFalse(Product.objects.filter(pk=unrelated_product.pk).exists())


class MultiVariantTypeGroupingTests(TestCase):
    """SIRI-HOM-005: a product with more than one variant_type (e.g. Size AND Qty)
    must show every group, not just the first one — both the PDP page and the
    homepage Spotlight section regroup variant_list by variant_type."""

    def setUp(self) -> None:
        self.product = Product.objects.create(
            name="Multi Variant Saree",
            slug="multi-variant-saree",
            sku="SKU-MULTI-1",
            base_price="1000.00",
            mrp="1200.00",
            purchase_price="600.00",
            is_active=True,
        )
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="1000.00", mrp="1200.00", purchase_price="600.00",
            stock_quantity=5, is_default=True,
        )
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="M",
            base_price="1000.00", mrp="1200.00", purchase_price="600.00",
            stock_quantity=5,
        )
        ProductVariant.objects.create(
            product=self.product, variant_type="Qty", name="1 Pc",
            base_price="1000.00", mrp="1200.00", purchase_price="600.00",
            stock_quantity=5,
        )
        ProductVariant.objects.create(
            product=self.product, variant_type="Qty", name="2 Pc",
            base_price="1900.00", mrp="2200.00", purchase_price="1100.00",
            stock_quantity=5,
        )

    def test_quick_view_variants_json_includes_type_per_variant(self) -> None:
        data = json.loads(self.product.quick_view_variants_json)
        by_name = {item["name"]: item["type"] for item in data}
        self.assertEqual(by_name["S"], "Size")
        self.assertEqual(by_name["M"], "Size")
        self.assertEqual(by_name["1 Pc"], "Qty")
        self.assertEqual(by_name["2 Pc"], "Qty")

    def test_pdp_renders_both_variant_type_groups(self) -> None:
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": self.product.slug}))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Size", content)
        self.assertIn("Qty", content)
        for variant_name in ("S", "M", "1 Pc", "2 Pc"):
            self.assertIn(variant_name, content)


class PdpVariantSkuTests(TestCase):
    """The PDP SKU must be the selected variant's own SKU (not the parent's, not parent + variant)."""

    def setUp(self) -> None:
        from catalog.models import Product, ProductImage, ProductVariant

        self.product = Product.objects.create(
            name="Sku Kurta", slug="sku-kurta", sku="KRT", base_price="349.00",
            mrp="349.00", purchase_price="100.00", stock_quantity=10,
        )
        mk = lambda name, suffix, default=False: ProductVariant.objects.create(
            product=self.product, variant_type="Size", name=name, base_price="349.00", mrp="349.00",
            purchase_price="100.00", stock_quantity=5, sku_suffix=suffix, is_default=default,
        )
        self.s = mk("S", "S", default=True)
        self.m = mk("M", "M")
        self.plain = mk("L", "")

    def test_variant_price_endpoint_returns_variant_sku(self):
        from django.urls import reverse
        url = reverse("catalog:variant-price", kwargs={"product_id": self.product.pk})
        self.assertEqual(self.client.get(url, {"variant_id": self.m.pk}).json()["sku"], "M")
        self.assertEqual(self.client.get(url, {"variant_id": self.plain.pk}).json()["sku"], "KRT")  #no suffix

    def test_pdp_renders_selected_variant_sku(self):
        from django.urls import reverse
        html = self.client.get(reverse("catalog:pdp", kwargs={"slug": self.product.slug}), {"variant_id": self.m.pk}).content.decode()
        self.assertIn('<span id="pdp-sku-value">M</span>', html)


class PdpCareInfoTests(TestCase):
    def pdp(self, care_instructions):
        Product.objects.create(
            name="Care Saree", slug="care-saree", sku="CARE", base_price="349.00",
            mrp="349.00", purchase_price="100.00", stock_quantity=10, care_instructions=care_instructions,
        )
        return self.client.get(reverse("catalog:pdp", kwargs={"slug": "care-saree"}))

    def test_standard_care_note_and_shipping_without_product_text(self):
        response = self.pdp("")
        self.assertContains(response, "Store folded in a cotton or muslin cloth")
        self.assertContains(response, "Slight variations may exist in the color")
        self.assertContains(response, "We ship across India and worldwide")

    def test_product_text_replaces_only_the_care_text(self):
        response = self.pdp("<p>Hand wash separately.</p>")
        self.assertContains(response, "Hand wash separately.")
        self.assertNotContains(response, "Store folded in a cotton or muslin cloth")
        self.assertContains(response, "Slight variations may exist in the color")


class OutOfStockSortsLastTests(TestCase):
    """An out-of-stock product must sink to the end of every listing
    (PLP, homepage rails, collection pages, related products) rather than
    sitting among in-stock products in its normal sort position."""

    def setUp(self) -> None:
        #created first (oldest) but IN stock — would normally sort last by
        #"-created_at", proving out-of-stock placement isn't just date luck.
        self.in_stock_old = Product.objects.create(
            name="In Stock Old", slug="in-stock-old", sku="SKU-OOS-1",
            base_price="100.00", mrp="100.00", purchase_price="60.00", stock_quantity=10,
        )
        self.out_of_stock_new = Product.objects.create(
            name="Out Of Stock New", slug="out-of-stock-new", sku="SKU-OOS-2",
            base_price="100.00", mrp="100.00", purchase_price="60.00", stock_quantity=0,
        )
        self.in_stock_new = Product.objects.create(
            name="In Stock New", slug="in-stock-new", sku="SKU-OOS-3",
            base_price="100.00", mrp="100.00", purchase_price="60.00", stock_quantity=5,
        )

    def test_plp_default_order_pushes_out_of_stock_last(self) -> None:
        from catalog.selectors import get_plp_products
        results = get_plp_products(filters={})["results"]
        slugs = [p.slug for p in results]
        self.assertLess(slugs.index("in-stock-new"), slugs.index("out-of-stock-new"))
        self.assertLess(slugs.index("in-stock-old"), slugs.index("out-of-stock-new"))

    def test_plp_explicit_sort_still_pushes_out_of_stock_last(self) -> None:
        from catalog.selectors import get_plp_products
        results = get_plp_products(filters={}, sort="price_asc")["results"]
        slugs = [p.slug for p in results]
        self.assertEqual(slugs[-1], "out-of-stock-new")

    def test_homepage_rail_pushes_out_of_stock_last(self) -> None:
        from catalog.selectors import get_homepage_product_rails
        for p in (self.in_stock_old, self.out_of_stock_new, self.in_stock_new):
            p.is_new_arrival = True
            p.save(update_fields=["is_new_arrival"])
        rails = get_homepage_product_rails()
        slugs = [p.slug for p in rails["new_arrivals"]]
        self.assertLess(slugs.index("in-stock-new"), slugs.index("out-of-stock-new"))


class ImportProductsFromSheetTests(TestCase):
    """import_products_from_sheet: SKU-based image mapping with parent fallback."""

    HEADERS = ["SKU *", "Product Name *", "Description", "Care Instructions", "Brand", "Collections",
               "Fabrics", "Color", "MRP *", "Selling Price *", "Purchase Price *", "Stock Quantity *",
               "Occasions", "Styles"]

    def _run(self, rows, image_names, **options):
        import tempfile
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command
        from django.test import override_settings
        from openpyxl import Workbook
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            folder = Path(tmp)
            wb = Workbook()
            ws = wb.active
            ws.title = "Products"
            ws.append(self.HEADERS)
            for row in rows:
                ws.append(row)
            wb.save(folder / "sheet.xlsx")
            for name in image_names:
                Image.new("RGB", (40, 50), "red").save(folder / name)
            out = StringIO()
            call_command("import_products_from_sheet", sheet=str(folder / "sheet.xlsx"),
                         images_dir=str(folder), stdout=out, **options)
            # Read while MEDIA_ROOT still exists: every stored image must be real JPEG data.
            self.image_headers = []
            for img in ProductImage.objects.all():
                with img.image.open("rb") as fh:
                    self.image_headers.append(fh.read(3))
            return out.getvalue()

    def test_creates_products_with_own_parent_and_no_image(self) -> None:
        rows = [
            [70773451.0, "kota doria- wine", "d", "Dry clean", "Siiri", "Breezy cotton", "Cotton ", "Purple", 3150, 2650, None, 1],
            [None] * 12,
            ["70773451-2", "Kota Doria - Olive", "d", "", "Siiri", "breezy cotton", "cotton", "", 3150, 2650, None, 1],
            ["11111111", "Bandhani Saree", "d", "", "Siiri", "", "", "", 100, 200, 50, 1],
            ["22222222", "Bandhani Saree", "d", "", "Siiri", "", "", "", 100, 90, 50, 1],
        ]
        # Own image for the first SKU; "-2" falls back to the parent (un-suffixed 70773451) image.
        out = self._run(rows, ["70773451-Kota Doria Parent.png", "11111111 Bandhani.png"])

        self.assertEqual(Product.objects.count(), 4)
        first = Product.objects.get(sku="70773451")
        self.assertEqual(first.name, "Kota Doria - Wine")
        self.assertEqual(first.images.count(), 1)
        self.assertTrue(first.images.get().is_primary)
        self.assertTrue(first.images.get().image.name.endswith(".jpg"))
        self.assertEqual(self.image_headers, [b"\xff\xd8\xff"] * 3)  # real JPEG data, not renamed PNGs
        self.assertEqual(first.purchase_price, 0)
        self.assertEqual(first.collections.count(), 1)  # 'Breezy cotton' reused case-insensitively
        self.assertEqual(Product.objects.get(sku="70773451-2").images.count(), 1)
        self.assertEqual(Product.objects.get(sku="22222222").images.count(), 0)
        self.assertEqual(Product.objects.get(sku="11111111").mrp, 200)  # selling > MRP -> MRP raised
        slugs = set(Product.objects.filter(name="Bandhani Saree").values_list("slug", flat=True))
        self.assertEqual(len(slugs), 2)  # duplicate names get distinct slugs
        self.assertIn("Created without image: 22222222", out)

    def _existing_bandhani(self):
        rows = [["55555555", "Bandhani Saree", "old text", "", "Siiri", "Leher", "silk", "", 200, 100, None, 3]]
        self._run(rows, [])
        return Product.objects.get(sku="55555555")

    def test_update_existing_refreshes_details_and_adds_links_only(self) -> None:
        product = self._existing_bandhani()
        rows = [["55555555", "PURPLE FLORAL BANDHANI SAREE", "<p>New text</p>", "", "Siiri", "Leher", "",
                 "Purple", 999, 888, 5, 77, "Festive, Party Wear", "Party wear, Traditional"]]
        out = self._run(rows, [], update_existing=True)

        product.refresh_from_db()
        self.assertEqual(product.name, "Purple Floral Bandhani Saree")
        self.assertEqual(product.slug, "purple-floral-bandhani-saree")  # generated slug follows the name
        self.assertEqual(product.description, "<p>New text</p>")
        self.assertEqual(product.color, "Purple")
        self.assertEqual(set(product.occasions.values_list("name", flat=True)), {"Festive", "Party Wear"})
        self.assertEqual(set(product.styles.values_list("name", flat=True)), {"Party wear", "Traditional"})
        self.assertEqual(product.fabrics.get().name, "Silk")  # blank in the sheet: existing link kept
        self.assertEqual(product.collections.count(), 1)  # 'Leher' not duplicated
        self.assertEqual((product.base_price, product.stock_quantity), (100, 3))  # price/stock untouched
        self.assertIn("1 updated", out)

        again = self._run(rows, [], update_existing=True)
        self.assertIn("0 updated, 1 skipped (already up to date)", again)

    def test_update_existing_dry_run_and_custom_slug(self) -> None:
        product = self._existing_bandhani()
        rows = [["55555555", "Purple Saree", "d", "", "Siiri", "Leher", "", "Purple", 200, 100, None, 3,
                 "Festive", ""]]
        out = self._run(rows, [], update_existing=True, dry_run=True)
        product.refresh_from_db()
        self.assertEqual((product.name, product.color), ("Bandhani Saree", ""))
        self.assertFalse(product.occasions.exists())
        self.assertIn("UPDATE 55555555", out)

        Product.objects.filter(pk=product.pk).update(slug="my-custom-slug")
        self._run(rows, [], update_existing=True)
        product.refresh_from_db()
        self.assertEqual((product.name, product.slug), ("Purple Saree", "my-custom-slug"))

    def test_rerun_skips_existing_skus(self) -> None:
        rows = [["33333333", "Tussar Saree", "d", "", "Siiri", "", "", "", 100, 90, 50, 1]]
        self._run(rows, [])
        out = self._run(rows, [])
        self.assertEqual(Product.objects.filter(sku="33333333").count(), 1)
        self.assertIn("SKIP", out)


class LinkProductImagesTests(TestCase):
    """link_product_images: attach files already in MEDIA_ROOT to products without an image."""

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        from django.test import override_settings

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.media = Path(tmp.name)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        (self.media / "products" / "images").mkdir(parents=True)

    def _product(self, sku):
        return Product.objects.create(
            name=f"Saree {sku}", slug=f"saree-{sku}", sku=sku, base_price=90, mrp=100, purchase_price=0
        )

    def _run(self, rows, **options):
        from io import StringIO

        from django.core.management import call_command
        from openpyxl import Workbook

        wb = Workbook()
        wb.active.title = "Products"
        wb.active.append(["SKU *", "Image"])
        for row in rows:
            wb.active.append(row)
        wb.save(self.media / "sheet.xlsx")
        out = StringIO()
        call_command("link_product_images", sheet=str(self.media / "sheet.xlsx"), stdout=out, **options)
        return out.getvalue()

    def _file(self, name):
        (self.media / "products" / "images" / name).write_bytes(b"\xff\xd8\xff")
        return f"products/images/{name}"

    def test_links_only_products_without_an_image_and_is_rerunnable(self) -> None:
        new, has_image = self._product("11111111"), self._product("22222222")
        ProductImage.objects.create(product=has_image, image="products/images/old.jpg", is_primary=True)
        rows = [[11111111.0, self._file("11111111.jpg")], ["22222222", self._file("22222222.jpg")], ["33333333", None]]

        self._run(rows, dry_run=True)
        self.assertEqual(new.images.count(), 0)

        self._run(rows)
        self._run(rows)
        image = new.images.get()
        self.assertEqual(image.image.name, "products/images/11111111.jpg")  # linked in place, not copied
        self.assertTrue(image.is_primary)
        self.assertEqual(has_image.images.get().image.name, "products/images/old.jpg")

    def test_reports_missing_product_and_file_but_links_the_rest(self) -> None:
        from django.core.management.base import CommandError

        good, no_file = self._product("11111111"), self._product("22222222")
        rows = [
            ["22222222", "products/images/absent.jpg"],
            ["99999999", self._file("99999999.jpg")],
            ["11111111", self._file("11111111.jpg")],
        ]
        with self.assertRaisesMessage(CommandError, "2 row(s) could not be linked"):
            self._run(rows)
        self.assertEqual(good.images.count(), 1)
        self.assertEqual(no_file.images.count(), 0)
