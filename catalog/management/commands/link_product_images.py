"""Link photos already under MEDIA_ROOT to existing products, using the sheet's Image column.

The column holds a media-relative path such as ``products/images/53361153.jpg``.
Only products with no image are touched, so the command is safe to re-run.
No image processing happens here, which keeps it light on small servers.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from catalog.management.commands.import_products_from_sheet import TEMPLATE_SAMPLE_SKU, _clean, _sku
from catalog.models import Product, ProductImage


class Command(BaseCommand):
    help = "Attach the sheet's Image column files to products that have no image (idempotent)."

    def add_arguments(self, parser) -> None:
        sheet = Path(settings.BASE_DIR) / "newProductImage" / "SIIRI_PRODUCT_SHEET.xlsx"
        parser.add_argument("--sheet", default=str(sheet))
        parser.add_argument("--dry-run", action="store_true", help="Report the plan without writing anything.")

    def handle(self, *args, **options) -> None:
        dry_run = options["dry_run"]
        pairs = self._read_pairs(Path(options["sheet"]))
        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN — nothing will be written."))

        linked = skipped = 0
        problems: list[str] = []
        for sku, image_path in pairs:
            product = Product.objects.filter(sku__iexact=sku).first()
            if product is None:
                problems.append(f"{sku}: no product with this SKU")
            elif product.images.exists():
                skipped += 1
                self.stdout.write(f"SKIP   {sku} — already has an image")
            elif not default_storage.exists(image_path):
                problems.append(f"{sku}: file not found in media: {image_path}")
            else:
                if not dry_run:
                    ProductImage.objects.create(
                        product=product, image=image_path, alt_text=product.name, display_order=0, is_primary=True
                    )
                linked += 1
                self.stdout.write(f"LINK   {sku:<12} {product.name} -> {image_path}")

        verb = "would be linked" if dry_run else "linked"
        self.stdout.write(self.style.SUCCESS(f"\n{linked} image(s) {verb}, {skipped} product(s) skipped."))
        for problem in problems:
            self.stdout.write(self.style.ERROR(problem))
        if problems:
            raise CommandError(f"{len(problems)} row(s) could not be linked.")

    def _read_pairs(self, path: Path) -> list[tuple[str, str]]:
        """(SKU, image path) for every sheet row that has an Image value."""
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise CommandError("openpyxl is required: pip install -r requirements.txt") from exc
        if not path.is_file():
            raise CommandError(f"Sheet not found: {path}")

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = workbook["Products"].iter_rows(values_only=True)
            headers = [_clean(h).removesuffix("*").strip() for h in next(rows)]
            if "SKU" not in headers or "Image" not in headers:
                raise CommandError("Sheet needs the 'SKU' and 'Image' columns.")
            sku_at, image_at = headers.index("SKU"), headers.index("Image")
            pairs = [
                (_sku(cells[sku_at]), _clean(cells[image_at]))
                for cells in rows
                if len(cells) > max(sku_at, image_at) and _clean(cells[image_at])
            ]
        finally:
            workbook.close()

        pairs = [(sku, image) for sku, image in pairs if sku and sku != TEMPLATE_SAMPLE_SKU]
        if not pairs:
            raise CommandError("No rows with an Image value found in the sheet.")
        return pairs
