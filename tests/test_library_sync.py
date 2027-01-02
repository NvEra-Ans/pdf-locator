"""
Download e importacao automaticos dos livros do catalogo (app/library), v2.8.0.
Nenhum teste usa a internet: o downloader e injetado.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hashlib
import sqlite3
import tempfile

import fitz
import pytest

from app.database.connection import DatabaseConnection
from app.database.schema import DatabaseSchemaManager
from app.indexing.citations_indexer import CitationsIndexer
from app.library.catalog import CATALOG, CatalogBook, drive_download_url
from app.library.downloader import DownloadError, validate_pdf
from app.library.sync import (
    LibrarySync, UP_TO_DATE, DOWNLOADED, REINDEXED, ERROR,
)

W, H = 612.0, 792.0


def _make_book_pdf(path, marker="um"):
    """PDF de citas sintetico, grande o bastante para passar na validacao."""
    doc = fitz.open()
    for pg in range(3):
        page = doc.new_page(width=W, height=H)
        y = 60
        for i in range(6):
            n = pg * 6 + i + 1
            page.insert_text((43, y), f"{n} - 'Texto numero {n} do livro {marker}. " + "palavra " * 6, fontsize=10.2)
            page.insert_text((43, y + 11), "segunda linha do extrato " + "texto " * 8 + ".'", fontsize=10.2)
            page.insert_text((190, y + 24), f"Titulo {n}", fontsize=10.2)
            page.insert_text((190, y + 35), "Jeffersonville, Ind., 1-1-56", fontsize=10.2)
            y += 120
        page.insert_text((300, 760), str(pg + 1), fontsize=8)
    # enche com bytes de metadados para passar o minimo de tamanho
    doc.set_metadata({"title": "x" * 10})
    doc.save(path)
    doc.close()
    if os.path.getsize(path) < 60 * 1024:
        with open(path, "ab") as fh:
            fh.write(b"\n%" + b"padding " * 9000 + b"\n")


class FakeDownloader:
    def __init__(self, marker="um", fail=None):
        self.calls = 0
        self.marker = marker
        self.fail = fail

    def __call__(self, url, dest, progress_cb=None):
        self.calls += 1
        if self.fail:
            raise self.fail
        _make_book_pdf(dest, self.marker)
        if progress_cb:
            size = os.path.getsize(dest)
            progress_cb(size // 2, size)
            progress_cb(size, size)
        return validate_pdf(dest)


def _env():
    tmp = tempfile.mkdtemp()
    db = DatabaseConnection(os.path.join(tmp, "t.db"))
    DatabaseSchemaManager(db).initialize_database()
    books = os.path.join(tmp, "books")
    return db, books


BOOK = CatalogBook("livro-x", "Livro X", "Livro-X.pdf", "CITATIONS_BOOK", "FILEID", 1)


def _docs(db):
    with db.get_connection() as c:
        return c.execute("SELECT id, title, hash, catalog_id, catalog_revision, index_app_version FROM documents").fetchall()


def _count_entries(db, doc_id):
    with db.get_connection() as c:
        return c.execute("SELECT COUNT(*) FROM text_entries WHERE document_id=?", (doc_id,)).fetchone()[0]


def test_first_run_downloads_and_indexes():
    db, books = _env()
    dl = FakeDownloader()
    res = LibrarySync(db, books, "2.8.0", [BOOK], dl).sync_all()[0]
    assert res.status == DOWNLOADED, res
    assert dl.calls == 1
    assert res.entries > 0 and res.pages == 3
    docs = _docs(db)
    assert len(docs) == 1
    assert docs[0]["catalog_id"] == "livro-x" and docs[0]["index_app_version"] == "2.8.0"
    assert docs[0]["hash"] == hashlib.sha256(open(os.path.join(books, "Livro-X.pdf"), "rb").read()).hexdigest()
    assert _count_entries(db, docs[0]["id"]) == res.entries


def test_second_run_same_version_does_nothing_and_uses_no_network():
    db, books = _env()
    dl = FakeDownloader()
    LibrarySync(db, books, "2.8.0", [BOOK], dl).sync_all()
    res = LibrarySync(db, books, "2.8.0", [BOOK], dl).sync_all()[0]
    assert res.status == UP_TO_DATE
    assert dl.calls == 1  # nao baixou de novo


def test_new_app_version_reindexes_without_download():
    db, books = _env()
    dl = FakeDownloader()
    LibrarySync(db, books, "2.8.0", [BOOK], dl).sync_all()
    res = LibrarySync(db, books, "2.8.1", [BOOK], dl).sync_all()[0]
    assert res.status == REINDEXED
    assert dl.calls == 1
    docs = _docs(db)
    assert len(docs) == 1 and docs[0]["index_app_version"] == "2.8.1"
    assert _count_entries(db, docs[0]["id"]) == res.entries > 0


def test_manually_imported_same_file_is_adopted_not_duplicated():
    db, books = _env()
    os.makedirs(books)
    path = os.path.join(books, "Livro-X.pdf")
    _make_book_pdf(path)
    h = hashlib.sha256(open(path, "rb").read()).hexdigest()
    with db.get_connection() as c:
        cur = c.cursor()
        cur.execute("INSERT INTO documents (filename, filepath, title, hash, profile_type) VALUES (?,?,?,?,?)",
                    ("Livro-X.pdf", path, "Livro-X.pdf", h, "CITATIONS_BOOK"))
        old_id = cur.lastrowid
        c.commit()
    CitationsIndexer(db).index_document(old_id, path)
    res = LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader()).sync_all()[0]
    assert res.status == REINDEXED  # arquivo ja estava no disco: sem download
    docs = _docs(db)
    assert len(docs) == 1, "nao pode duplicar na lista"
    assert docs[0]["catalog_id"] == "livro-x" and docs[0]["hash"] == h
    assert docs[0]["id"] != old_id


def test_download_failure_keeps_existing_book_intact():
    db, books = _env()
    LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader()).sync_all()
    before = _docs(db)[0]
    bumped = CatalogBook("livro-x", "Livro X", "Livro-X.pdf", "CITATIONS_BOOK", "FILEID", 2)
    res = LibrarySync(db, books, "2.8.0", [bumped], FakeDownloader(fail=DownloadError("sem internet"))).sync_all()[0]
    assert res.status == ERROR and "sem internet" in res.message
    assert res.had_previous_document is True
    after = _docs(db)
    assert len(after) == 1 and after[0]["id"] == before["id"]
    assert after[0]["catalog_revision"] == 1
    assert _count_entries(db, after[0]["id"]) > 0


def test_index_failure_rolls_back_and_keeps_old_book(monkeypatch):
    db, books = _env()
    LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader()).sync_all()
    before = _docs(db)[0]
    orig = CitationsIndexer.index_document

    def boom(self, doc_id, path):
        orig(self, doc_id, path)
        raise RuntimeError("falhou no meio")

    monkeypatch.setattr(CitationsIndexer, "index_document", boom)
    res = LibrarySync(db, books, "2.8.1", [BOOK], FakeDownloader()).sync_all()[0]
    assert res.status == ERROR
    after = _docs(db)
    assert len(after) == 1 and after[0]["id"] == before["id"], "nao pode sobrar documento pela metade"
    assert _count_entries(db, before["id"]) > 0
    with db.get_connection() as c:
        left = c.execute("SELECT COUNT(*) FROM fts_entries WHERE document_id NOT IN (SELECT id FROM documents)").fetchone()[0]
    assert left == 0, "sobrou indice de busca de documento apagado"


def test_revision_bump_redownloads_and_replaces():
    db, books = _env()
    dl = FakeDownloader(marker="um")
    LibrarySync(db, books, "2.8.0", [BOOK], dl).sync_all()
    bumped = CatalogBook("livro-x", "Livro X", "Livro-X.pdf", "CITATIONS_BOOK", "FILEID", 2)
    dl2 = FakeDownloader(marker="dois")
    res = LibrarySync(db, books, "2.8.0", [bumped], dl2).sync_all()[0]
    assert res.status == DOWNLOADED and dl2.calls == 1
    docs = _docs(db)
    assert len(docs) == 1 and docs[0]["catalog_revision"] == 2


def test_validate_pdf_rejects_html_and_tiny_files():
    tmp = tempfile.mkdtemp()
    html = os.path.join(tmp, "a.pdf")
    with open(html, "wb") as fh:
        fh.write(b"<html>" + b"x" * 100_000 + b"</html>")
    with pytest.raises(DownloadError):
        validate_pdf(html)
    tiny = os.path.join(tmp, "b.pdf")
    with open(tiny, "wb") as fh:
        fh.write(b"%PDF-1.4 tiny")
    with pytest.raises(DownloadError):
        validate_pdf(tiny)
    good = os.path.join(tmp, "c.pdf")
    _make_book_pdf(good)
    assert validate_pdf(good) == 3


def test_schema_migration_adds_catalog_columns_to_old_database():
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "old.db")
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL,
        filepath TEXT NOT NULL, title TEXT NOT NULL, hash TEXT UNIQUE NOT NULL, profile_type TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("INSERT INTO documents (filename, filepath, title, hash, profile_type) VALUES ('a','b','c','h','CITATIONS_BOOK')")
    conn.commit(); conn.close()
    db = DatabaseConnection(path)
    DatabaseSchemaManager(db).initialize_database()
    DatabaseSchemaManager(db).initialize_database()  # idempotente
    with db.get_connection() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(documents)")}
        assert {"catalog_id", "catalog_revision", "index_app_version"} <= cols
        assert c.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


def test_catalog_has_libro_de_citas_with_expected_url():
    ids = {b.catalog_id: b for b in CATALOG}
    b = ids["libro-de-citas"]
    assert b.profile_type == "CITATIONS_BOOK"
    assert drive_download_url(b.drive_file_id) == (
        "https://drive.usercontent.google.com/download?id=1DM0Mo9ViYhRME9HfsLfHYZz76wBXzZjU&export=download"
    )
