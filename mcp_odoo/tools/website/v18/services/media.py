"""Website logo/favicon image validation, downloading, and base64 encoding."""

from __future__ import annotations

import base64
import binascii
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

MAX_WEBSITE_IMAGE_BYTES = 8 * 1024 * 1024
WEBSITE_IMAGE_TIMEOUT = 30


def is_image_bytes(data: bytes) -> bool:
    """Recognize image formats accepted by Odoo's binary image fields."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"\xff\xd8\xff"):
        return True
    if data.startswith((b"GIF87a", b"GIF89a")):
        return True
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return True
    if data.startswith(b"BM"):
        return True
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return True
    if data.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")):
        return True
    prefix = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return prefix.startswith(b"<svg") or (prefix.startswith(b"<?xml") and b"<svg" in prefix)


def decode_website_image(value: str, field: str) -> bytes:
    compact = "".join(value.split())
    try:
        return base64.b64decode(compact.encode("ascii"), validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
        raise ValueError(f"{field} must be valid base64 image data or an HTTP(S) image URL") from exc


def download_website_image(url: str, field: str) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field} URL must use HTTP or HTTPS")
    if parsed.username or parsed.password:
        raise ValueError(f"{field} URL must not contain credentials")
    request = Request(
        url,
        headers={
            "User-Agent": "mcp-odoo/1.0",
            "Accept": "image/*",
        },
    )
    try:
        with urlopen(request, timeout=WEBSITE_IMAGE_TIMEOUT) as response:
            final_scheme = urlsplit(response.geturl()).scheme.lower()
            if final_scheme not in ("http", "https"):
                raise ValueError(f"{field} URL redirected to a non-HTTP(S) resource")
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > MAX_WEBSITE_IMAGE_BYTES:
                        raise ValueError(f"{field} image exceeds {MAX_WEBSITE_IMAGE_BYTES} bytes")
                except ValueError as exc:
                    if str(exc).startswith(f"{field} image"):
                        raise
            data = response.read(MAX_WEBSITE_IMAGE_BYTES + 1)
            content_type = (
                response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            )
    except URLError as exc:
        raise ValueError(f"could not download {field} image: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ValueError(f"timed out downloading {field} image") from exc
    if (
        content_type
        and not content_type.startswith("image/")
        and content_type != "application/octet-stream"
    ):
        raise ValueError(f"{field} URL did not return an image Content-Type")
    return data


def encode_website_image(value: str, field: str) -> str:
    """Convert a data URL, raw base64, or HTTP(S) URL to Odoo binary base64."""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    value = value.strip()
    if not value:
        return ""
    if value.lower().startswith("data:"):
        try:
            header, encoded = value.split(",", 1)
        except ValueError as exc:
            raise ValueError(f"{field} data URL is invalid") from exc
        media_type = header[5:].split(";", 1)[0].strip().lower()
        if not media_type.startswith("image/") or ";base64" not in header.lower():
            raise ValueError(f"{field} must be an image base64 data URL")
        data = decode_website_image(encoded, field)
    else:
        scheme = urlsplit(value).scheme.lower()
        if scheme in ("http", "https"):
            data = download_website_image(value, field)
        elif scheme:
            raise ValueError(f"{field} URL must use HTTP or HTTPS")
        else:
            data = decode_website_image(value, field)
    if not data:
        raise ValueError(f"{field} image is empty")
    if len(data) > MAX_WEBSITE_IMAGE_BYTES:
        raise ValueError(f"{field} image exceeds {MAX_WEBSITE_IMAGE_BYTES} bytes")
    if not is_image_bytes(data):
        raise ValueError(f"{field} is not a recognized image")
    return base64.b64encode(data).decode("ascii")
