"""
Barra de progresso da atualizacao do app (v2.8.1).

Bug real reportado pelo usuario: ao aceitar a atualizacao, a janela congelava
(download e extracao rodavam na thread da interface, sem aviso nenhum).
Nenhum teste usa a internet: servidor HTTP local e funcoes injetadas.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import functools
import http.server
import io
import tempfile
import threading
import time
import zipfile

from PySide6.QtWidgets import QApplication, QMessageBox

from app import updater
from app.ui.update_dialog import UpdateRunner


def _app():
    return QApplication.instance() or QApplication(sys.argv)


def _spin(predicate, timeout_s=10.0):
    app = _app()
    start = time.time()
    while not predicate() and time.time() - start < timeout_s:
        app.processEvents()
        time.sleep(0.01)
    assert predicate(), "condicao nao foi atingida a tempo"


@pytest.fixture
def zip_server():
    srv_dir = tempfile.mkdtemp()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(12):
            zf.writestr(f"Localizador/arquivo_{i}.bin", os.urandom(40_000))
    with open(os.path.join(srv_dir, "u.zip"), "wb") as fh:
        fh.write(buf.getvalue())

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=srv_dir)
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/u.zip", len(buf.getvalue())
    httpd.shutdown()


# ------------------------------------------------------------- updater.py

def test_prepare_update_reports_download_and_extract_progress(zip_server):
    url, size = zip_server
    calls = []
    result = updater.prepare_update(url, lambda fase, feito, total: calls.append((fase, feito, total)))
    assert result == "", "fora do executavel empacotado nao ha .bat para aplicar"
    dl = [c for c in calls if c[0] == "download"]
    ex = [c for c in calls if c[0] == "extract"]
    assert dl and dl[-1][1] == dl[-1][2] == size, dl[-1]
    assert [c[1] for c in dl] == sorted(c[1] for c in dl), "download tem que ser crescente"
    assert ex[0][1] == 0 and ex[-1][1] == ex[-1][2] == 12
    assert calls.index(dl[-1]) < calls.index(ex[0]), "extrai so depois de baixar tudo"


def test_prepare_update_cancel_stops_the_process(zip_server):
    url, _ = zip_server

    def cb(fase, feito, total):
        if fase == "extract" and feito >= 3:
            raise updater.UpdateCancelled()

    with pytest.raises(updater.UpdateCancelled):
        updater.prepare_update(url, cb)


def test_legacy_download_and_apply_update_still_returns_false_outside_exe(zip_server):
    url, _ = zip_server
    seen = []
    assert updater.download_and_apply_update(url, lambda d, t: seen.append((d, t))) is False
    assert seen and seen[-1][0] == seen[-1][1]


# ---------------------------------------------------------- update_dialog.py

class FakeApp:
    def __init__(self):
        self.quit_called = False

    def quit(self):
        self.quit_called = True


@pytest.fixture
def boxes(monkeypatch):
    calls = {"info": [], "warn": []}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: calls["info"].append(a[1:3]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: calls["warn"].append(a[1:3]))
    return calls


def _runner(prepare, launch):
    from PySide6.QtWidgets import QWidget
    parent = QWidget()
    app = FakeApp()
    runner = UpdateRunner(parent, app, prepare=prepare, launch=launch)
    return runner, app, parent


def _thread_gone(r):
    return r._thread is None


def test_runner_success_shows_progress_then_launches_and_quits(boxes):
    _app()
    gate = threading.Event()
    launched = []

    def prepare(url, cb):
        cb("download", 0, 100)
        gate.wait(5)
        cb("download", 100, 100)
        cb("extract", 5, 10)
        return "C:/tmp/apply_update.bat"

    runner, app, parent = _runner(prepare, lambda bat: launched.append(bat) or True)
    runner.start("http://x/u.zip")
    # progresso chegando na janela (o worker esta travado no gate, a UI segue viva)
    runner._on_progress("download", 5_242_880, 10_485_760)
    dlg = runner._dialog
    assert dlg.value() == 50
    assert "5,0 de 10,0 MB" in dlg.labelText() and "50%" in dlg.labelText()
    runner._on_progress("extract", 5, 10)
    assert "Extraindo" in dlg.labelText() and dlg.value() == 50
    gate.set()
    _spin(lambda: app.quit_called)
    assert launched == ["C:/tmp/apply_update.bat"]
    assert boxes["warn"] == [] and runner.finished_ok
    _spin(lambda: _thread_gone(runner))


def test_runner_failure_shows_message_and_keeps_app_open(boxes):
    _app()

    def prepare(url, cb):
        raise OSError("sem rede")

    launched = []
    runner, app, parent = _runner(prepare, lambda bat: launched.append(bat) or True)
    runner.start("http://x/u.zip")
    _spin(lambda: len(boxes["warn"]) == 1)
    assert "sem rede" in boxes["warn"][0][1]
    assert launched == [] and not app.quit_called
    _spin(lambda: _thread_gone(runner))


def test_runner_cancel_is_silent_and_does_not_quit(boxes):
    _app()
    started = threading.Event()

    def prepare(url, cb):
        started.set()
        for i in range(500):
            cb("download", i, 500)   # levanta UpdateCancelled apos o cancelamento
            time.sleep(0.01)
        return "C:/x.bat"

    launched = []
    runner, app, parent = _runner(prepare, lambda bat: launched.append(bat) or True)
    runner.start("http://x/u.zip")
    assert started.wait(5)
    runner._dialog.canceled.emit()
    _spin(lambda: _thread_gone(runner))
    assert boxes["warn"] == [] and launched == [] and not app.quit_called


def test_runner_uac_refused_warns_and_does_not_quit(boxes):
    _app()
    runner, app, parent = _runner(lambda url, cb: "C:/x.bat", lambda bat: False)
    runner.start("http://x/u.zip")
    _spin(lambda: len(boxes["warn"]) == 1)
    assert "próxima abertura" in boxes["warn"][0][1]
    assert not app.quit_called
    _spin(lambda: _thread_gone(runner))
