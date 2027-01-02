"""Catalogo: consistencia dos livros (v2.8.2). Sem rede."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.library.catalog import CATALOG, drive_download_url


def test_catalog_entries_are_unique_and_valid():
    assert len(CATALOG) == 4
    for field in ("catalog_id", "title", "filename", "drive_file_id"):
        vals = [getattr(b, field) for b in CATALOG]
        assert len(set(vals)) == len(vals), f"{field} repetido"
    for b in CATALOG:
        assert b.profile_type in ("CITATIONS_BOOK", "PARAGRAPH_BOOK")
        assert b.filename.lower().endswith(".pdf") and " " not in b.filename
        assert b.revision >= 1
        assert b.drive_file_id in drive_download_url(b.drive_file_id)


def test_paragraph_books_and_citations_book_profiles():
    by = {b.catalog_id: b.profile_type for b in CATALOG}
    assert by["libro-de-citas"] == "CITATIONS_BOOK"
    assert all(by[i] == "PARAGRAPH_BOOK" for i in
               ("las-siete-edades", "los-siete-sellos", "revelacion-de-jesucristo"))
