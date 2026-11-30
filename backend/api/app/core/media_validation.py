from fastapi import HTTPException, status

ALLOWED_MEDIA_SPECS: dict[str, dict[str, int]] = {
    "photo": {
        "image/jpeg": 25 * 1024 * 1024,
        "image/png": 25 * 1024 * 1024,
        "image/webp": 25 * 1024 * 1024,
    },
    "video": {
        "video/mp4": 500 * 1024 * 1024,
        "video/quicktime": 500 * 1024 * 1024,
        "video/webm": 500 * 1024 * 1024,
    },
    "audio": {
        "audio/wav": 100 * 1024 * 1024,
        "audio/mpeg": 100 * 1024 * 1024,
        "audio/mp4": 100 * 1024 * 1024,
        "audio/ogg": 100 * 1024 * 1024,
    },
}

PURPOSE_TO_CONSENT: dict[str, str] = {
    "memory": "memory_ingestion",
    "avatar": "visual_likeness",
    "voice": "voice_cloning",
}


def validate_upload_metadata(asset_type: str, mime_type: str, byte_size: int) -> int:
    """Validate asset_type, MIME allowlist, and max byte size; return max allowed bytes."""
    allowed_mimes = ALLOWED_MEDIA_SPECS.get(asset_type)
    if allowed_mimes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported asset_type: {asset_type}",
        )
    max_bytes = allowed_mimes.get(mime_type)
    if max_bytes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Disallowed mime_type '{mime_type}' for asset_type '{asset_type}'",
        )
    if byte_size <= 0 or byte_size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"byte_size {byte_size} exceeds limit {max_bytes} for {mime_type}",
        )
    return max_bytes


def validate_magic_bytes(mime_type: str, header: bytes) -> None:
    """Verify the first 16-32 bytes match the declared MIME type."""
    if not header:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Uploaded file is empty",
        )

    matched = False
    if mime_type == "image/jpeg":
        matched = header.startswith(b"\xff\xd8\xff")
    elif mime_type == "image/png":
        matched = header.startswith(b"\x89PNG\r\n\x1a\n")
    elif mime_type == "image/webp":
        matched = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    elif mime_type in {"video/mp4", "audio/mp4"}:
        matched = len(header) >= 12 and header[4:8] == b"ftyp"
    elif mime_type == "video/quicktime":
        matched = len(header) >= 12 and header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide"}
    elif mime_type == "video/webm":
        matched = header.startswith(b"\x1a\x45\xdf\xa3")
    elif mime_type == "audio/wav":
        matched = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    elif mime_type == "audio/mpeg":
        matched = header.startswith(b"ID3") or (
            len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
        )
    elif mime_type == "audio/ogg":
        matched = header.startswith(b"OggS")

    if not matched:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"File magic bytes do not match declared mime_type '{mime_type}'",
        )
