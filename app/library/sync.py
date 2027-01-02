"""Sincroniza os livros do catálogo: baixa o que falta e reindexa quando preciso.

Regras (decididas com o usuário):
- Primeira vez (livro ainda não existe no computador): baixa do Drive e importa.
- Atualizou o app (versão diferente da que gerou a indexação): REINDEXA o livro
  que já está no computador -- sem rede. A indexação é rápida (~3 s no Libro de
  Citas inteiro) e o app muda a lógica de indexação com frequência, então usar a
  versão do app como gatilho não deixa índice velho para trás por esquecimento.
- Revisão do livro mudou no catálogo: baixa de novo.
- Sem mudança: não faz NADA e não usa rede (o app abre normalmente offline).

Segurança dos dados:
- O livro novo é indexado como um documento À PARTE. Só quando termina sem erro
  o documento antigo é apagado e o novo assume o lugar. Se o download, a
  validação ou a indexação falharem, o livro que já estava funcionando continua
  exatamente como estava.
- Se o usuário já tinha importado à mão o MESMO arquivo (mesmo hash), esse
  documento é adotado (substituído), sem duplicar na lista.
"""

import hashlib
import os
from dataclasses import dataclass
from typing import Callable, List, Optional

from app.indexing.citations_indexer import CitationsIndexer
from app.indexing.paragraph_indexer import ParagraphIndexer
from app.library.catalog import CATALOG, CatalogBook, drive_download_url
from app.library.downloader import DownloadError, download_pdf, validate_pdf

# status possíveis de um resultado
UP_TO_DATE = "up_to_date"
DOWNLOADED = "downloaded"     # baixou e importou (primeira vez ou revisão nova)
REINDEXED = "reindexed"       # só reindexou o arquivo que já estava no computador
ERROR = "error"


@dataclass
class SyncResult:
    catalog_id: str
    title: str
    status: str
    message: str = ""
    entries: int = 0
    pages: int = 0
    size_bytes: int = 0
    had_previous_document: bool = False


Downloader = Callable[[str, str, Optional[Callable[[int, int], None]]], int]


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _delete_document_rows(conn, doc_id: int) -> None:
    # Tabelas normais apagam em cascata; as virtuais FTS5 precisam ser limpas à mão.
    conn.execute("DELETE FROM fts_entries WHERE document_id = ?", (doc_id,))
    conn.execute("DELETE FROM fts_paragraphs WHERE document_id = ?", (doc_id,))
    conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


