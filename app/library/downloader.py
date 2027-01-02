"""Download de PDF com validação. Nunca deixa um arquivo ruim no lugar do bom:
baixa para um arquivo temporário, valida e só então troca (os.replace)."""

import os
import urllib.request
import urllib.error
from typing import Callable, Optional

import fitz  # PyMuPDF

REQUEST_TIMEOUT = 30          # segundos, por leitura de rede
MIN_PDF_BYTES = 50 * 1024     # abaixo disso não é um livro (provável página de erro)
USER_AGENT = "LocalizadorDeCitacoes"


class DownloadError(Exception):
    """Falha de download/validação com mensagem já pronta para o usuário."""


def validate_pdf(path: str) -> int:
    """Confere que `path` é mesmo um PDF legível e devolve o nº de páginas."""
    size = os.path.getsize(path)
    if size < MIN_PDF_BYTES:
        raise DownloadError(
            f"O arquivo baixado é pequeno demais ({size} bytes) para ser o livro "
            "(o link pode ter mudado ou exigir login)."
        )
    with open(path, "rb") as fh:
        head = fh.read(5)
    if head != b"%PDF-":
        raise DownloadError(
            "O arquivo baixado não é um PDF (o Google pode ter devolvido uma página "
            "de aviso ou de login em vez do livro)."
        )
    try:
        with fitz.open(path) as doc:
            pages = doc.page_count
    except Exception as exc:
        raise DownloadError(f"O PDF baixado está corrompido ou incompleto: {exc}")
    if pages < 1:
        raise DownloadError("O PDF baixado não tem nenhuma página.")
    return pages


def download_pdf(
    url: str,
    dest_path: str,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Baixa `url` para `dest_path` (troca atômica). Devolve o nº de páginas.

    `progress_cb(bytes_baixados, bytes_totais)` -- total é 0 se desconhecido.
    Lança DownloadError com mensagem amigável em qualquer falha."""
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp_path = dest_path + ".part"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            with open(tmp_path, "wb") as out:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        progress_cb(done, total)
        pages = validate_pdf(tmp_path)
        os.replace(tmp_path, dest_path)
        return pages
    except DownloadError:
        raise
    except urllib.error.HTTPError as exc:
        raise DownloadError(f"O servidor recusou o download (erro {exc.code}).")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DownloadError(f"Sem conexão com a internet ou servidor fora do ar ({exc}).")
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
