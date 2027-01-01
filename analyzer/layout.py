"""
Reordenação de blocos de texto em ordem de leitura real (coluna a coluna).

Problema que este módulo resolve
---------------------------------
O PyMuPDF (fitz) devolve os blocos de uma página em `page.get_text("dict")["blocks"]`
aproximadamente na ordem em que aparecem no content stream do PDF — o que, na prática,
para layouts de 2 colunas, costuma intercalar blocos da coluna esquerda e da coluna
direita conforme a posição vertical (y) de cada um, e não "primeiro toda a coluna
esquerda, depois toda a coluna direita".

Isso quebra a extração de parágrafos/extratos que continuam de uma coluna para a
outra: o indexador processa os blocos na ordem errada, encontra um número de novo
extrato que na verdade pertence à coluna direita mas está na mesma altura do fim do
texto da coluna esquerda, e corta o texto anterior prematuramente.

A solução: detectar se a página tem um "gutter" (vão central sem nenhum bloco de
texto do corpo cruzando) e, se houver, particionar os blocos em coluna esquerda e
coluna direita, ordenar cada coluna por posição vertical (topo -> base) e concatenar
esquerda + direita. Documentos de coluna única continuam funcionando normalmente
(fallback: ordenação simples por y).
"""

from typing import List, Dict, Any

from analyzer.pattern_detector import PatternDetector


def _block_text(block: Dict[str, Any]) -> str:
    text = ""
    for line in block.get("lines", []):
        text += "".join(s.get("text", "") for s in line.get("spans", [])) + " "
    return text.strip()


def _is_header_footer_by_content(block: Dict[str, Any], page_width: float, page_height: float) -> bool:
    """True só se TODAS as linhas do bloco são reconhecidas, pelo CONTEÚDO, como
    cabeçalho/rodapé do livro (número de página, marcador "7-A"/"1-B", título
    repetido como "WILLIAM MARRION BRANHAM" ou linha toda em maiúsculas).

    Mesma filosofia já documentada em PatternDetector ("reconhecer cabeçalho/
    rodapé pelo CONTEÚDO da linha, não pela posição"). A zona de posição sozinha
    não basta: as linhas de atribuição de uma citação (título em negrito +
    "Cidade, Est., data"), quando caem no topo ou no pé de uma coluna, têm
    a mesma posição e largura de um cabeçalho/rodapé de verdade.
    """
    bbox = block.get("bbox", [0, 0, 0, 0])
    found_any = False
    for line in block.get("lines", []):
        line_text = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
        if not line_text:
            continue
        found_any = True
        res = PatternDetector.analyze_text_span(line_text, bbox, page_width, page_height)
        if not res["is_header_or_footer"]:
            return False
    return found_any


