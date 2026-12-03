"""Upload handler that turns HEIC photos into JPEG before any form or admin sees them.

It sits first in ``FILE_UPLOAD_HANDLERS``. Every other upload is passed straight on
to Django's normal handlers; a HEIC upload is buffered, converted and returned as a
``.jpg`` file, so ``ImageField`` validation, dimension checks, previews, storage,
PDP/PLP and OG tags all work with it unchanged — in the dashboard and the Django admin.
"""

from __future__ import annotations

import io
import logging
import os
import tempfile

from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.files.uploadhandler import FileUploadHandler, StopFutureHandlers

from core.image_utils import is_heic, to_jpeg_bytes

logger = logging.getLogger(__name__)

SPOOL_IN_MEMORY_BYTES = 5 * 1024 * 1024  # larger HEIC uploads spill to disk while buffering


class HeicToJpegUploadHandler(FileUploadHandler):
    """Convert uploaded HEIC/HEIF files to JPEG."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.file = None  # closed by Django's parser if the upload is aborted

    def new_file(
        self,
        field_name,
        file_name,
        content_type,
        content_length,
        charset=None,
        content_type_extra=None,
    ):
        super().new_file(
            field_name, file_name, content_type, content_length, charset, content_type_extra
        )
        if is_heic(file_name, content_type):
            self.file = tempfile.SpooledTemporaryFile(max_size=SPOOL_IN_MEMORY_BYTES)
            raise StopFutureHandlers()  # no other handler should take this file

    def receive_data_chunk(self, raw_data, start):
        if self.file is None:
            return raw_data  # not HEIC: pass the chunk to the next handler
        self.file.write(raw_data)
        return None

    def file_complete(self, file_size):
        if self.file is None:
            return None
        buffered, self.file = self.file, None
        try:
            buffered.seek(0)
            try:
                data = to_jpeg_bytes(buffered)
                name = os.path.splitext(self.file_name)[0] + ".jpg"
                content_type = "image/jpeg"
            except Exception:  # noqa: BLE001 — a corrupt HEIC must be a form error, not a 500
                logger.warning(
                    "Could not convert HEIC upload %r; leaving it for form validation",
                    self.file_name,
                    exc_info=True,
                )
                buffered.seek(0)
                data, name, content_type = buffered.read(), self.file_name, self.content_type
        finally:
            buffered.close()
        return InMemoryUploadedFile(
            file=io.BytesIO(data),
            field_name=self.field_name,
            name=name,
            content_type=content_type,
            size=len(data),
            charset=self.charset,
            content_type_extra=self.content_type_extra,
        )
