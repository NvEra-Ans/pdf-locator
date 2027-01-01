"""
Bug real reportado pelo usuario (v2.7.6), livro "Libro de Citas":

1) Extrato 239 (pagina impressa 28): o titulo "Poseyendo las puertas del
   enemigo" ficava colado no final do texto do extrato, sem titulo/local/data.
2) Extrato 316 (pagina 38, continua na 39): faltava o final ("que acontecer.")
   e o texto mostrava "Guardia, qué de la noche" no meio da frase.

Causa unica: a linha de atribuicao de um extrato (titulo em negrito +
"Cidade, Est., data") e um bloco ESTREITO. Quando o extrato e o ultimo (ou o
primeiro) da coluna, esse bloco cai na faixa de 88% (ou 12%) da pagina e era
tratado como rodape (ou cabecalho) so por posicao+largura -- e por isso
processado FORA de ordem (depois da coluna direita inteira, ou antes do resto
do fragmento da coluna). Correcao: so e cabecalho/rodape o que o CONTEUDO
reconhece como tal.

As bboxes abaixo sao as reais, extraidas do PDF do usuario com PyMuPDF.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tempfile

import fitz

from analyzer.layout import order_blocks_reading_order
from app.database.connection import DatabaseConnection
from app.database.schema import DatabaseSchemaManager
from app.indexing.citations_indexer import CitationsIndexer

W, H = 612.0, 792.0


def _block(x0, y0, x1, y1, *lines):
    return {
        "type": 0,
        "bbox": [x0, y0, x1, y1],
        "lines": [{"spans": [{"text": t}]} for t in lines],
    }


def _texts(ordered):
    return ["".join(s["text"] for l in b["lines"] for s in l["spans"]) for b in ordered]


# ---------------------------------------------------------------- layout

def test_location_block_at_column_bottom_is_not_footer_extrato_239():
    # Pagina impressa 28 (coluna direita, parte de baixo) -- bboxes reais.
    raw = [
        _block(302.0, 751.0, 310.0, 764.0, "28"),
        _block(315.0, 607.4, 571.4, 693.0, "239 - “Mi ministerio ... viene en camino.” "),
        _block(418.6, 686.9, 568.8, 704.2, "Poseyendo las puertas del enemigo"),
        _block(455.2, 698.5, 571.4, 715.8, "Jeffersonville, Ind., 11-8-59 "),
        _block(315.0, 721.3, 571.3, 750.0, "240 - “Yo creo que la Iglesia del Dios Viviente va a ver "),
    ]
    ordered = order_blocks_reading_order(raw, W, H)
    t = _texts(ordered)
    i239 = next(i for i, x in enumerate(t) if x.startswith("239 -"))
    ititle = next(i for i, x in enumerate(t) if x.startswith("Poseyendo"))
    iloc = next(i for i, x in enumerate(t) if x.startswith("Jeffersonville"))
    i240 = next(i for i, x in enumerate(t) if x.startswith("240 -"))
    assert i239 < ititle < iloc < i240, (
        f"BUG: a atribuicao do extrato 239 saiu de ordem: {t}"
    )
    assert t[-1] == "28", "o numero de pagina continua sendo o rodape"


def test_title_block_at_column_top_is_not_header_extrato_316():
    # Pagina impressa 39 (coluna esquerda, topo) -- bboxes reais.
    raw = [
        _block(302.0, 751.0, 310.0, 764.0, "39"),
        _block(43.2, 29.3, 224.0, 48.0, "CITAS DEL MENSAJE DEL PROFETA"),
        _block(43.2, 49.0, 300.0, 77.0,
               "vez: si ellos vienen con la actitud correcta y creen, ello tiene ",
               "que acontecer.” "),
        _block(188.0, 71.0, 300.0, 89.0, "Guardia, qué de la noche "),
        _block(195.0, 83.0, 300.0, 100.0, "Laheport, Calif., 7-22-60 "),
        _block(43.2, 128.0, 300.0, 488.0, "317 - “Pobre, enfermo, mundo lisiado. "),
    ]
    ordered = order_blocks_reading_order(raw, W, H)
    t = _texts(ordered)
    assert t[0].startswith("CITAS DEL MENSAJE"), "cabecalho de verdade continua primeiro"
    assert t[-1] == "39"
    i_frag = next(i for i, x in enumerate(t) if x.startswith("vez:"))
    ititle = next(i for i, x in enumerate(t) if x.startswith("Guardia"))
    iloc = next(i for i, x in enumerate(t) if x.startswith("Laheport"))
    i317 = next(i for i, x in enumerate(t) if x.startswith("317 -"))
    assert i_frag < ititle < iloc < i317, f"BUG: ordem errada na pagina 39: {t}"


# -------------------------------------------------------- indexador (ponta a ponta)

def _make_pdf(path, pages):
    """pages: lista de listas de (x, y_topo, texto). Cada item vira 1 linha."""
    doc = fitz.open()
    for items in pages:
        page = doc.new_page(width=W, height=H)
        for x, y, text in items:
            page.insert_text((x, y + 9.0), text, fontsize=10.2, fontname="helv")
    doc.save(path)
    doc.close()


def _index(pdf_path):
    tmp = tempfile.mkdtemp()
    db = DatabaseConnection(os.path.join(tmp, "t.db"))
    DatabaseSchemaManager(db).initialize_database()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO documents (filename, filepath, title, hash, profile_type) VALUES (?,?,?,?,?)",
            ("c.pdf", pdf_path, "Citas", "h", "CITATIONS_BOOK"),
        )
        doc_id = cur.lastrowid
        conn.commit()
    CitationsIndexer(db).index_document(doc_id, pdf_path)
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT entry_number, full_text, source_title, location, date_str FROM text_entries ORDER BY id"
        ).fetchall()
    return {r[0]: r[1:] for r in rows}


def test_indexer_extrato_239_keeps_title_out_of_body_and_240_intact():
    tmp = tempfile.mkdtemp()
    pdf = os.path.join(tmp, "p.pdf")
    _make_pdf(pdf, [[
        (315, 607.4, "239 - 'Mi ministerio de este discernimiento y etc. pronto"),
        (315, 618.8, "terminara ahora. Habra algo mucho mejor que viene en camino.'"),
        (419, 689.0, "Poseyendo las puertas del enemigo"),
        (455, 700.8, "Jeffersonville, Ind., 11-8-59"),
        (315, 723.5, "240 - 'Yo creo que la Iglesia del Dios Viviente va a ver"),
        (315, 734.9, "una cosa mas grande que esta. Se esta preparando para entrar a"),
    ]])
    # Pre-condicao: o bloco do local/data esta mesmo na faixa de rodape (senao
    # o teste nao reproduz o bug).
    page = fitz.open(pdf)[0]
    loc = [b for b in page.get_text("dict")["blocks"]
           if b.get("type") == 0 and "Jeffersonville" in b["lines"][0]["spans"][0]["text"]][0]
    assert loc["bbox"][1] >= H * 0.88, "cenario do teste nao cai na faixa de rodape"

    entries = _index(pdf)
    text239, title239, loc239, date239 = entries["239"]
    assert text239.endswith("viene en camino.'"), text239
    assert "Poseyendo" not in text239
    assert title239 == "Poseyendo las puertas del enemigo"
    assert loc239 == "Jeffersonville, Ind." and date239 == "11-8-59"
    # O 240 nao pode perder a linha "una cosa mas grande..." (antes a atribuicao
    # do 239 "roubava" a ultima linha do extrato que estava ativo).
    assert "una cosa mas grande que esta" in entries["240"][0]


def test_indexer_extrato_316_fragment_on_next_page_keeps_ending():
    tmp = tempfile.mkdtemp()
    pdf = os.path.join(tmp, "p.pdf")
    # O fragmento do topo da pagina 2 tem que ser LARGO (como no PDF real:
    # ~257pt, 2 linhas) pra ser corpo; o titulo logo abaixo e estreito e cai na
    # faixa de cabecalho -- exatamente o cenario do bug.
    _make_pdf(pdf, [
        [(315, 699.0, "316 - 'Un poquito mas adelante, si tengo la oportunidad,"),
         (315, 710.4, "deseo decirles lo que acontecio solo recientemente. Y entonces"),
         (315, 721.8, "lo pone derecho atras en la mano de la gente otra")],
        [(43, 49.0, "vez: si ellos vienen con la actitud correcta y creen, ello"),
         (43, 60.4, "tiene que acontecer.'"),
         (188, 71.0, "Guardia, que de la noche"),
         (195, 83.0, "Laheport, Calif., 7-22-60"),
         (43, 128.0, "317 - 'Pobre, enfermo, mundo lisiado.")],
    ])
    page2 = fitz.open(pdf)[1]
    blocks = [b for b in page2.get_text("dict")["blocks"] if b.get("type") == 0]
    frag = next(b for b in blocks if b["lines"][0]["spans"][0]["text"].startswith("vez:"))
    title = next(b for b in blocks if "Guardia" in b["lines"][0]["spans"][0]["text"])
    assert frag["bbox"][2] - frag["bbox"][0] > W * 0.35, "fragmento deveria ser largo (corpo)"
    assert title["bbox"][3] <= H * 0.12, "cenario do teste nao cai na faixa de cabecalho"

    entries = _index(pdf)
    text316, title316, loc316, date316 = entries["316"]
    assert text316.endswith("ello tiene que acontecer.'"), text316
    assert "Guardia" not in text316
    assert title316 == "Guardia, que de la noche"
    assert loc316 == "Laheport, Calif." and date316 == "7-22-60"
    assert entries["317"][0].startswith("317 -")