class LibrarySync:
    def __init__(
        self,
        db_conn,
        books_dir: str,
        app_version: str,
        catalog: Optional[List[CatalogBook]] = None,
        downloader: Optional[Downloader] = None,
    ):
        self.db_conn = db_conn
        self.books_dir = books_dir
        self.app_version = app_version
        self.catalog = list(CATALOG if catalog is None else catalog)
        self.downloader = downloader or download_pdf

    # ------------------------------------------------------------------ API

    def sync_all(
        self,
        progress_cb: Optional[Callable[[str], None]] = None,
        bytes_cb: Optional[Callable[[str, int, int], None]] = None,
    ) -> List[SyncResult]:
        """`progress_cb(mensagem)` narra as etapas; `bytes_cb(titulo, baixados,
        total)` acompanha o download (total 0 se desconhecido)."""
        results = []
        for book in self.catalog:
            try:
                results.append(self._sync_book(book, progress_cb, bytes_cb))
            except DownloadError as exc:
                results.append(SyncResult(
                    book.catalog_id, book.title, ERROR, str(exc),
                    had_previous_document=self._has_doc(book.catalog_id),
                ))
            except Exception as exc:  # nunca derruba o app por causa da biblioteca
                results.append(SyncResult(
                    book.catalog_id, book.title, ERROR,
                    f"Falha inesperada ao atualizar o livro: {exc}",
                    had_previous_document=self._has_doc(book.catalog_id),
                ))
        return results

    # ------------------------------------------------------------- internos

    def _current_doc(self, catalog_id: str):
        with self.db_conn.get_connection() as conn:
            return conn.execute(
                "SELECT id, catalog_revision, index_app_version FROM documents WHERE catalog_id = ?",
                (catalog_id,),
            ).fetchone()

    def _has_doc(self, catalog_id: str) -> bool:
        try:
            return self._current_doc(catalog_id) is not None
        except Exception:
            return False

    def _sync_book(self, book: CatalogBook, progress_cb, bytes_cb=None) -> SyncResult:
        say = progress_cb or (lambda _m: None)
        os.makedirs(self.books_dir, exist_ok=True)
        local_path = os.path.join(self.books_dir, book.filename)
        doc = self._current_doc(book.catalog_id)
        have_file = os.path.isfile(local_path)

        needs_download = (not have_file) or (doc is not None and doc["catalog_revision"] != book.revision)
        if not needs_download and doc is not None and doc["index_app_version"] == self.app_version:
            return SyncResult(book.catalog_id, book.title, UP_TO_DATE, had_previous_document=True)

        status = REINDEXED
        if needs_download:
            say(f"Baixando {book.title}...")
            self.downloader(
                drive_download_url(book.drive_file_id),
                local_path,
                (lambda done, total: bytes_cb(book.title, done, total)) if bytes_cb else None,
            )
            status = DOWNLOADED
        else:
            # arquivo já está no computador: só confere que ainda é um PDF legível
            validate_pdf(local_path)

        say(f"Indexando {book.title}...")
        file_hash = _file_sha256(local_path)
        pages, entries = self._index_and_swap(book, local_path, file_hash)
        return SyncResult(
            book.catalog_id, book.title, status,
            entries=entries, pages=pages,
            size_bytes=os.path.getsize(local_path),
            had_previous_document=doc is not None,
        )

    def _index_and_swap(self, book: CatalogBook, path: str, file_hash: str):
        # Documentos que serão substituídos: o já gerenciado por este livro e/ou
        # um importado à mão com o mesmo conteúdo (mesmo hash).
        with self.db_conn.get_connection() as conn:
            old_ids = {
                r["id"] for r in conn.execute(
                    "SELECT id FROM documents WHERE catalog_id = ? OR hash = ?",
                    (book.catalog_id, file_hash),
                ).fetchall()
            }
            cur = conn.cursor()
            # hash provisório (coluna é UNIQUE e o antigo ainda existe)
            cur.execute(
                "INSERT INTO documents (filename, filepath, title, hash, profile_type, "
                "catalog_id, catalog_revision, index_app_version) VALUES (?,?,?,?,?,?,?,?)",
                (book.filename, path, book.title, file_hash + ":novo", book.profile_type,
                 book.catalog_id, book.revision, self.app_version),
            )
            new_id = cur.lastrowid
            conn.commit()

        try:
            indexer = (
                ParagraphIndexer(self.db_conn)
                if book.profile_type == "PARAGRAPH_BOOK"
                else CitationsIndexer(self.db_conn)
            )
            indexer.index_document(new_id, path)
            with self.db_conn.get_connection() as conn:
                pages = conn.execute(
                    "SELECT COUNT(*) FROM pages WHERE document_id = ?", (new_id,)
                ).fetchone()[0]
                if book.profile_type == "PARAGRAPH_BOOK":
                    entries = conn.execute(
                        "SELECT COUNT(*) FROM paragraphs p JOIN pages g ON g.id = p.page_id "
                        "WHERE g.document_id = ?", (new_id,)
                    ).fetchone()[0]
                else:
                    entries = conn.execute(
                        "SELECT COUNT(*) FROM text_entries WHERE document_id = ?", (new_id,)
                    ).fetchone()[0]
                if entries == 0:
                    raise DownloadError("A indexação não encontrou nenhum texto no livro.")
        except Exception:
            with self.db_conn.get_connection() as conn:
                _delete_document_rows(conn, new_id)
                conn.commit()
            raise

        # Sucesso: troca. Tudo numa transação só.
        with self.db_conn.get_connection() as conn:
            for old_id in old_ids:
                _delete_document_rows(conn, old_id)
            conn.execute("UPDATE documents SET hash = ? WHERE id = ?", (file_hash, new_id))
            conn.commit()
        return pages, entries
