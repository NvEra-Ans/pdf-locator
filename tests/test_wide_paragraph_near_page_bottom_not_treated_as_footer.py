"""
Reproducao do bug real reportado pelo usuario: no livro "Libro de Citas",
na pagina impressa "8", o extrato 64 (coluna esquerda, ultimo extrato da
pagina) termina colado na margem inferior -- seu bloco comeca em
top_y=698.5 de uma altura de pagina de 792pt (88.1%), passando raspando o
limiar antigo de "zona de rodape" (88%).

Isso fazia esse bloco -- que tem a largura INTEIRA de uma coluna normal
(256pt, igual a qualquer outro paragrafo da mesma coluna), nada a ver com
um numero de pagina solto (~5pt) ou uma citacao de rodape (~120pt) -- ser
arrancado da coluna esquerda e jogado pro final da pagina, depois de TODA
a coluna direita. Resultado real observado no app: o extrato 64 era
indexado fora de ordem, e o fragmento orfao do topo da coluna direita
(continuacao de um extrato anterior cortado na pagina anterior) ficava
colado erroneamente no final do extrato 63 (o ultimo ainda "aberto" no
momento em que esse fragmento era processado), em vez de nunca chegar la.

As coordenadas usadas aqui sao as bboxes reais extraidas do PDF do
usuario (Libro-de-Citas_removed.pdf, pagina de indice 13 / pagina impressa
"8") via PyMuPDF -- nao sao inventadas.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analyzer.layout import order_blocks_reading_order


def _block(x0, y0, x1, y1, text):
    return {
        "type": 0,
        "bbox": [x0, y0, x1, y1],
        "lines": [{"spans": [{"text": text}]}],
    }


def _make_real_page_blocks():
    page_width, page_height = 612.0, 792.0

    header = _block(406.2, 29.3, 568.8, 48.0, "WILLIAM MARRION BRANHAM")

    left_blocks = [
        _block(43.2, 48.7, 299.6, 145.8, "que eso en un tiempo fue hecho..."),
        _block(149.4, 139.7, 299.5, 157.0, "Palabra encarnada y viaje a India"),
        _block(183.0, 151.3, 299.6, 168.7, "Jeffersonville, Ind., 10-3-54"),
        _block(43.2, 185.5, 299.6, 351.0, "61 - “No quiero tener de ministrar...”"),
        _block(149.4, 344.9, 299.6, 362.2, "Palabra encarnada y viaje a India"),
        _block(183.0, 356.5, 299.6, 373.8, "Jeffersonville, Ind., 10-3-54"),
        _block(43.2, 379.3, 299.6, 487.8, "62 - “Yo creo que esta en su camino...”"),
        _block(149.4, 481.7, 299.6, 499.0, "Palabra encarnada y viaje a India"),
        _block(183.0, 493.3, 299.6, 510.6, "Jeffersonville, Ind., 10-3-54"),
        _block(43.2, 527.5, 299.6, 670.2, "63 - “He estado estudiando historia...creeran.”"),
        _block(183.0, 664.0, 299.6, 693.0, "Año del Jubileo Jeffersonville, Ind., 10-3-54"),
        # Bloco real do bug: ultimo extrato da coluna esquerda, cortado pela
        # margem -- top_y=698.5, largura de coluna inteira (256pt).
        _block(43.2, 698.5, 299.6, 750.0, "64 - “Si sabe usted cual es la verdad...quiere"),
    ]

    # Fragmento orfao no topo da coluna direita (continuacao do extrato
    # anterior, cortado na pagina de tras) seguido da citacao e do extrato 65.
    right_blocks = [
        _block(315.0, 48.7, 571.4, 123.0, "detener las cosas que usted quiere detener..."),
        _block(449.7, 116.9, 571.4, 145.8, "Pecado Imperdonable Jeffersonville, Ind., 10-24-54"),
        _block(315.0, 162.7, 571.4, 214.2, "65 - “Y si Dios ha honrado Su Palabra...”"),
    ]

    footer = _block(303.8, 751.0, 308.2, 763.8, "8")

    raw_blocks = [header, footer] + right_blocks + left_blocks
    return raw_blocks, page_width, page_height


def test_paragraph_block_near_bottom_margin_stays_in_left_column():
    raw_blocks, page_width, page_height = _make_real_page_blocks()

    ordered = order_blocks_reading_order(raw_blocks, page_width, page_height)
    texts_in_order = [
        "".join(s["text"] for line in b["lines"] for s in line["spans"])
        for b in ordered
    ]

    idx_64 = next(i for i, t in enumerate(texts_in_order) if t.startswith("64 -"))
    idx_63 = next(i for i, t in enumerate(texts_in_order) if t.startswith("63 -"))
    idx_65 = next(i for i, t in enumerate(texts_in_order) if t.startswith("65 -"))
    idx_orphan = next(i for i, t in enumerate(texts_in_order) if t.startswith("detener"))

    # 64 precisa vir logo depois de 63 (mesma coluna esquerda) e ANTES de
    # toda a coluna direita -- nunca depois do extrato 65, senao e o mesmo
    # bug real (extrato fora de ordem, fragmento orfao vazando pro 63).
    assert idx_63 < idx_64 < idx_orphan < idx_65, (
        f"BUG: ordem obtida foi 63={idx_63}, 64={idx_64}, orfao={idx_orphan}, "
        f"65={idx_65} -- o extrato 64 (bloco largo perto da margem inferior) "
        "deveria ficar na coluna esquerda, antes de qualquer bloco da coluna "
        "direita, nao ser tratado como rodape."
    )


def test_real_footer_elements_still_excluded_from_body():
    raw_blocks, page_width, page_height = _make_real_page_blocks()
    ordered = order_blocks_reading_order(raw_blocks, page_width, page_height)
    texts_in_order = [
        "".join(s["text"] for line in b["lines"] for s in line["spans"])
        for b in ordered
    ]
    # O numero de pagina solto ("8", bloco estreito de ~5pt) continua sendo
    # reconhecido como rodape e vai pro final da lista.
    assert texts_in_order[-1] == "8"


if __name__ == "__main__":
    test_paragraph_block_near_bottom_margin_stays_in_left_column()
    test_real_footer_elements_still_excluded_from_body()
    print("OK: paragrafo largo perto da margem inferior nao e mais tratado como rodape.")
