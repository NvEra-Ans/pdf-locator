"""Atualização do app com barra de progresso (download e extração em segundo plano).

Fluxo: o usuário aceita a atualização -> abre esta janela de progresso -> uma
thread baixa e extrai o pacote -> de volta na thread principal, dispara o pedido
de elevação (UAC) e, se foi aceito, fecha o app para o .bat trocar os arquivos.
"""

from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from app import updater


class _PrepareWorker(QObject):
    progress = Signal(str, int, int)        # fase, feito, total
    done = Signal(bool, str, str)           # ok, caminho do .bat ("" = nada a aplicar), erro

    def __init__(self, prepare: Callable, url: str):
        super().__init__()
        self._prepare = prepare
        self._url = url
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _on_progress(self, fase: str, feito: int, total: int):
        if self._cancelled:
            raise updater.UpdateCancelled()
        self.progress.emit(fase, feito, total)

    @Slot()
    def run(self):
        try:
            bat = self._prepare(self._url, self._on_progress)
            self.done.emit(True, bat or "", "")
        except updater.UpdateCancelled:
            self.done.emit(False, "", "")
        except Exception as exc:
            self.done.emit(False, "", str(exc))


def _mb(n: int) -> str:
    return f"{n / 1_048_576:.1f}".replace(".", ",")


class UpdateRunner(QObject):
    """Orquestra a atualização. Fica vivo enquanto a janela de progresso existir
    (quem cria deve guardar a referência)."""

    def __init__(
        self,
        parent_window,
        app,
        prepare: Callable = None,
        launch: Callable[[str], bool] = None,
    ):
        super().__init__(parent_window)
        self._window = parent_window
        self._app = app
        self._prepare = prepare or updater.prepare_update
        self._launch = launch or updater.launch_elevated
        self._thread: Optional[QThread] = None
        self._worker: Optional[_PrepareWorker] = None
        self._dialog: Optional[QProgressDialog] = None
        self.finished_ok = False

    def start(self, download_url: str):
        dlg = QProgressDialog("Preparando o download...", "Cancelar", 0, 100, self._window)
        dlg.setWindowTitle("Atualizando o Localizador")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        self._dialog = dlg

        thread = QThread()
        worker = _PrepareWorker(self._prepare, download_url)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.done.connect(thread.quit)
        # referência da QThread só é solta quando ela TERMINA (ver main_window
        # start_library_sync: soltar antes derruba o app).
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        # Cancelar NAO pode ser ligado direto a worker.cancel: o worker vive na
        # thread de trabalho, que esta ocupada baixando (sem laco de eventos), e
        # o sinal ficaria na fila ate o download acabar -- o botao pareceria
        # quebrado. Ligado a um metodo daqui (thread principal) que so levanta
        # a bandeira; o worker a consulta a cada bloco baixado.
        dlg.canceled.connect(self._on_cancel_requested)
        self._thread, self._worker = thread, worker
        dlg.show()
        thread.start()

    def _on_cancel_requested(self):
        if self._worker is not None:
            self._worker.cancel()

    @Slot(str, int, int)
    def _on_progress(self, fase: str, feito: int, total: int):
        dlg = self._dialog
        if dlg is None:
            return
        if fase == "download":
            if total > 0:
                dlg.setMaximum(100)
                dlg.setValue(min(100, int(feito * 100 / total)))
                dlg.setLabelText(
                    f"Baixando a atualização...\n{_mb(feito)} de {_mb(total)} MB  "
                    f"({int(feito * 100 / total)}%)"
                )
            else:
                dlg.setMaximum(0)  # tamanho desconhecido: barra "ocupada"
                dlg.setLabelText(f"Baixando a atualização...\n{_mb(feito)} MB")
        elif fase == "extract":
            dlg.setMaximum(100)
            pct = int(feito * 100 / total) if total else 100
            dlg.setValue(min(100, pct))
            dlg.setLabelText(f"Extraindo os arquivos...\n{feito} de {total}  ({pct}%)")
        else:
            dlg.setMaximum(0)
            dlg.setLabelText("Preparando para reiniciar...")

    @Slot(bool, str, str)
    def _on_done(self, ok: bool, bat_path: str, error: str):
        dlg = self._dialog
        if not ok:
            if dlg is not None:
                dlg.close()
            if error:
                QMessageBox.warning(
                    self._window, "Atualização",
                    "Não foi possível baixar a atualização agora:\n"
                    f"{error}\n\nO app continua funcionando e vai oferecer de novo na próxima abertura. "
                    "Se preferir, baixe manualmente na página de releases do GitHub."
                )
            return
        if not bat_path:
            if dlg is not None:
                dlg.close()
            QMessageBox.information(
                self._window, "Atualização",
                "Atualização baixada, mas não há instalação para substituir "
                "(o app está rodando a partir do código-fonte)."
            )
            return
        if dlg is not None:
            dlg.setMaximum(0)
            dlg.setLabelText(
                "Aguardando a confirmação do Windows (administrador)...\n"
                "Aceite o aviso que aparecer para concluir a atualização."
            )
        launched = self._launch(bat_path)
        if dlg is not None:
            dlg.close()
        if launched:
            self.finished_ok = True
            self._app.quit()
        else:
            QMessageBox.warning(
                self._window, "Atualização",
                "A atualização foi baixada, mas o Windows não confirmou a instalação "
                "(o aviso de administrador pode ter sido recusado). "
                "Ela será oferecida de novo na próxima abertura do app."
            )

    def _on_thread_finished(self):
        self._thread = None
        self._worker = None
