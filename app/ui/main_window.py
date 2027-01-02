import sys
import os
import html
import hashlib
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QComboBox, QTextEdit,
    QCheckBox, QFileDialog, QMessageBox, QHeaderView, QSplitter, QInputDialog,
    QApplication, QProgressBar
)
from PySide6.QtCore import Qt, QObject, QThread, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap, QFont, QKeySequence, QShortcut

from app.database.connection import DatabaseConnection
from app.search.engine import SearchEngine
from app.models.document import ProfileType, DocumentIndexProfile
from app.indexing.paragraph_indexer import ParagraphIndexer
from app.indexing.citations_indexer import CitationsIndexer
from app.version import APP_NAME, APP_NAME_SHORT, APP_VERSION
from app.ui.theme import ThemeManager
from app.ui.mirror_window import MirrorWindow
from app.ui.history_window import HistoryWindow
from app.ui.widgets import SelectAllOnClickLineEdit
from app.library.sync import LibrarySync, DOWNLOADED, REINDEXED, ERROR as SYNC_ERROR
from app.library.worker import LibrarySyncWorker
from app.paths import get_books_dir
from app.version import APP_VERSION
from app.search.history import SearchHistoryManager
from app.paths import get_db_path

ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


class _SearchWorker(QObject):
    """Roda SearchEngine.search() numa QThread separada, para que uma busca
    lenta (ex.: fuzzy sobre um documento grande) nunca trave a janela do
    aplicativo inteira — a UI continua respondendo enquanto o resultado
    não chega."""

    finished = Signal(list)
    failed = Signal(str)

    def __init__(self, search_engine: SearchEngine, kwargs: dict):
        super().__init__()
        self.search_engine = search_engine
        self.kwargs = kwargs

    def run(self):
        try:
            results = self.search_engine.search(**self.kwargs)
            self.finished.emit(results)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    """Janela Principal do Aplicativo Desktop Localizador Inteligente."""

    def __init__(self, db_conn: DatabaseConnection = None):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME_SHORT} — v{APP_VERSION}")
        self.resize(1200, 800)

        icon_path = os.path.join(ASSETS_DIR, "icon.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.theme = ThemeManager()

        # Se nenhuma conexão for passada (ex.: uso direto fora de app/main.py),
        # cria uma usando o mesmo caminho "seguro para escrita" (get_db_path).
        self.db_conn = db_conn if db_conn is not None else DatabaseConnection(get_db_path())
        self.search_engine = SearchEngine(self.db_conn)
        self.search_history = SearchHistoryManager(self.db_conn)

        self.mirror_window = None
        self.history_window = None

        self._init_ui()
        self._apply_theme()
        self._load_documents()

    # ------------------------------------------------------------------ UI

    def _init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(self._build_header())

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 16, 16, 16)
        body_layout.setSpacing(12)

        body_layout.addLayout(self._build_document_row())
        body_layout.addLayout(self._build_search_row())
        body_layout.addLayout(self._build_text_row())
        body_layout.addWidget(self._build_results_splitter(), stretch=1)

        main_layout.addWidget(body, stretch=1)

        self.current_results = []
        self._last_edited_field = None
        self._search_had_page_and_number_filters = False
        self._search_is_fallback_retry = False
        # Ligado por "Novo" (_new_search) quando ha uma busca rodando em
        # segundo plano: o resultado dela chega depois que a tela ja foi
        # limpa e nao deve repovoar a tabela, nem entrar no Historico.
        self._search_cancelled = False

    def _set_last_edited_field(self, field_name: str):
        self._last_edited_field = field_name

    def _build_header(self):
        header = QWidget()
        header.setObjectName("HeaderBar")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(16, 10, 16, 10)

        logo_path = os.path.join(ASSETS_DIR, "logo.png")
        logo_label = QLabel()
        # BUG real reportado pelo usuário (print de tela): sem objectName, este
        # QLabel só casa com a regra genérica "QWidget" do tema (fundo cinza
        # #F5F6F8), não com o branco do #HeaderBar -- resultado: uma caixinha
        # cinza visível ao redor da logo, destoando do resto do cabeçalho.
        # Fundo transparente local resolve, sem precisar duplicar regra no
        # tema claro E escuro.
        logo_label.setStyleSheet("background: transparent;")
        if os.path.exists(logo_path):
            pix = QPixmap(logo_path).scaledToHeight(40, Qt.SmoothTransformation)
            logo_label.setPixmap(pix)
        layout.addWidget(logo_label)

        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title = QLabel(APP_NAME_SHORT)
        title.setObjectName("AppTitleLabel")
        # PEDIDO REAL do usuário: remover o nome da organização dessa área do
        # cabeçalho, deixando só a versão.
        version = QLabel(f"v{APP_VERSION}")
        version.setObjectName("AppVersionLabel")
        title_box.addWidget(title)
        title_box.addWidget(version)
        layout.addLayout(title_box)

        layout.addStretch(1)

        # PEDIDO REAL do usuário: tela separada pra espelhar o resultado da
        # busca no segundo monitor, usada durante tradução simultânea --
        # o tradutor tem o texto na frente dele sem precisar buscar.
        self.btn_mirror = QPushButton("🖥️ Tela de Leitura")
        self.btn_mirror.setToolTip("Abre uma janela separada com o texto encontrado, pra levar pro segundo monitor")
        self.btn_mirror.clicked.connect(self._toggle_mirror_window)
        layout.addWidget(self.btn_mirror)

        # PEDIDO REAL do usuário: registro cronológico das buscas feitas
        # (e do que foi encontrado), exportável pra um .txt (Bloco de
        # Notas) -- útil como log de quais páginas/extratos foram usados
        # numa tradução, por exemplo.
        self.btn_history = QPushButton("🕘 Histórico")
        self.btn_history.setToolTip("Mostra o histórico de pesquisas feitas, com opção de exportar ou limpar")
        self.btn_history.clicked.connect(self._show_history_window)
        layout.addWidget(self.btn_history)

        self.btn_theme = QPushButton("🌙 Modo Escuro")
        self.btn_theme.setObjectName("ThemeToggle")
        self.btn_theme.clicked.connect(self._toggle_theme)
        layout.addWidget(self.btn_theme)

        self.btn_about = QPushButton("Sobre")
        self.btn_about.clicked.connect(self._show_about)
        layout.addWidget(self.btn_about)

        return header

    def _build_document_row(self):
        doc_box = QHBoxLayout()
        doc_box.addWidget(QLabel("Documento:"))
        self.combo_docs = QComboBox()
        self.combo_docs.currentIndexChanged.connect(self._on_document_changed)
        doc_box.addWidget(self.combo_docs, stretch=2)

        self.btn_import = QPushButton("Importar PDF...")
        self.btn_import.clicked.connect(self._import_pdf)
        doc_box.addWidget(self.btn_import)

        # Baixa/atualiza os livros do catálogo (app/library). Roda sozinho ao
        # abrir o app; o botão serve para tentar de novo (ex.: estava sem internet).
        self.btn_sync_library = QPushButton("Atualizar livros")
        self.btn_sync_library.setToolTip("Baixa e importa os livros do catálogo, se ainda não estiverem atualizados")
        self.btn_sync_library.clicked.connect(lambda: self.start_library_sync(manual=True))
        doc_box.addWidget(self.btn_sync_library)

        self.btn_delete_doc = QPushButton("Excluir Documento")
        self.btn_delete_doc.clicked.connect(self._delete_document)
        doc_box.addWidget(self.btn_delete_doc)
        return doc_box

    def _build_search_row(self):
        search_box = QHBoxLayout()

        self.lbl_page = QLabel("Página:")
        self.txt_page = SelectAllOnClickLineEdit()
        self.txt_page.setPlaceholderText("ex: 14A")
        self.txt_page.returnPressed.connect(self._perform_search)
        # PEDIDO REAL do usuário: se ele digita uma página, pesquisa, e
        # depois digita um parágrafo/extrato SEM apagar a página antiga,
        # a busca combinada (página E parágrafo) pode não bater --
        # sobrando um campo "esquecido" de uma busca anterior e a busca
        # não retorna nada. textEdited (só dispara quando o USUÁRIO digita,
        # não quando o código faz setText/clear) grava qual campo foi
        # editado por último, usado em _on_search_finished pra tentar de
        # novo priorizando esse campo, ver comentário lá.
        self.txt_page.textEdited.connect(lambda: self._set_last_edited_field("page"))
        search_box.addWidget(self.lbl_page)
        search_box.addWidget(self.txt_page)

        # PEDIDO REAL do usuário: completar a ideia do botão de página com
        # um botão de voltar também (espelha "Próxima Página", pulando
        # páginas "buraco" sem conteúdo -- ver
        # SearchEngine.get_previous_page_with_content).
        self.btn_prev_page = QPushButton("◀ Página Anterior")
        self.btn_prev_page.clicked.connect(self._go_to_previous_page)
        search_box.addWidget(self.btn_prev_page)

        # PEDIDO REAL do usuário: botão pra avançar pra próxima página com
        # conteúdo sem precisar digitar o número manualmente -- útil pra
        # leitura contínua. Pula páginas "buraco" sem conteúdo (ver
        # SearchEngine.get_next_page_with_content).
        self.btn_next_page = QPushButton("Próxima Página ▶")
        self.btn_next_page.clicked.connect(self._go_to_next_page)
        search_box.addWidget(self.btn_next_page)

        self.lbl_para = QLabel("Parágrafo:")
        self.txt_para = SelectAllOnClickLineEdit()
        self.txt_para.setPlaceholderText("ex: 140")
        self.txt_para.returnPressed.connect(self._perform_search)
        self.txt_para.textEdited.connect(lambda: self._set_last_edited_field("para"))
        search_box.addWidget(self.lbl_para)
        search_box.addWidget(self.txt_para)

        self.lbl_entry = QLabel("Extrato:")
        self.txt_entry = SelectAllOnClickLineEdit()
        self.txt_entry.setPlaceholderText("ex: 1057")
        self.txt_entry.returnPressed.connect(self._perform_search)
        self.txt_entry.textEdited.connect(lambda: self._set_last_edited_field("entry"))
        search_box.addWidget(self.lbl_entry)
        search_box.addWidget(self.txt_entry)

        self.chk_fuzzy = QCheckBox("Busca Aproximada (Fuzzy)")
        search_box.addWidget(self.chk_fuzzy)
        return search_box

    def _build_text_row(self):
        text_box = QHBoxLayout()
        text_box.addWidget(QLabel("Texto:"))
        self.txt_text = SelectAllOnClickLineEdit()
        self.txt_text.setPlaceholderText("Digite o trecho a pesquisar...")
        self.txt_text.returnPressed.connect(self._perform_search)
        text_box.addWidget(self.txt_text)

        # PEDIDO REAL do usuario: botao "Novo" pra zerar a pesquisa (campos,
        # resultados e detalhes) de uma vez, mais atalho de teclado (Ctrl+N)
        # pra usar durante o culto sem pegar o mouse. De PROPOSITO nao mexe
        # na Tela de Leitura (segundo monitor): ela continua mostrando o
        # ultimo texto ate aparecer outro resultado -- limpar ali apagaria
        # o texto da congregacao no meio de uma leitura.
        self.btn_new = QPushButton("Novo")
        self.btn_new.setToolTip("Limpa os campos e os resultados para uma nova pesquisa (Ctrl+N)")
        self.btn_new.clicked.connect(self._new_search)
        text_box.addWidget(self.btn_new)
        self.shortcut_new = QShortcut(QKeySequence("Ctrl+N"), self)
        self.shortcut_new.activated.connect(self._new_search)

        self.btn_search = QPushButton("Pesquisar")
        self.btn_search.setObjectName("PrimaryButton")
        self.btn_search.clicked.connect(self._perform_search)
        text_box.addWidget(self.btn_search)
        return text_box

    def _build_results_splitter(self):
        splitter = QSplitter(Qt.Vertical)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Página", "Parágrafo / Extrato", "Match", "Trecho Encontrado"])
        header = self.table.horizontalHeader()
        # Colunas 0-2 (Página, Parágrafo/Extrato, Match) se ajustam ao próprio
        # conteúdo/cabeçalho, em vez de ficar com a largura padrão fixa do Qt
        # (que cortava o texto do cabeçalho com a fonte maior). A última
        # coluna (Trecho Encontrado) ocupa o espaço restante.
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setMinimumSectionSize(90)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.itemSelectionChanged.connect(self._on_result_selected)
        splitter.addWidget(self.table)

        detail_widget = QWidget()
        detail_widget.setObjectName("DetailPanel")
        detail_layout = QVBoxLayout(detail_widget)
        detail_layout.setContentsMargins(16, 16, 16, 16)

        self.lbl_detail_header = QLabel("Detalhes do Texto Selecionado")
        self.lbl_detail_header.setStyleSheet("font-weight: 600; font-size: 13px;")
        detail_layout.addWidget(self.lbl_detail_header)

        self.txt_detail = QTextEdit()
        self.txt_detail.setObjectName("DetailText")
        self.txt_detail.setReadOnly(True)
        detail_font = QFont()
        detail_font.setPointSize(13)
        self.txt_detail.setFont(detail_font)
        detail_layout.addWidget(self.txt_detail)

        btn_action_box = QHBoxLayout()
        self.btn_copy_text = QPushButton("📋 Copiar Texto")
        self.btn_copy_ref = QPushButton("🔖 Copiar Referência")
        self.btn_open_pdf = QPushButton("📄 Abrir PDF nesta Página")

        self.btn_copy_text.clicked.connect(self._copy_text)
        self.btn_copy_ref.clicked.connect(self._copy_ref)
        self.btn_open_pdf.clicked.connect(self._open_pdf)

        btn_action_box.addWidget(self.btn_copy_text)
        btn_action_box.addWidget(self.btn_copy_ref)
        btn_action_box.addWidget(self.btn_open_pdf)
        btn_action_box.addStretch(1)
        detail_layout.addLayout(btn_action_box)

        splitter.addWidget(detail_widget)
        splitter.setSizes([400, 350])
        return splitter

    # --------------------------------------------------------------- Tema

    def closeEvent(self, event):
        # Tela de Leitura e Histórico agora são criadas SEM parent (ver
        # comentários em _toggle_mirror_window/_show_history_window), de
        # propósito, pra não minimizar/recentralizar junto com esta
        # janela. Efeito colateral: elas não fecham mais sozinhas quando
        # a janela principal fecha (isso era o Qt fazendo limpeza
        # automática de widgets-filhos) -- então fechamos explicitamente
        # aqui, pra não deixar uma janela órfã aberta depois que o app
        # "fechou".
        if self.mirror_window is not None:
            self.mirror_window.close()
        if self.history_window is not None:
            self.history_window.close()
        super().closeEvent(event)

    def _apply_theme(self):
        QApplication.instance().setStyleSheet(self.theme.stylesheet())
        self.btn_theme.setText("☀️ Modo Claro" if self.theme.is_dark() else "🌙 Modo Escuro")

    def _toggle_theme(self):
        self.theme.set_dark(not self.theme.is_dark())
        self._apply_theme()

    def _show_about(self):
        logo_path = os.path.join(ASSETS_DIR, "logo.png")
        msg = QMessageBox(self)
        msg.setWindowTitle("Sobre")
        msg.setText(
            f"<b>{APP_NAME}</b><br>"
            f"Versão {APP_VERSION}<br><br>"
            "Associação Missionária A Voz do Último Dia<br>"
            "Aplicativo desktop para indexação e pesquisa estruturada em PDFs."
        )
        if os.path.exists(logo_path):
            msg.setIconPixmap(QPixmap(logo_path).scaledToWidth(96, Qt.SmoothTransformation))
        msg.exec()

    # ------------------------------------------------------------ Documentos

    def _load_documents(self):
        self.combo_docs.clear()
        with self.db_conn.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, title, profile_type FROM documents")
            rows = cursor.fetchall()
            for r in rows:
                self.combo_docs.addItem(r["title"], userData={"id": r["id"], "profile": r["profile_type"]})

    def _on_document_changed(self):
        idx = self.combo_docs.currentIndex()
        if idx < 0:
            return
        data = self.combo_docs.itemData(idx)
        profile_type = ProfileType(data["profile"])

        if profile_type == ProfileType.PARAGRAPH_BOOK:
            self.lbl_para.setVisible(True)
            self.txt_para.setVisible(True)
            self.lbl_entry.setVisible(False)
            self.txt_entry.setVisible(False)
        elif profile_type == ProfileType.CITATIONS_BOOK:
            self.lbl_para.setVisible(False)
            self.txt_para.setVisible(False)
            self.lbl_entry.setVisible(True)
            self.txt_entry.setVisible(True)

        # BUG real reportado pelo usuário (print de tela): trocar de
        # documento só escondia/mostrava os campos Parágrafo/Extrato, mas
        # NUNCA limpava o que estava digitado neles -- então um número de
        # página deixado de uma busca no livro anterior (ex.: "250" no
        # Livro dos Selos) continuava lá, escondido, e filtrava junto com
        # o extrato digitado no livro novo (ex.: "251" no Livro de
        # Citações). Como os dois números quase nunca coincidem na mesma
        # página física de livros diferentes, a busca combinada não
        # achava nada -- só voltava a funcionar depois de apagar
        # manualmente o campo Página. Corrigido limpando todos os campos
        # de busca (e os resultados da busca anterior, que também não
        # fazem mais sentido pra um documento diferente) sempre que o
        # documento selecionado muda.
        self._reset_search_state("Nenhum resultado encontrado")

    def _reset_search_state(self, header_text: str):
        """Limpa campos de busca, resultados e painel de detalhes. Usado ao
        trocar de documento e pelo botao "Novo". NAO mexe na Tela de Leitura
        (ver comentario em _build_text_row) nem na caixa Busca Aproximada,
        que e uma preferencia e nao um filtro.

        Zera tambem _last_edited_field: sem isso, a proxima busca poderia
        priorizar um campo "ultimo editado" que ja nao existe mais.
        """
        self.txt_page.clear()
        self.txt_para.clear()
        self.txt_entry.clear()
        self.txt_text.clear()
        self.table.setRowCount(0)
        self.current_results = []
        self.txt_detail.clear()
        self.lbl_detail_header.setText(header_text)
        self._last_edited_field = None

    def _new_search(self):
        # Se ha uma busca rodando (botao Pesquisar desabilitado), marca como
        # cancelada pra o resultado atrasado ser descartado.
        if not self.btn_search.isEnabled():
            self._search_cancelled = True
        self._reset_search_state("Detalhes do Texto Selecionado")
        self.txt_page.setFocus()

    # ------------------------------------------------- Biblioteca (download)

    def _make_library_sync(self) -> LibrarySync:
        return LibrarySync(self.db_conn, get_books_dir(), APP_VERSION)

    def start_library_sync(self, manual: bool = False):
        """Baixa/reindexa os livros do catálogo em segundo plano. Chamado por
        app/main.py ao abrir o app (manual=False) e pelo botão (manual=True)."""
        if getattr(self, "_library_thread", None) is not None:
            return  # já rodando
        self._library_manual = manual
        self.btn_sync_library.setEnabled(False)
        thread = QThread()
        worker = LibrarySyncWorker(self._make_library_sync())
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_library_progress)
        worker.download_progress.connect(self._on_library_download_progress)
        worker.finished.connect(self._on_library_finished)
        worker.finished.connect(thread.quit)
        # A referência da QThread só pode ser solta DEPOIS que ela terminou de
        # verdade (sinal thread.finished). Soltar antes -- por exemplo dentro
        # de _on_library_finished, que roda enquanto a thread ainda está
        # encerrando -- destrói o objeto com a thread rodando e o Qt derruba o
        # app inteiro ("QThread: Destroyed while thread is still running").
        thread.finished.connect(self._on_library_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._library_thread, self._library_worker = thread, worker
        thread.start()

    def _on_library_thread_finished(self):
        self._library_thread = None
        self._library_worker = None
        self.btn_sync_library.setEnabled(True)

    def _ensure_sync_bar(self):
        if getattr(self, "sync_progress", None) is None:
            bar = QProgressBar()
            bar.setMaximumWidth(220)
            bar.setTextVisible(True)
            bar.hide()
            self.statusBar().addPermanentWidget(bar)
            self.sync_progress = bar
        return self.sync_progress

    def _on_library_progress(self, message: str):
        self.statusBar().showMessage(message)
        bar = self._ensure_sync_bar()
        if message.startswith("Indexando"):
            bar.setRange(0, 0)       # sem percentual: a indexação não informa andamento
            bar.setFormat("")
            bar.show()

    def _on_library_download_progress(self, title: str, done: int, total: int):
        bar = self._ensure_sync_bar()
        mb = lambda n: f"{n / 1_048_576:.1f}".replace(".", ",")
        if total > 0:
            bar.setRange(0, 100)
            bar.setValue(min(100, int(done * 100 / total)))
            bar.setFormat("%p%")
            self.statusBar().showMessage(f"Baixando {title}... {mb(done)} de {mb(total)} MB")
        else:
            bar.setRange(0, 0)
            self.statusBar().showMessage(f"Baixando {title}... {mb(done)} MB")
        bar.show()

    def _on_library_finished(self, results):
        manual = self._library_manual
        if getattr(self, "sync_progress", None) is not None:
            self.sync_progress.hide()
        self._load_documents()

        lines, errors, downloaded = [], [], []
        for r in results:
            if r.status == SYNC_ERROR:
                errors.append(r)
            elif r.status == DOWNLOADED:
                downloaded.append(r)
            if r.status in (DOWNLOADED, REINDEXED):
                lines.append(f"{r.title}: {r.entries} itens indexados")
        if lines:
            self.statusBar().showMessage("; ".join(lines), 15000)
        elif not errors:
            self.statusBar().showMessage("Livros em dia.", 5000)

        for r in downloaded:
            QMessageBox.information(
                self, "Livro atualizado",
                f"{r.title} foi baixado e importado automaticamente.\n\n"
                f"Tamanho: {r.size_bytes / 1_048_576:.1f} MB\n"
                f"Páginas: {r.pages}\n"
                f"Itens indexados: {r.entries}"
            )
        for r in errors:
            # Se já existe um livro funcionando, falha silenciosa na abertura
            # (ex.: sem internet durante o culto); só avisa com janela quando
            # não há livro nenhum ou quando o usuário clicou no botão.
            if manual or not r.had_previous_document:
                QMessageBox.warning(self, "Atualizar livros", f"{r.title}: {r.message}")
            else:
                self.statusBar().showMessage(
                    f"Não foi possível atualizar {r.title} agora. O livro atual continua disponível.", 15000
                )
        if manual and not errors and not downloaded and not lines:
            QMessageBox.information(self, "Atualizar livros", "Os livros já estão atualizados.")

    def _import_pdf(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Selecionar PDF", "", "Arquivos PDF (*.pdf)")
        if not file_path:
            return

        filename = os.path.basename(file_path)
        items = ["Livro Estruturado por Parágrafos (Tipo A)", "Livro de Citações / Extratos (Tipo B)"]
        item, ok = QInputDialog.getItem(self, "Selecionar Perfil", "Selecione o perfil do documento:", items, 0, False)
        if not ok:
            return

        prof_type = ProfileType.PARAGRAPH_BOOK if item == items[0] else ProfileType.CITATIONS_BOOK

        try:
            # Hash do CONTEÚDO do arquivo (não do caminho) — assim o mesmo PDF
            # sempre gera o mesmo hash entre execuções diferentes do app, e dá
            # pra detectar de verdade "esse arquivo já foi importado antes".
            file_hash = hashlib.sha256()
            with open(file_path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    file_hash.update(chunk)
            file_hash = file_hash.hexdigest()

            with self.db_conn.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM documents WHERE hash = ?", (file_hash,))
                existing = cursor.fetchone()

                if existing:
                    resp = QMessageBox.question(
                        self, "Documento já importado",
                        "Esse arquivo já tinha sido importado antes.\n\n"
                        "Deseja reindexar (apagar a indexação antiga e refazer do zero, "
                        "sem duplicar na lista)?",
                        QMessageBox.Yes | QMessageBox.No
                    )
                    if resp != QMessageBox.Yes:
                        return
                    doc_id = existing["id"]
                    # Apaga tudo que dependia desse documento. As tabelas normais têm
                    # ON DELETE CASCADE, mas as tabelas virtuais FTS5 não suportam
                    # chave estrangeira, então precisam ser limpas manualmente.
                    cursor.execute("DELETE FROM fts_entries WHERE document_id = ?", (doc_id,))
                    cursor.execute("DELETE FROM fts_paragraphs WHERE document_id = ?", (doc_id,))
                    cursor.execute("DELETE FROM pages WHERE document_id = ?", (doc_id,))
                    cursor.execute("DELETE FROM text_entries WHERE document_id = ?", (doc_id,))
                    cursor.execute(
                        "UPDATE documents SET filename = ?, filepath = ?, title = ?, profile_type = ? WHERE id = ?",
                        (filename, file_path, filename, prof_type.value, doc_id)
                    )
                else:
                    cursor.execute(
                        "INSERT INTO documents (filename, filepath, title, hash, profile_type) VALUES (?, ?, ?, ?, ?)",
                        (filename, file_path, filename, file_hash, prof_type.value)
                    )
                    doc_id = cursor.lastrowid

                conn.commit()

            if prof_type == ProfileType.PARAGRAPH_BOOK:
                indexer = ParagraphIndexer(self.db_conn)
            else:
                indexer = CitationsIndexer(self.db_conn)

            indexer.index_document(doc_id, file_path)

        except Exception as exc:
            QMessageBox.critical(self, "Erro ao indexar", f"Falha ao indexar o documento:\n{exc}")
            return

        QMessageBox.information(self, "Sucesso", "Documento indexado com sucesso!")
        self._load_documents()

    def _delete_document(self):
        idx = self.combo_docs.currentIndex()
        if idx < 0:
            QMessageBox.information(self, "Excluir Documento", "Nenhum documento selecionado.")
            return

        doc_title = self.combo_docs.currentText()
        doc_id = self.combo_docs.itemData(idx)["id"]

        resp = QMessageBox.question(
            self, "Excluir Documento",
            f"Tem certeza que deseja excluir a indexação de:\n\n\"{doc_title}\"\n\n"
            "Isso remove todas as páginas, parágrafos/extratos e o índice de busca "
            "desse documento (o arquivo PDF original no seu computador não é afetado). "
            "Essa ação não pode ser desfeita.",
            QMessageBox.Yes | QMessageBox.No
        )
        if resp != QMessageBox.Yes:
            return

        try:
            with self.db_conn.get_connection() as conn:
                cursor = conn.cursor()
                # As tabelas normais têm ON DELETE CASCADE (pages, text_entries,
                # paragraphs, entry_chunks), mas as tabelas virtuais FTS5 não
                # suportam chave estrangeira e precisam ser limpas manualmente.
                cursor.execute("DELETE FROM fts_entries WHERE document_id = ?", (doc_id,))
                cursor.execute("DELETE FROM fts_paragraphs WHERE document_id = ?", (doc_id,))
                cursor.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
                conn.commit()
        except Exception as exc:
            QMessageBox.critical(self, "Erro ao excluir", f"Falha ao excluir o documento:\n{exc}")
            return

        self.table.setRowCount(0)
        self.current_results = []
        self.txt_detail.clear()
        self._load_documents()
        QMessageBox.information(self, "Excluído", "Documento removido com sucesso.")

    # ---------------------------------------------------------------- Busca

    def _perform_search(self, _is_fallback_retry: bool = False):
        idx = self.combo_docs.currentIndex()
        if idx < 0:
            return
        doc_id = self.combo_docs.itemData(idx)["id"]

        page = self.txt_page.text().strip() or None
        para = self.txt_para.text().strip() or None
        entry = self.txt_entry.text().strip() or None
        text = self.txt_text.text().strip() or None
        fuzzy = self.chk_fuzzy.isChecked()

        # PEDIDO REAL do usuário: digitar uma página, pesquisar, e depois
        # digitar um parágrafo/extrato SEM apagar a página anterior fazia
        # a busca combinada (página E parágrafo/extrato, ver
        # SearchEngine.search) não encontrar nada -- o campo "antigo"
        # ficava sobrando e não batia com o campo novo. A combinação
        # Página+Parágrafo continua existindo de propósito (é usada pra
        # desambiguar um parágrafo que se repete em mais de uma página,
        # ver tests/test_paragraph_page_aggregation.py), então não dá pra
        # simplesmente ignorar um dos dois campos sempre -- só quando a
        # combinação não encontra nada é que tentamos de novo usando só o
        # campo editado por ÚLTIMO (_last_edited_field, gravado por
        # textEdited nos campos Página/Parágrafo/Extrato). Guardamos aqui
        # se essa busca tinha os dois tipos de campo preenchidos, pra
        # decidir em _on_search_finished se vale a pena tentar de novo.
        self._search_had_page_and_number_filters = bool(page) and bool(para or entry)
        self._search_is_fallback_retry = _is_fallback_retry
        self._search_cancelled = False

        # Guarda os termos usados nesta busca e o título do documento --
        # usados em _on_search_finished para gravar no Histórico de
        # Pesquisas (só quando a busca encontra algo, ver
        # app/search/history.py). Precisam ficar salvos aqui porque a
        # busca roda numa thread separada e só sabemos se achou algo
        # quando o resultado volta.
        self._last_search_doc_title = self.combo_docs.currentText()
        self._last_search_query_summary = SearchHistoryManager.build_query_summary(
            page_label=page, paragraph_num=para, entry_num=entry, text_query=text, use_fuzzy=fuzzy
        )

        # A busca roda numa thread separada — uma pesquisa fuzzy sobre um
        # documento grande pode levar vários segundos, e isso não pode
        # travar a janela inteira do aplicativo enquanto processa.
        self.btn_search.setEnabled(False)
        self.btn_search.setText("Pesquisando...")
        self.lbl_detail_header.setText("Pesquisando...")

        self._search_thread = QThread()
        self._search_worker = _SearchWorker(self.search_engine, dict(
            document_id=doc_id,
            page_label=page,
            paragraph_num=para,
            entry_num=entry,
            text_query=text,
            use_fuzzy=fuzzy
        ))
        self._search_worker.moveToThread(self._search_thread)
        self._search_thread.started.connect(self._search_worker.run)
        self._search_worker.finished.connect(self._on_search_finished)
        self._search_worker.failed.connect(self._on_search_failed)
        self._search_worker.finished.connect(self._search_thread.quit)
        self._search_worker.failed.connect(self._search_thread.quit)
        self._search_thread.finished.connect(self._search_thread.deleteLater)
        self._search_thread.start()

    def _on_search_finished(self, results):
        # "Novo" foi clicado enquanto esta busca rodava: descarta o resultado
        # (nem tabela, nem Historico, nem tentativa de fallback).
        if self._search_cancelled:
            self._search_cancelled = False
            self.btn_search.setEnabled(True)
            self.btn_search.setText("Pesquisar")
            return

        # Ver comentário em _perform_search: se a busca combinada
        # (página + parágrafo/extrato) não achou nada, tenta de novo
        # automaticamente usando só o campo editado por último, limpando
        # o outro campo (que provavelmente ficou de uma busca anterior).
        # _search_is_fallback_retry evita repetir isso indefinidamente.
        if (
            not results
            and self._search_had_page_and_number_filters
            and not self._search_is_fallback_retry
            and self._last_edited_field in ("page", "para", "entry")
        ):
            if self._last_edited_field == "page":
                self.txt_para.clear()
                self.txt_entry.clear()
            else:
                self.txt_page.clear()
            # QTimer.singleShot(0, ...) em vez de chamar _perform_search
            # direto: essa função roda como reação ao sinal "finished" da
            # busca anterior, cuja QThread ainda está terminando de
            # desligar (quit -> finished -> deleteLater, tudo assíncrono).
            # Criar/iniciar uma QThread NOVA nesse exato instante, ainda
            # dentro do mesmo slot, derrubava o app ("QThread: Destroyed
            # while thread is still running"). Adiar pro próximo ciclo do
            # loop de eventos dá tempo da thread anterior finalizar antes
            # de começarmos a próxima.
            QTimer.singleShot(0, lambda: self._perform_search(_is_fallback_retry=True))
            return

        self.current_results = results

        self.table.setRowCount(0)
        for r in self.current_results:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(r.printed_page_label))
            num_label = r.paragraph_number if r.paragraph_number else (r.entry_number or "N/A")
            self.table.setItem(row, 1, QTableWidgetItem(num_label))
            self.table.setItem(row, 2, QTableWidgetItem(f"{r.match_score:.0f}%"))
            self.table.setItem(row, 3, QTableWidgetItem(r.text_snippet))

        self.txt_detail.clear()
        if not self.current_results:
            self.lbl_detail_header.setText("Nenhum resultado encontrado")
        else:
            self.lbl_detail_header.setText(f"{len(self.current_results)} resultado(s) encontrado(s)")
            # Seleciona o primeiro resultado automaticamente -- pedido real
            # do usuário: quando existe só 1 resultado (o caso mais comum
            # de busca por página), o texto já deve aparecer sozinho, tanto
            # no painel principal quanto na Tela de Leitura do segundo
            # monitor, sem precisar clicar na linha.
            self.table.selectRow(0)

            # PEDIDO REAL do usuário: registra no Histórico de Pesquisas
            # só quando a busca encontrou algo (busca sem resultado,
            # tipicamente erro de digitação, não é registrada -- decisão
            # confirmada com o usuário).
            self.search_history.log_search(
                document_title=self._last_search_doc_title,
                query_summary=self._last_search_query_summary,
                result_summary=SearchHistoryManager.build_result_summary(self.current_results)
            )

        self.btn_search.setEnabled(True)
        self.btn_search.setText("Pesquisar")

    def _go_to_next_page(self):
        self._go_to_adjacent_page(direction="next")

    def _go_to_previous_page(self):
        self._go_to_adjacent_page(direction="previous")

    def _go_to_adjacent_page(self, direction: str):
        idx = self.combo_docs.currentIndex()
        if idx < 0:
            return
        doc_id = self.combo_docs.itemData(idx)["id"]

        label = "Próxima Página" if direction == "next" else "Página Anterior"
        verbo = "avançar" if direction == "next" else "voltar"
        preposicao = "depois" if direction == "next" else "antes"

        current_page = self.txt_page.text().strip()
        if not current_page:
            QMessageBox.information(
                self, label,
                f"Digite ou pesquise uma página primeiro, pra eu saber de onde {verbo}."
            )
            return

        if direction == "next":
            target_page = self.search_engine.get_next_page_with_content(doc_id, current_page)
        else:
            target_page = self.search_engine.get_previous_page_with_content(doc_id, current_page)

        if not target_page:
            QMessageBox.information(
                self, label,
                f"Não encontrei nenhuma página com conteúdo {preposicao} da \"{current_page}\" "
                "(pode ser o início/fim do documento, ou a página atual tem um rótulo que não é "
                "puramente numérico)."
            )
            return

        # Avança/volta estritamente por página -- limpa parágrafo/extrato/
        # texto pra não filtrar a página nova por um número que só fazia
        # sentido na página anterior.
        self.txt_page.setText(target_page)
        self.txt_para.clear()
        self.txt_entry.clear()
        self.txt_text.clear()
        self._perform_search()

    def _on_search_failed(self, error_msg):
        self.btn_search.setEnabled(True)
        self.btn_search.setText("Pesquisar")
        if self._search_cancelled:
            self._search_cancelled = False
            return
        self.lbl_detail_header.setText("Erro na pesquisa")
        QMessageBox.critical(self, "Erro na pesquisa", f"Falha ao pesquisar:\n{error_msg}")

    def _on_result_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.current_results):
            return
        res = self.current_results[row]
        num_label = res.paragraph_number if res.paragraph_number else res.entry_number
        num_kind = "Parágrafo" if res.paragraph_number else "Extrato"

        safe_text = html.escape(res.full_text).replace("\n", "<br>")
        html_parts = [
            f'<span style="background-color:#F3E7C3; color:#6B5514; border-radius:10px; '
            f'padding:2px 8px; font-weight:600; font-size:12px;">'
            f'{num_kind} {html.escape(str(num_label))} · Página {html.escape(res.printed_page_label)}</span>',
            # Nota: o mecanismo de rich text do Qt não aplica "text-align:
            # justify" vindo do atributo style (testado e confirmado) --
            # precisa do atributo HTML align="justify" separado.
            f'<p align="justify" style="font-size:16px; line-height:160%; margin-top:12px;">{safe_text}</p>',
        ]

        # Referência da citação (título em negrito + local/data), do mesmo jeito
        # que aparece no livro ao final de cada extrato — só existe para o
        # perfil Tipo B (Livro de Citações), quando o indexador conseguiu
        # reconhecer essas duas linhas separadas do corpo do texto.
        if res.source_title or res.location or res.date_str:
            title_color, meta_color, border_color = (
                ("#F2E7C6", "#B9BEC7", "rgba(255,255,255,0.15)") if self.theme.is_dark()
                else ("#6B5514", "#5B6270", "rgba(0,0,0,0.12)")
            )
            loc_date = ", ".join(x for x in [res.location, res.date_str] if x)
            html_parts.append(
                f'<div style="margin-top:14px; padding-top:10px; border-top:1px solid {border_color}; '
                f'text-align:center;">'
                + (f'<div style="font-weight:700; font-size:14px; color:{title_color};">'
                   f'{html.escape(res.source_title or "")}</div>' if res.source_title else "")
                + (f'<div style="font-size:13px; color:{meta_color};">{html.escape(loc_date)}</div>' if loc_date else "")
                + '</div>'
            )

        self.txt_detail.setHtml("".join(html_parts))

        # Atualiza a Tela de Leitura (segundo monitor), se estiver aberta --
        # automático, sem nenhuma ação do lado de quem está lendo lá.
        if self.mirror_window is not None and self.mirror_window.isVisible():
            reference = f"{num_kind} {num_label} · Página {res.printed_page_label}"
            self.mirror_window.show_result(reference, res.full_text)

    # ------------------------------------------------------- Tela de Leitura

    def _toggle_mirror_window(self):
        if self.mirror_window is None:
            # BUG real reportado pelo usuário: passar "self" (a janela
            # principal) como parent aqui fazia o Windows tratar a Tela de
            # Leitura como uma janela "possuída" pela janela principal --
            # minimizar o app principal minimizava a Tela de Leitura
            # junto, e restaurar o app principal fazia a Tela de Leitura
            # voltar RECENTRALIZADA, perdendo a posição no monitor 2 que
            # o usuário tinha arrastado manualmente. Pedido explícito do
            # usuário: ela deve continuar ativa e na mesma posição mesmo
            # com o app principal minimizado -- por isso agora é criada
            # SEM parent (janela totalmente independente). Isso significa
            # que ela não fecha mais sozinha quando a janela principal
            # fecha, então closeEvent() abaixo fecha ela explicitamente.
            self.mirror_window = MirrorWindow()

        if self.mirror_window.isVisible():
            # Já está aberta -- só traz pra frente, não fecha (o usuário
            # fecha pelo X da própria janela quando quiser).
            self.mirror_window.raise_()
            self.mirror_window.activateWindow()
            return

        self.mirror_window.show()

        # Se já existe um resultado selecionado no painel principal, manda
        # pra Tela de Leitura assim que ela abre, em vez de esperar a
        # próxima busca.
        row = self.table.currentRow()
        if 0 <= row < len(self.current_results):
            self._on_result_selected()

    # ------------------------------------------------------------ Histórico

    def _show_history_window(self):
        if self.history_window is None:
            # Mesmo motivo do MirrorWindow logo acima: sem parent, pra não
            # ficar presa ao minimizar/restaurar a janela principal.
            self.history_window = HistoryWindow(self.search_history)
        else:
            # Recarrega do banco sempre que reabre -- reflete buscas
            # feitas depois da última vez que essa janela foi aberta.
            self.history_window.reload()

        if self.history_window.isVisible():
            self.history_window.raise_()
            self.history_window.activateWindow()
            return

        self.history_window.show()

    # --------------------------------------------------------------- Ações

    def _copy_text(self):
        row = self.table.currentRow()
        if row >= 0:
            res = self.current_results[row]
            QApplication.clipboard().setText(res.full_text)

    def _copy_ref(self):
        row = self.table.currentRow()
        if row >= 0:
            res = self.current_results[row]
            num_str = f", parágrafo {res.paragraph_number}" if res.paragraph_number else f", extrato {res.entry_number}"
            ref = f"Página {res.printed_page_label}{num_str} ({res.document_title})"
            QApplication.clipboard().setText(ref)

    def _open_pdf(self):
        row = self.table.currentRow()
        if row >= 0:
            res = self.current_results[row]
            QMessageBox.information(self, "Abrir PDF", f"Navegando para o índice de página física: {res.pdf_page_index}")
