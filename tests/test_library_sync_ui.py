"""Integracao da biblioteca com a janela principal (thread, avisos, lista)."""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import time

from PySide6.QtWidgets import QApplication, QMessageBox

from app.database.connection import DatabaseConnection
from app.database.schema import DatabaseSchemaManager
from app.library.downloader import DownloadError
from app.library.sync import LibrarySync
from app.ui.main_window import MainWindow

from tests.test_library_sync import BOOK, FakeDownloader


def _window():
    app = QApplication.instance() or QApplication(sys.argv)
    tmp = tempfile.mkdtemp()
    db = DatabaseConnection(os.path.join(tmp, "t.db"))
    DatabaseSchemaManager(db).initialize_database()
    w = MainWindow(db_conn=db)
    return w, db, os.path.join(tmp, "books")


def _wait_done(w, timeout_s=15.0):
    # NAO usar QTest.qWait aqui: ele deixa a thread de trabalho sem tempo de CPU
    # (no app real o app.exec() cuida disso). processEvents + sleep curto = igual ao app.
    app = QApplication.instance()
    start = time.time()
    while w._library_thread is not None and time.time() - start < timeout_s:
        app.processEvents()
        time.sleep(0.01)
    assert w._library_thread is None, "sincronizacao nao terminou"


@pytest.fixture
def boxes(monkeypatch):
    calls = {"info": [], "warn": []}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: calls["info"].append(a[1:3]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: calls["warn"].append(a[1:3]))
    return calls


def test_window_does_not_sync_by_itself():
    w, db, books = _window()
    assert getattr(w, "_library_thread", None) is None
    assert w.combo_docs.count() == 0


def test_first_sync_populates_document_list_and_shows_summary(boxes):
    w, db, books = _window()
    w._make_library_sync = lambda: LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader())
    w.start_library_sync()
    _wait_done(w)
    assert w.combo_docs.count() == 1 and w.combo_docs.itemText(0) == "Livro X"
    assert len(boxes["info"]) == 1 and "Itens indexados" in boxes["info"][0][1]
    assert w.btn_sync_library.isEnabled()


def test_startup_failure_with_existing_book_is_silent(boxes):
    w, db, books = _window()
    w._make_library_sync = lambda: LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader())
    w.start_library_sync()
    _wait_done(w)
    boxes["info"].clear()
    from app.library.catalog import CatalogBook
    bumped = CatalogBook("livro-x", "Livro X", "Livro-X.pdf", "CITATIONS_BOOK", "FILEID", 2)
    w._make_library_sync = lambda: LibrarySync(db, books, "2.8.0", [bumped], FakeDownloader(fail=DownloadError("sem internet")))
    w.start_library_sync()  # abertura do app: nao manual
    _wait_done(w)
    assert boxes["warn"] == [], "sem internet durante o culto nao pode abrir janela"
    assert w.combo_docs.count() == 1, "livro atual continua disponivel"
    assert "continua disponível" in w.statusBar().currentMessage()


def test_manual_click_reports_failure_with_a_dialog(boxes):
    w, db, books = _window()
    w._make_library_sync = lambda: LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader(fail=DownloadError("sem internet")))
    w.btn_sync_library.click()
    _wait_done(w)
    assert len(boxes["warn"]) == 1 and "sem internet" in boxes["warn"][0][1]
    assert w.combo_docs.count() == 0


def test_second_start_while_running_is_ignored(boxes):
    w, db, books = _window()
    w._make_library_sync = lambda: LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader())
    w.start_library_sync()
    first = w._library_thread
    w.start_library_sync()
    assert w._library_thread is first
    _wait_done(w)


def test_sync_shows_progress_bar_during_download_and_hides_it_after(boxes):
    w, db, books = _window()
    w._make_library_sync = lambda: LibrarySync(db, books, "2.8.0", [BOOK], FakeDownloader())
    # barra acompanha o download
    w._on_library_download_progress("Livro X", 500_000, 1_000_000)
    bar = w.sync_progress
    assert bar.maximum() == 100 and bar.value() == 50 and not bar.isHidden()
    assert "Baixando Livro X" in w.statusBar().currentMessage()
    # tamanho desconhecido -> barra "ocupada"
    w._on_library_download_progress("Livro X", 500_000, 0)
    assert bar.maximum() == 0
    # indexando -> ocupada
    w._on_library_progress("Indexando Livro X...")
    assert bar.maximum() == 0 and not bar.isHidden()
    # fim da sincronizacao -> some
    w.start_library_sync()
    _wait_done(w)
    assert bar.isHidden()
