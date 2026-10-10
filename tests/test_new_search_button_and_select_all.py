"""
Pedidos do usuario (v2.7.5):
1) Botao "Novo" (+ atalho Ctrl+N) que zera campos, resultados e detalhes,
   SEM mexer na Tela de Leitura do segundo monitor.
2) Clicar num campo de busca ja preenchido (ex.: "1057") seleciona tudo na
   hora; cliques seguintes com o campo ja focado posicionam o cursor
   normalmente (pra poder corrigir um digito com o mouse).
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
from PySide6.QtCore import Qt, QPoint, QEvent
from PySide6.QtGui import QFocusEvent, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.database.connection import DatabaseConnection
from app.database.schema import DatabaseSchemaManager
from app.ui.main_window import MainWindow
from app.ui.widgets import SelectAllOnClickLineEdit


def _get_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def _window():
    _get_app()
    tmp_dir = tempfile.mkdtemp()
    db_conn = DatabaseConnection(os.path.join(tmp_dir, "t.db"))
    DatabaseSchemaManager(db_conn).initialize_database()
    return MainWindow(db_conn=db_conn)


def _fill(w):
    w.txt_page.setText("8")
    w.txt_para.setText("140")
    w.txt_entry.setText("64")
    w.txt_text.setText("algo")
    w.table.setRowCount(2)
    w.current_results = ["x", "y"]
    w.txt_detail.setPlainText("detalhe")
    w.lbl_detail_header.setText("2 resultado(s) encontrado(s)")
    w._last_edited_field = "entry"


def _assert_clean(w):
    assert w.txt_page.text() == ""
    assert w.txt_para.text() == ""
    assert w.txt_entry.text() == ""
    assert w.txt_text.text() == ""
    assert w.table.rowCount() == 0
    assert w.current_results == []
    assert w.txt_detail.toPlainText() == ""
    assert w._last_edited_field is None


def test_new_button_resets_everything():
    w = _window()
    _fill(w)
    w.btn_new.click()
    _assert_clean(w)
    assert w.btn_new.text() == "Novo"


def test_ctrl_n_shortcut_is_registered_and_resets():
    w = _window()
    assert w.shortcut_new.key() == QKeySequence("Ctrl+N")
    _fill(w)
    w.shortcut_new.activated.emit()
    _assert_clean(w)


def test_new_keeps_fuzzy_checkbox_and_does_not_touch_reading_window():
    w = _window()
    w.chk_fuzzy.setChecked(True)

    class FakeMirror:
        shown = []
        closed = False

        def isVisible(self):
            return True

        def show_result(self, ref, text):
            self.shown.append((ref, text))

        def close(self):
            self.closed = True

    fake = FakeMirror()
    w.mirror_window = fake
    _fill(w)
    w.btn_new.click()
    _assert_clean(w)
    assert w.chk_fuzzy.isChecked()
    assert fake.shown == [] and not fake.closed
    w.mirror_window = None


def test_late_search_result_is_discarded_after_new():
    w = _window()
    # Simula busca em andamento: botao desabilitado.
    w.btn_search.setEnabled(False)
    w.btn_search.setText("Pesquisando...")
    _fill(w)
    w.btn_new.click()
    assert w._search_cancelled is True

    class R:  # resultado qualquer; nao pode chegar na tabela
        pass

    w._on_search_finished([R()])
    assert w.table.rowCount() == 0
    assert w.current_results == []
    assert w.btn_search.isEnabled() and w.btn_search.text() == "Pesquisar"
    assert w._search_cancelled is False


def test_new_without_running_search_does_not_swallow_next_result():
    w = _window()
    _fill(w)
    w.btn_new.click()
    assert w._search_cancelled is False


def _mouse_press(widget):
    QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, QPoint(5, widget.height() // 2))


def test_first_click_selects_all_second_click_places_cursor():
    _get_app()
    le = SelectAllOnClickLineEdit()
    le.setText("1057")
    le.show()
    QTest.qWaitForWindowExposed(le)
    le.clearFocus()
    # Simula o que o Qt faz ao clicar num campo sem foco: FocusIn por mouse
    # e depois o MouseButtonPress.
    le.focusInEvent(QFocusEvent(QEvent.FocusIn, Qt.MouseFocusReason))
    _mouse_press(le)
    assert le.selectedText() == "1057"

    # Segundo clique, campo ja focado: nao deve selecionar tudo de novo.
    le.deselect()
    _mouse_press(le)
    assert le.selectedText() == ""


def test_focus_by_tab_or_window_activation_does_not_arm_select_all():
    _get_app()
    le = SelectAllOnClickLineEdit()
    le.setText("1057")
    le.show()
    QTest.qWaitForWindowExposed(le)
    le.deselect()
    le.focusInEvent(QFocusEvent(QEvent.FocusIn, Qt.ActiveWindowFocusReason))
    _mouse_press(le)
    assert le.selectedText() == ""


def test_main_window_search_fields_use_select_all_widget():
    w = _window()
    for f in (w.txt_page, w.txt_para, w.txt_entry, w.txt_text):
        assert isinstance(f, SelectAllOnClickLineEdit)
