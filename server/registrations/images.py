from config.images import (
    ALLOWED_IMAGE_FORMATS as PROOF_FORMATS,
)
from config.images import (
    MAX_IMAGE_BYTES as MAX_PROOF_BYTES,
)
from config.images import (
    MAX_IMAGE_PIXELS as MAX_PROOF_PIXELS,
)
from config.images import sanitize_image_upload

__all__ = [
    "MAX_PROOF_BYTES",
    "MAX_PROOF_PIXELS",
    "PROOF_FORMATS",
    "prepare_payment_image",
]


def prepare_payment_image(upload):
    """Decode and re-encode proof images, discarding metadata and trailing data."""
    return sanitize_image_upload(
        upload,
        field_name="proof_file",
        required=True,
        required_message="A payment proof image is required.",
        max_bytes=MAX_PROOF_BYTES,
        max_pixels=MAX_PROOF_PIXELS,
    )
