"""Shared Pillow image sanitization (size/pixel caps, EXIF strip, UUID names)."""

import warnings
from io import BytesIO
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
ALLOWED_IMAGE_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def sanitize_image_upload(
    upload,
    *,
    field_name: str,
    required: bool = True,
    required_message: str = "An image is required.",
    max_bytes: int = MAX_IMAGE_BYTES,
    max_pixels: int = MAX_IMAGE_PIXELS,
):
    """Decode and re-encode uploaded images, stripping metadata and trailing bytes."""
    if upload is None:
        if required:
            raise ValidationError({field_name: required_message})
        return None
    if not 0 < upload.size <= max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise ValidationError(
            {field_name: f"Upload an image no larger than {limit_mb} MB."}
        )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            upload.seek(0)
            with Image.open(upload) as image:
                image_format = image.format
                is_mpo = image_format == "MPO"
                if image_format not in ALLOWED_IMAGE_FORMATS and not is_mpo:
                    raise ValueError("Unsupported image format")
                if image.width * image.height > max_pixels or (
                    not is_mpo and getattr(image, "is_animated", False)
                ):
                    raise ValueError("Image is too large or animated")
                image.verify()
            output_format = "JPEG" if is_mpo else image_format
            upload.seek(0)
            with Image.open(upload) as image:
                if is_mpo:
                    image.seek(0)
                image.load()
                # Copy pixels into a new image so EXIF and other metadata cannot survive.
                pixels = ImageOps.exif_transpose(image).convert(
                    "RGBA" if output_format != "JPEG" else "RGB"
                )
                clean = Image.new(pixels.mode, pixels.size)
                clean.paste(pixels)
                output = BytesIO()
                clean.save(output, format=output_format)
    except (
        OSError,
        ValueError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        limit_mp = max_pixels // 1_000_000
        raise ValidationError(
            {
                field_name: (
                    "Upload a valid, still JPEG, PNG, or WebP image "
                    f"(up to {limit_mp} megapixels)."
                )
            }
        ) from error
    finally:
        upload.seek(0)
    if output.tell() > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise ValidationError(
            {
                field_name: (
                    f"The processed image exceeds {limit_mb} MB. Use a smaller image."
                )
            }
        )
    return ContentFile(
        output.getvalue(), name=f"{uuid4().hex}.{ALLOWED_IMAGE_FORMATS[output_format]}"
    )
