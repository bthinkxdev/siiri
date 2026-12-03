"""Tests for core management commands."""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from core.services import get_site_settings


class ResetBrandContactTests(TestCase):
    def _run(self, *args: str) -> None:
        call_command("reset_brand_contact", *args, stdout=StringIO())

    def test_resets_legacy_values_only(self) -> None:
        site = get_site_settings()
        site.site_name = "YARN GUY"
        site.whatsapp_number = "+919961170396"
        site.vendor_email = "YarnGuyOnline@gmail.com"
        site.order_notification_email = "owner@example.com"
        site.save()

        self._run()
        site.refresh_from_db()
        self.assertEqual(site.site_name, "SIIRI COUTURE")
        self.assertEqual(site.whatsapp_number, "")
        self.assertEqual(site.vendor_email, "")
        self.assertEqual(site.order_notification_email, "owner@example.com")

        self._run()  # idempotent
        site.refresh_from_db()
        self.assertEqual(site.order_notification_email, "owner@example.com")

    def test_dry_run_saves_nothing(self) -> None:
        site = get_site_settings()
        site.site_name = "YARN GUY"
        site.save()
        self._run("--dry-run")
        site.refresh_from_db()
        self.assertEqual(site.site_name, "YARN GUY")


def _heic(size=(64, 48), color="red") -> bytes:
    import io

    from PIL import Image

    from core.image_utils import register_heif

    register_heif()
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="HEIF")
    return buf.getvalue()


class HeicConversionTests(TestCase):
    """HEIC uploads are converted to JPEG before any form or admin sees them."""

    def _files(self, **uploads):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import RequestFactory

        data = {field: SimpleUploadedFile(name, body, content_type=ctype) for field, (name, body, ctype) in uploads.items()}
        return RequestFactory().post("/upload/", data).FILES

    def test_heic_upload_becomes_a_jpeg(self) -> None:
        import io

        from PIL import Image

        files = self._files(image=("IMG_0001.HEIC", _heic(), "image/heic"))
        upload = files["image"]
        body = upload.read()
        self.assertEqual(upload.name, "IMG_0001.jpg")
        self.assertEqual(upload.content_type, "image/jpeg")
        self.assertEqual(body[:3], b"\xff\xd8\xff")
        self.assertEqual(Image.open(io.BytesIO(body)).size, (64, 48))

    def test_heic_with_a_generic_content_type_is_still_converted(self) -> None:
        upload = self._files(image=("photo.heif", _heic(), "application/octet-stream"))["image"]
        self.assertEqual(upload.name, "photo.jpg")

    def test_large_heic_is_shrunk(self) -> None:
        import io

        from PIL import Image

        upload = self._files(image=("wide.heic", _heic(size=(3000, 1000)), "image/heic"))["image"]
        self.assertEqual(Image.open(io.BytesIO(upload.read())).size, (2000, 667))

    def test_other_uploads_pass_through_untouched(self) -> None:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (4, 4), "blue").save(buf, "PNG")
        files = self._files(
            plain=("shot.png", buf.getvalue(), "image/png"),
            phone=("shot.heic", _heic(), "image/heic"),
            doc=("manual.pdf", b"%PDF-1.4 hi", "application/pdf"),
        )
        self.assertEqual((files["plain"].name, files["plain"].read()), ("shot.png", buf.getvalue()))
        self.assertEqual(files["phone"].name, "shot.jpg")
        self.assertEqual((files["doc"].name, files["doc"].read()), ("manual.pdf", b"%PDF-1.4 hi"))

    def test_corrupt_heic_is_left_for_form_validation(self) -> None:
        from django import forms

        upload = self._files(image=("broken.heic", b"definitely not an image", "image/heic"))["image"]
        self.assertEqual(upload.name, "broken.heic")  # not converted, and no exception
        with self.assertRaises(forms.ValidationError):
            forms.ImageField().clean(upload)

    def test_exif_rotation_is_applied(self) -> None:
        import io

        from PIL import Image

        from core.image_utils import to_jpeg_bytes

        exif = Image.Exif()
        exif[0x0112] = 6  # stored sideways; must be displayed rotated
        buf = io.BytesIO()
        Image.new("RGB", (40, 20), "green").save(buf, "JPEG", exif=exif)
        self.assertEqual(Image.open(io.BytesIO(to_jpeg_bytes(io.BytesIO(buf.getvalue())))).size, (20, 40))
