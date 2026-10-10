"""Widgets pequenos reutilizados pela janela principal."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit


class SelectAllOnClickLineEdit(QLineEdit):
    """QLineEdit que seleciona todo o conteudo quando o campo GANHA o foco
    por um clique do mouse.

    PEDIDO REAL do usuario: com uma busca anterior ainda digitada (ex.:
    paragrafo "1057"), um clique no campo deve selecionar tudo de uma vez,
    pra digitar o proximo numero direto por cima, sem apagar na mao.

    Detalhes que importam:
    - So o clique que TRAZ o foco seleciona tudo. Com o campo ja focado, os
      cliques seguintes posicionam o cursor normalmente -- senao seria
      impossivel corrigir um unico digito (1057 -> 1058) com o mouse.
    - O Qt entrega o FocusIn ANTES do MouseButtonPress. Por isso o FocusIn
      so marca um flag, e o selectAll() acontece DEPOIS do
      mousePressEvent padrao (que, se rodasse depois, reposicionaria o
      cursor e desfaria a selecao).
    - Foco por Tab ja seleciona tudo por padrao no Qt, e voltar pra janela
      (ActiveWindowFocusReason) nao deve mexer na selecao -- por isso o
      flag so e armado para MouseFocusReason.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._select_all_on_next_press = False

    def focusInEvent(self, event):
        self._select_all_on_next_press = event.reason() == Qt.MouseFocusReason
        super().focusInEvent(event)

    def mousePressEvent(self, event):
        should_select_all = self._select_all_on_next_press
        self._select_all_on_next_press = False
        super().mousePressEvent(event)
        if should_select_all:
            self.selectAll()