def order_blocks_reading_order(
    blocks: List[Dict[str, Any]],
    page_width: float,
    page_height: float,
    header_zone: float = 0.12,
    footer_zone: float = 0.88,
) -> List[Dict[str, Any]]:
    """Recebe os blocos de texto (type == 0) de uma página e devolve a mesma lista,
    reordenada na ordem de leitura correta: cabeçalho (se houver) -> corpo (coluna
    esquerda inteira, depois coluna direita inteira, cada uma topo->base) -> rodapé.

    Blocos vazios ou que não são de texto (imagens, type != 0) são ignorados.
    """
    text_blocks = [b for b in blocks if b.get("type") == 0 and _block_text(b)]
    if not text_blocks:
        return []

    # Largura máxima pra um bloco ainda contar como "estreito" (selo de
    # cabeçalho/rodapé: número de página, título corrente, citação curta) --
    # acima disso, mesmo estando na faixa de Y do cabeçalho/rodapé, o bloco é
    # largo demais pra ser um desses e precisa ser tratado como corpo.
    #
    # BUG real encontrado com dado do usuario (livro "Libro de Citas", pagina
    # impressa "8"): o ULTIMO extrato da coluna esquerda ("64 - ...") termina
    # bem perto da margem inferior da pagina (top_y = 698.5 de uma altura de
    # 792 = 88.1%), passando raspando o limiar antigo de rodape (88%). Sendo
    # classificado como "rodape" em vez de "corpo", esse bloco -- que tem a
    # largura INTEIRA de uma coluna normal (256pt, identica a qualquer outro
    # paragrafo da mesma coluna) -- era arrancado da coluna esquerda e jogado
    # pro final da pagina (ordenado so por Y junto com o numero de pagina e a
    # citacao de rodape de verdade), depois de TODA a coluna direita. Isso
    # fazia dois estragos ao mesmo tempo: (1) o extrato 64 era indexado fora
    # de ordem (depois dos extratos 65-69 da coluna direita); e (2), pior, o
    # fragmento orfao que sobra no topo da coluna direita (continuacao de um
    # extrato anterior cortado na pagina de tras) ficava colado no final do
    # extrato 63 (o ultimo que continuava "aberto" quando esse fragmento era
    # processado), em vez de nunca chegar a essa posicao.
    # Confirmado contra o PDF real do usuario (extratos 63 e 64, pagina
    # impressa 8): um numero de pagina solto tem ~5pt de largura e uma
    # citacao de rodape tem ~120pt -- um paragrafo de corpo real nessa mesma
    # pagina tem ~256pt, quase a largura inteira da coluna. O limiar abaixo
    # (35% da largura da pagina = ~214pt num layout de 612pt) separa
    # claramente os dois casos reais confirmados.
    max_header_footer_width = page_width * 0.35

    # SEGUNDO BUG real da mesma família (relatado pelo usuário, v2.7.6): largura
    # e posição ainda não bastam. No "Libro de Citas" a linha de atribuição de
    # um extrato (título em negrito + "Jeffersonville, Ind., 11-8-59") é um
    # bloco ESTREITO (~116-150pt) e, quando o extrato é o último (ou o
    # primeiro) da coluna, cai dentro da faixa de 88% (ou 12%) da página --
    # mesma posição e largura de um rodapé/cabeçalho de verdade. Resultado:
    #   - extrato 239 (pág. 28): o local/data caía no "rodapé" e era processado
    #     DEPOIS da coluna direita inteira; o título ficava colado no corpo do
    #     239 e a linha de atribuição "roubava" uma linha do extrato 240;
    #   - extrato 316 (pág. 38->39): o título "Guardia, qué de la noche" caía no
    #     "cabeçalho" e era processado ANTES do resto do fragmento que continua
    #     na página seguinte; aí o fim do texto ("que acontecer.") acabava
    #     tomado como se fosse o título da citação.
    # Correção: só conta como cabeçalho/rodapé o que o CONTEÚDO reconhece como
    # tal (ver _is_header_footer_by_content). Tudo o mais, mesmo em cima da
    # faixa, é corpo e segue a ordem normal das colunas.

    header, footer, body = [], [], []
    for b in text_blocks:
        bbox = b.get("bbox", [0, 0, 0, 0])
        top_y, bottom_y = bbox[1], bbox[3]
        block_width = bbox[2] - bbox[0]
        is_narrow_enough = block_width <= max_header_footer_width
        in_header_zone = bottom_y <= page_height * header_zone
        in_footer_zone = top_y >= page_height * footer_zone
        # Só "vira" cabeçalho/rodapé quem está na faixa de posição, é estreito
        # E é reconhecido pelo conteúdo como tal (ver comentário abaixo).
        is_margin_element = (
            (in_header_zone or in_footer_zone)
            and is_narrow_enough
            and _is_header_footer_by_content(b, page_width, page_height)
        )
        if is_margin_element and in_header_zone:
            b["_column"] = "header"
            header.append(b)
        elif is_margin_element:
            b["_column"] = "footer"
            footer.append(b)
        else:
            body.append(b)

    header.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    footer.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    # Marca cada bloco do corpo com qual coluna ele pertence ("left"/"right",
    # ou "single" quando a página não foi reconhecida como 2 colunas de
    # verdade -- ver _order_body_by_columns). Quem consome o resultado desta
    # função (ex.: CitationsIndexer) usa essa marca pra manter um extrato
    # "aberto" POR COLUNA em vez de um único extrato ativo global -- ver
    # docstring de CitationsIndexer.index_document sobre o bug real que isso
    # corrige (texto que continua da coluna direita de uma página pra coluna
    # direita da página SEGUINTE, pulando por cima dos extratos novos que
    # começam na coluna esquerda no meio do caminho).
    body_ordered = _order_body_by_columns(body, page_width, page_height)

    return header + body_ordered + footer


