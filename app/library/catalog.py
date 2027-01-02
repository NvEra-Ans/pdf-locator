"""Catálogo dos livros que o app baixa e importa sozinho.

Cada livro aponta para um arquivo PÚBLICO ("qualquer pessoa com o link") no
Google Drive do usuário. Decisões importantes:

- O usuário controla a versão: o PDF no Drive é o mesmo com o qual toda a
  indexação foi ajustada/testada. Não depende de o site carpa.com manter o
  mesmo endereço.
- Para publicar uma revisão nova do livro SEM mudar o link, o usuário
  substitui o arquivo no Drive usando "Gerenciar versões" (o ID não muda) e
  eu aumento `revision` aqui -- é isso que faz os apps já instalados baixarem
  o arquivo de novo. Sem aumentar `revision`, o app NÃO baixa de novo (não
  tem como saber que o arquivo mudou no Drive sem gastar rede a cada abertura).
- `profile_type` usa os mesmos valores de ProfileType (ver app.models).
"""

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class CatalogBook:
    catalog_id: str      # identificador estável (nunca mude depois de publicado)
    title: str           # nome mostrado na lista de documentos
    filename: str        # nome do arquivo salvo no computador
    profile_type: str    # "CITATIONS_BOOK" ou "PARAGRAPH_BOOK"
    drive_file_id: str   # ID do arquivo no Google Drive
    revision: int        # aumente para forçar novo download nos apps instalados


CATALOG: List[CatalogBook] = [
    CatalogBook(
        catalog_id="libro-de-citas",
        title="Libro de Citas",
        filename="Libro-de-Citas.pdf",
        profile_type="CITATIONS_BOOK",
        drive_file_id="1DM0Mo9ViYhRME9HfsLfHYZz76wBXzZjU",
        revision=1,
    ),
    # Livros do Tipo A (parágrafos numerados). Os títulos são os que aparecem
    # na capa de cada PDF. Testados em 01/01/2027: indexam sem erro, sem
    # lacuna de numeração (ver CHANGELOG da v2.8.2 na conversa).
    CatalogBook(
        catalog_id="las-siete-edades",
        title="Las Siete Edades de la Iglesia",
        filename="Las-Siete-Edades-de-la-Iglesia.pdf",
        profile_type="PARAGRAPH_BOOK",
        drive_file_id="1h8GjqGfLJ7hVx5FAnheCXaYZGQ_-JrP6",
        revision=1,
    ),
    CatalogBook(
        catalog_id="los-siete-sellos",
        title="La Revelación de Los Siete Sellos",
        filename="La-Revelacion-de-Los-Siete-Sellos.pdf",
        profile_type="PARAGRAPH_BOOK",
        drive_file_id="1bzOccNhMxtRW5LBgYz4ER6G_KrNmFxdY",
        revision=1,
    ),
    CatalogBook(
        catalog_id="revelacion-de-jesucristo",
        title="La Revelación de Jesucristo",
        filename="La-Revelacion-de-Jesucristo.pdf",
        profile_type="PARAGRAPH_BOOK",
        drive_file_id="1ZncubecWovVdBfjGwTWlqsFgmV0BaNJN",
        revision=1,
    ),
]


def drive_download_url(file_id: str) -> str:
    """Endereço de download direto de um arquivo público do Drive.

    Testado com o Libro de Citas: responde 200 com o PDF direto (sem página
    intermediária) quando o arquivo é pequeno. Arquivos grandes (> ~25 MB)
    passam por uma página de confirmação do Google e NÃO funcionam por aqui --
    o validador de PDF (downloader.py) pega esse caso e falha com mensagem clara.
    """
    return f"https://drive.usercontent.google.com/download?id={file_id}&export=download"
