"""Roda a sincronização da biblioteca numa thread separada (não trava a janela)."""

from PySide6.QtCore import QObject, Signal, Slot


class LibrarySyncWorker(QObject):
    progress = Signal(str)
    download_progress = Signal(str, int, int)   # titulo, baixados, total
    finished = Signal(list)   # lista de SyncResult

    def __init__(self, sync):
        super().__init__()
        self._sync = sync

    @Slot()
    def run(self):
        try:
            results = self._sync.sync_all(
                progress_cb=self.progress.emit,
                bytes_cb=self.download_progress.emit,
            )
        except Exception as exc:  # defesa final: o sinal SEMPRE é emitido
            from app.library.sync import SyncResult, ERROR
            results = [SyncResult("?", "Biblioteca", ERROR, f"Falha inesperada: {exc}")]
        self.finished.emit(results)