def _side_is_a_real_column(blocks: List[Dict[str, Any]], page_height: float) -> bool:
    """Decide se um lado (esquerda ou direita) tem conteúdo suficiente pra ser
    considerado uma coluna de verdade.

    BUG real encontrado com dado do usuario: a regra antiga exigia PELO MENOS
    2 blocos de cada lado pra tratar a pagina como "2 colunas". Isso parte do
    pressuposto de que uma coluna inteira sempre vem fatiada em varios blocos
    pelo PyMuPDF -- mas isso NAO e garantido. No extrato real 87 da Parte B
    (pagina impressa "10-B"), a coluna direita inteira (59 linhas, do topo ate
    quase o rodape da pagina) saiu do PyMuPDF como UM UNICO bloco, porque o
    paragrafo nao tinha nenhuma quebra interna. Com a regra antiga, "right >= 2"
    dava False, a pagina inteira caia no fallback de ordenar so por Y (coluna
    unica), e esse bloco gigante -- que comeca no TOPO da pagina -- ficava
    ordenado ANTES de todo o texto da coluna esquerda, inclusive antes do "87 -"
    que abre o extrato. Resultado: o paragrafo inteiro da coluna direita era
    processado antes do extrato 87 existir e ia parar dentro da entrada
    ANTERIOR (a que estava ativa naquele ponto) -- sumindo por completo do
    extrato 87-B na busca.
    Corrigido aceitando um lado com um UNICO bloco como coluna valida, desde
    que esse bloco seja "alto" o bastante (>= 25% da altura da pagina) pra ser,
    de fato, uma coluna inteira -- e nao um bloco pequeno perdido do lado
    errado (que e exatamente o caso que a regra de 2+ blocos queria evitar).
    RISCO CONHECIDO (nao verificado): esse limiar de 25% e uma estimativa
    baseada só neste caso real confirmado; não tenho como garantir que ele
    cobre todo layout possível do livro sem rodar contra o livro inteiro.
    """
    if len(blocks) >= 2:
        return True
    if len(blocks) == 1:
        block_height = blocks[0]["bbox"][3] - blocks[0]["bbox"][1]
        return block_height >= page_height * 0.25
    return False


def _order_body_by_columns(
    body: List[Dict[str, Any]], page_width: float, page_height: float
) -> List[Dict[str, Any]]:
    if len(body) <= 1:
        return body

    mid = page_width / 2.0
    tolerance = page_width * 0.06  # margem de tolerância ao redor do centro da página

    left, right, ambiguous = [], [], []
    for b in body:
        x0, x1 = b["bbox"][0], b["bbox"][2]
        if x1 <= mid + tolerance:
            left.append(b)
        elif x0 >= mid - tolerance:
            right.append(b)
        else:
            ambiguous.append(b)  # bloco que cruza o centro da página (largura total)

    # Só tratamos como "2 colunas" se as duas colunas tiverem conteúdo real e os
    # blocos ambíguos (que cruzam o meio) não forem a maioria — senão é mais seguro
    # assumir coluna única e não arriscar reordenar errado.
    total = len(body)
    is_two_column = (
        _side_is_a_real_column(left, page_height)
        and _side_is_a_real_column(right, page_height)
        and len(ambiguous) < total * 0.4
    )

    if not is_two_column:
        # Fallback: coluna única, ordena por posição vertical (comportamento original)
        ordered = sorted(body, key=lambda b: (b["bbox"][1], b["bbox"][0]))
        for b in ordered:
            b["_column"] = "single"
        return ordered

    # Blocos ambíguos (largura total) são atribuídos à coluna mais próxima pelo centro
    for b in ambiguous:
        center_x = (b["bbox"][0] + b["bbox"][2]) / 2.0
        (left if center_x < mid else right).append(b)

    for b in left:
        b["_column"] = "left"
    for b in right:
        b["_column"] = "right"

    left.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    right.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))

    return left + right
