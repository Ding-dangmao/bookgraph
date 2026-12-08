"""Book upload API tests (validation + response contracts)."""

from backend.services.storage import StorageValidationError, prepare_upload, sanitize_filename


def test_sanitize_filename():
    assert sanitize_filename("../../a b.pdf") == "a_b.pdf"
    assert sanitize_filename("") == "upload.bin"


def test_reject_non_book_extension():
    try:
        prepare_upload(filename="notes.txt", content_type="text/plain", data=b"hello")
        assert False, "expected StorageValidationError"
    except StorageValidationError as exc:
        assert "扩展名" in str(exc)


def test_accept_pdf_magic():
    data = b"%PDF-1.4\n%" + b"0" * 100
    upload = prepare_upload(
        filename="demo.pdf",
        content_type="application/pdf",
        data=data,
    )
    assert upload.sha256
    assert upload.storage_path.startswith("originals/")
    assert upload.content_type == "application/pdf"
    upload.temp_path.unlink(missing_ok=True)


def test_accept_epub_zip_magic():
    data = b"PK\x03\x04" + b"0" * 100
    upload = prepare_upload(
        filename="demo.epub",
        content_type="application/epub+zip",
        data=data,
    )
    assert upload.content_type == "application/epub+zip"
    upload.temp_path.unlink(missing_ok=True)
