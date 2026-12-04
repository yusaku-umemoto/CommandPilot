"""窓を開くテスト（`ui` の印。既定では流れない：`pytest -m ui`）。日本語入力・クリップボード・WebView2 は持ち主の手での確認（REQ-19）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"


def ui_env(base: Path) -> dict[str, str]:
    """子のプロセスの環境変数。設定とデータは一時のフォルダ、保管庫は何も覚えない偽物にする（動かした人の本物の設定・キーチェーン・資格情報マネージャーに触らない。REQ-94 件22）。"""
    return {**os.environ, "COMMANDPILOT_DATA": str(base), "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}

CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def probe(window):
    state = None
    for _ in range(150):  # 最大30秒、ページが読み込まれて受け取り口ができるのを待つ
        try:
            state = window.evaluate_js("(typeof window.commandpilot === 'object' && typeof window.commandpilot.receive === 'function') ? document.readyState : 'loading'")
        except Exception:
            state = None
        if state == "complete":
            break
        time.sleep(0.2)
    print("STATE", state, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_window_opens_loads_the_page_and_closes(tmp_path):
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "STATE complete" in done.stdout, done.stdout
    assert (tmp_path / "base" / "webview").is_dir()  # WebView2 の作業のデータは設定のフォルダの webview/


TABS_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

COUNT = "document.querySelectorAll('#tabs .cp-tab-item').length"

def wait_ready(window):
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('new-tab')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def probe(window):
    ready = wait_ready(window)
    counts = []
    if ready:
        time.sleep(0.5)
        counts.append(window.evaluate_js(COUNT))
        for _ in range(2):
            window.evaluate_js("document.getElementById('new-tab').click()")
            time.sleep(0.3)
        counts.append(window.evaluate_js(COUNT))
        for _ in range(2):  # 2つ閉じる（×のボタン）
            window.evaluate_js("document.querySelector('#tabs .cp-tab-close').click()")
            time.sleep(0.3)
        counts.append(window.evaluate_js(COUNT))
    print("COUNTS", *counts, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_two_tabs_can_be_opened_and_closed(tmp_path):
    """REQ-20：「新しいタブ」を2回押すとタブが増え（1 → 3）、2つ閉じると戻る（3 → 1）。クリップボード・右クリック・日本語の貼り付けは持ち主の手での確認。"""
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", TABS_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "COUNTS 1 3 1" in done.stdout, done.stdout


SETTINGS_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def wait_ready(window):
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-open')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def probe(window):
    ready = wait_ready(window)
    opened = options = focus = None
    if ready:
        time.sleep(0.5)
        window.evaluate_js("document.getElementById('settings-open').click()")
        for _ in range(50):  # 設定の窓が開き、設定の値（フォントサイズの欄。REQ-86：承認モードの選択は AI の欄へ移った）が Python の返り値から入るのを待つ
            time.sleep(0.2)
            options = window.evaluate_js("document.getElementById('display-font-size').value !== ''")
            if options:
                break
        opened = window.evaluate_js("document.getElementById('settings-dialog').open")
        window.evaluate_js("document.getElementById('settings-close').click()")
        time.sleep(0.3)
        focus = window.evaluate_js("document.getElementById('settings-dialog').open")
    print("SETTINGS", ready, opened, options, focus, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_settings_window_opens_with_the_stage_choices_and_closes(tmp_path):
    """REQ-25：「設定」を押すと設定の窓が開き（設定の値が欄に入る）、「閉じる」で閉じる。日本語の表示の見た目は持ち主の手での確認。"""
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", SETTINGS_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "SETTINGS True True True False" in done.stdout, done.stdout


DISPLAY_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

ROWS = "Array.from(document.querySelectorAll('.xterm-rows')).map(e => getComputedStyle(e).fontSize).join(',')"

def js(window, script):
    return window.evaluate_js(script)

def wait_for(window, script, want, tries=50):
    value = None
    for _ in range(tries):
        time.sleep(0.2)
        value = js(window, script)
        if value == want:
            break
    return value

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-save-all')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    before = after = message = light = None
    if ready:
        time.sleep(0.5)
        js(window, "document.getElementById('new-tab').click()")  # 開いているタブを2つにする
        time.sleep(0.5)
        before = js(window, ROWS)
        js(window, "document.getElementById('settings-open').click()")
        wait_for(window, "document.getElementById('display-font-size').value", "14")
        js(window, "document.getElementById('display-font-size').value = '20'")
        js(window, "document.getElementById('display-color').value = 'light'")
        js(window, "document.getElementById('settings-save-all').click()")   # 保存は下の［保存］の1つ（REQ-81）
        message = wait_for(window, "document.getElementById('display-message').textContent", "保存しました。開いているタブにすぐ反映されます")
        time.sleep(0.5)
        after = js(window, ROWS)
        light = js(window, "document.getElementById('terminal').classList.contains('cp-terminal--light')")
    print("DISPLAY", ready, before, after, message, light, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_saving_the_display_settings_changes_the_font_size_and_color_of_every_open_tab(tmp_path):
    """REQ-27：タブを2つ開いて設定の窓の「表示とキー」で字の大きさ 20・明るい色を保存すると、どちらのタブにも効き（つなぎ直さない）、
    config.toml に書かれる。見た目（字体の描き方・白地の見え方）と Ctrl+C・Ctrl+V・右クリックは持ち主の手での確認。"""
    from commandpilot.settings.config import ColorScheme, load_config

    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", DISPLAY_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("DISPLAY "))
    assert line == "DISPLAY True 14px,14px 20px,20px 保存しました。開いているタブにすぐ反映されます True", done.stdout
    comfort = load_config(tmp_path / "base" / "config.toml").comfort
    assert comfort.font_size == 20 and comfort.color_scheme is ColorScheme.LIGHT


DEVICE_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def js(window, script):
    return window.evaluate_js(script)

def wait_for(window, script, tries=50):
    value = None
    for _ in range(tries):
        time.sleep(0.2)
        value = js(window, script)
        if value:
            break
    return value

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('dev-save')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    opened = error = still_open = serial_hidden = None
    if ready:
        time.sleep(0.5)
        js(window, "document.getElementById('device-add').click()")
        opened = wait_for(window, "document.getElementById('device-dialog').open === true")
        js(window, "document.getElementById('dev-save').click()")  # 名前もホストも空のまま保存する
        error = wait_for(window, "document.getElementById('dev-error-name').textContent")
        still_open = js(window, "document.getElementById('device-dialog').open === true")
        serial_hidden = js(window, "document.querySelector('[data-dev-group=serial]').hidden === true")
    print("DEVICE", ready, opened, error, still_open, serial_hidden, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_device_window_opens_and_a_wrong_input_shows_the_reason_under_the_field_without_closing(tmp_path):
    """REQ-28：「機器を足す」で機器の窓が開き、名前を空のまま保存すると、その欄の下に理由が出て、窓は閉じない（SSH の既定ではシリアルの欄は隠れている）。
    日本語入力・見た目の崩れは持ち主の手での確認。"""
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", DEVICE_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("DEVICE "))
    assert line == "DEVICE True True 機器名は空にできません True True", done.stdout
    # 保存されていない：REQ-80 の「シリアル」フォルダだけが入った機器一覧が、初めての起動で作られている（機器は無い）
    from commandpilot.settings.devices.store import load_devices

    saved = load_devices(tmp_path / "base" / "devices.json")
    assert [root.name for root in saved.roots] == ["シリアル"] and saved.devices == []


# ---- REQ-30：画面の整理（窓を開いて、本物の表示部品で確かめる）----
# 偽のサーバーは 127.0.0.1、機器一覧は架空（192.0.2.0/24）。機器にも LLM にもつながない。
# ブラウザの描き方（スクロール・はみ出し・境目の当たり判定）は本物の表示部品でしか分からないので、ここで確かめる。
# 窓の中の JavaScript の動き（DOM の状態）は test_dom_behavior.py が、窓を開かずに確かめる。

import json
import socket
import threading

UI_PRELUDE = """
import json, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def js(window, script):
    return window.evaluate_js(script)

def wait_for(window, script, tries=60):
    value = None
    for _ in range(tries):
        time.sleep(0.2)
        try:
            value = js(window, script)
        except Exception:
            value = None
        if value:
            break
    return value

def wait_ready(window):
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('connect-form')"):
                time.sleep(0.5)
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def report(**values):
    print("RESULT", json.dumps(values, ensure_ascii=False), flush=True)

# 窓の中へ入れる道具：ドラッグの知らせを作る・ダイアログの中身を一番下までスクロールして、最後の欄とボタンの行が見えているかを測る
HELPERS = '''
window.__cp = {
  drag(fromEl, toEl) {
    const make = type => { const e = new Event(type, {bubbles: true, cancelable: true});
      Object.defineProperty(e, 'dataTransfer', {value: {setData() {}, effectAllowed: '', dropEffect: ''}}); return e; };
    fromEl.dispatchEvent(make('dragstart'));
    const over = make('dragover'); toEl.dispatchEvent(over);
    const drop = make('drop'); toEl.dispatchEvent(drop);
    fromEl.dispatchEvent(make('dragend'));
    return over.defaultPrevented;
  },
  folderRow(path) { return Array.from(document.querySelectorAll('.cp-folder-row')).find(e => e.dataset.path === path); },
  device(name) { return Array.from(document.querySelectorAll('.cp-device')).find(e => e.dataset.name === name); },
  measure(dialogId, lastSelector) {
    const d = document.getElementById(dialogId);
    const body = d.querySelector('.pilot-dialog-body');
    const buttons = d.querySelector('.pilot-dialog-buttons');
    body.scrollTop = body.scrollHeight;
    const panel = lastSelector.startsWith('panel:') ? d.querySelector('[data-settings-panel="' + lastSelector.slice(6) + '"]') : null;
    const last = lastSelector === 'body:' ? Array.from(body.children).filter(e => e.getBoundingClientRect().height > 0).pop() : panel === null ? d.querySelector(lastSelector) : Array.from(panel.querySelectorAll('input, select, textarea, button, p')).filter(e => e.getBoundingClientRect().height > 0).pop();   // タブの中の、見えている一番下の欄
    const b = body.getBoundingClientRect(), l = last.getBoundingClientRect(), btn = buttons.getBoundingClientRect(), r = d.getBoundingClientRect();
    return JSON.stringify({
      open: d.open,
      dialog_inside: r.top >= -1 && r.bottom <= window.innerHeight + 1,
      last_visible: l.bottom <= b.bottom + 1 && (l.top >= b.top - 1 || l.height > b.height),   // 枠より高い欄は、終わりまで見えればよい
      buttons_inside: btn.height > 0 && btn.top >= 0 && btn.bottom <= window.innerHeight + 1,
      scrollable: body.scrollHeight > body.clientHeight + 1,
      window_height: window.innerHeight,
    });
  },
};
'''
"""

UI_TAIL = """
def guarded(window):  # probe の途中で落ちたら、理由を出して窓を閉じる（窓が開いたまま、時間切れまで待たない）
    try:
        probe(window)
    except Exception:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        window.destroy()

launch.run(launch.prepare(), after_start=guarded)
"""


class HoldServer:
    """何本でもつないで、つないだまま黙っている偽の Telnet サーバー（127.0.0.1）。"""

    def __init__(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(8)
        self.port: int = self._listener.getsockname()[1]
        self._conns: list[socket.socket] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            self._conns.append(conn)

    def close(self) -> None:
        self._listener.close()
        for conn in self._conns:
            conn.close()


def run_ui_child(tmp_path: Path, body: str, *args: str, timeout: int = 150) -> dict:
    """窓を開いて ``body``（Python。``probe(window)`` を定義し ``report(...)`` で結果を出す）を動かし、結果の辞書を返す。"""
    env = ui_env(tmp_path / "base")
    script = UI_PRELUDE + body + UI_TAIL
    done = subprocess.run([sys.executable, "-I", "-c", script, str(SRC), *args], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=timeout)
    assert done.returncode == 0, done.stderr
    line = next((text for text in done.stdout.splitlines() if text.startswith("RESULT ")), None)
    assert line is not None, done.stderr
    return json.loads(line[len("RESULT "):])


def write_ui_devices(tmp_path: Path) -> tuple[Path, Path]:
    """架空の機器一覧（192.0.2.0/24）：フォルダ「検証」に dev01〜dev10 の10台、フォルダ「別」に other1 の1台。画面で確かめた状態にして置く。"""
    from commandpilot.settings.devices.model import Device, DeviceList, Folder
    from commandpilot.settings.devices.store import devices_path, save_devices
    from commandpilot.settings.paths import audit_log_path, resolve_locations
    from tests.gui.helpers import confirm_file_values

    locations = resolve_locations(environ={"COMMANDPILOT_DATA": str(tmp_path / "base")})
    path = devices_path(locations)
    devices = [Device(name=f"dev{i:02d}", host=f"192.0.2.{i}", kind="ssh", port=22, username="admin", encoding="utf-8",
                      hostname=None, folder=("検証",)) for i in range(1, 11)]
    devices.append(Device(name="other1", host="192.0.2.50", kind="ssh", port=22, username="admin", encoding="utf-8",
                          hostname=None, folder=("別",)))
    save_devices(path, DeviceList(roots=[Folder("検証", children=[Folder("下")]), Folder("別")], devices=devices))
    confirm_file_values(tmp_path, devices_file=path, config_file=locations.config_file, audit_file=audit_log_path(locations))
    return path, audit_log_path(locations)


A_BODY = """
def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        port = sys.argv[2]
        js(window, HELPERS)
        out["start_form_hidden"] = js(window, "document.getElementById('connect-form').hidden")
        out["advanced_open"] = js(window, "document.getElementById('connect-advanced').open")
        visible = ("(id => { const el = document.getElementById(id);"
                   "return typeof el.checkVisibility === 'function' ? el.checkVisibility() : el.offsetParent !== null; })")
        out["legacy_visible_when_closed"] = js(window, visible + "('legacy')")
        js(window, "document.getElementById('connect-advanced').open = true")
        time.sleep(0.3)
        out["fields_visible_when_open"] = [js(window, visible + "('" + name + "')") for name in ("legacy", "encoding", "enter", "backspace")]
        js(window, "document.getElementById('connect-advanced').open = false")
        out["disconnect_hidden_at_start"] = js(window, "document.getElementById('disconnect').hidden")
        js(window, "(() => { const set = (id, v) => { document.getElementById(id).value = v; };"
                   "set('kind', 'telnet'); document.getElementById('kind').dispatchEvent(new Event('change'));"
                   "set('host', '127.0.0.1'); set('port', '" + port + "');"
                   "document.getElementById('connect-form').requestSubmit(); })()")
        out["hidden_after_connect"] = wait_for(window, "!document.getElementById('disconnect').hidden") and js(window, "document.getElementById('connect-form').hidden === false")  # REQ-82：接続中も欄は見える
        out["disconnect_visible"] = js(window, "!document.getElementById('disconnect').hidden")
        js(window, "document.getElementById('disconnect').click()")
        out["shown_after_disconnect"] = wait_for(window, "document.getElementById('disconnect').hidden === true && document.getElementById('connect-form').hidden === false")
        # 開いたタブを2つにして、接続したタブへ戻ると隠れ、新しいタブでは見える
        js(window, "(() => { const set = (id, v) => { document.getElementById(id).value = v; };"
                   "set('host', '127.0.0.1'); set('port', '" + port + "'); document.getElementById('connect-form').requestSubmit(); })()")
        wait_for(window, "!document.getElementById('disconnect').hidden")
        js(window, "document.getElementById('new-tab').click()")
        out["new_tab_shows_form"] = wait_for(window, "document.getElementById('connect-form').hidden === false")
        js(window, "document.querySelectorAll('#tabs .pilot-tab')[0].click()")
        out["back_hides_form"] = wait_for(window, "document.getElementById('connect-form').hidden === false && !document.getElementById('disconnect').hidden")  # 欄は見えたまま、切断のボタンで接続中と分かる
        # タブの右クリックのメニュー
        js(window, "document.querySelectorAll('#tabs .pilot-tab')[0].dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, clientX: 60, clientY: 40}))")
        out["menu_open"] = wait_for(window, "!document.getElementById('tab-menu').hidden")
        out["menu_items"] = js(window, "Array.from(document.querySelectorAll('#tab-menu .cp-menu-item')).map(e => e.textContent + (e.disabled ? '(x)' : '')).join('|')")
        out["top_has_no_buttons"] = js(window, "document.querySelectorAll('#connect-form #disconnect, #connect-form #new-same, #connect-form #reconnect').length === 0")
        js(window, "document.getElementById('new-same').click()")
        out["tabs_after_new_same"] = wait_for(window, "document.querySelectorAll('#tabs .pilot-tab').length === 3 && document.querySelectorAll('#tabs .pilot-tab').length")
        out["menu_closed_after_choice"] = js(window, "document.getElementById('tab-menu').hidden")
        js(window, "document.querySelectorAll('#tabs .pilot-tab')[0].dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, clientX: 60, clientY: 40}))")
        js(window, "document.getElementById('reconnect').click()")
        out["tabs_after_reconnect"] = wait_for(window, "!document.getElementById('disconnect').hidden && document.querySelectorAll('#tabs .pilot-tab').length")
        js(window, "document.querySelectorAll('#tabs .pilot-tab')[0].dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, clientX: 60, clientY: 40}))")
        js(window, "document.getElementById('tab-menu-disconnect').click()")
        out["shown_after_menu_disconnect"] = wait_for(window, "document.getElementById('connect-form').hidden === false")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_the_connect_form_stays_visible_on_connect_and_disconnect_and_the_tab_menu_has_the_items(tmp_path):
    """REQ-30・REQ-82：偽の Telnet サーバー（127.0.0.1）へ接続の欄からつなぐと、接続中も接続の欄は見えたまま（状態の行の「切断」が出る）。切断しても、新しいタブでも、元のタブへ戻っても見える。
    詳しい設定はふだん閉じている。タブの右クリックのメニューの「同じ機器をもう1つのタブで開く」「つなぎ直し」「切断」が動く。"""
    server = HoldServer()
    try:
        out = run_ui_child(tmp_path, A_BODY, str(server.port))
    finally:
        server.close()
    assert out["ready"] is True
    assert out["start_form_hidden"] is False and out["advanced_open"] is False and out["disconnect_hidden_at_start"] is True
    assert out["legacy_visible_when_closed"] is False  # 詳しい設定を閉じている間は、古いSSH は見えない
    assert out["fields_visible_when_open"] == [True, True, True, True]  # 開くと、4つの欄が見える
    assert out["hidden_after_connect"] is True and out["disconnect_visible"] is True
    assert out["shown_after_disconnect"] is True
    assert out["new_tab_shows_form"] is True and out["back_hides_form"] is True
    assert out["menu_open"] is True and out["top_has_no_buttons"] is True
    assert out["menu_items"].replace("(x)", "").split("|") == ["登録コマンド", "切断", "同じ機器をもう1つのタブで開く", "再接続", "ポートを変えて再接続…"]
    assert out["tabs_after_new_same"] == 3 and out["menu_closed_after_choice"] is True
    assert out["tabs_after_reconnect"] == 3  # つなぎ直しは同じタブで開き直す
    assert out["shown_after_menu_disconnect"] is True


B_BODY = """
def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        js(window, HELPERS)
        window.resize(720, 480)  # 窓を低くする（この窓の最小の大きさ）
        time.sleep(1.0)
        out["window"] = [js(window, "window.innerWidth"), js(window, "window.innerHeight")]
        # 設定の画面：タブのそれぞれ（「認証情報」「登録コマンド」も、今は設定の画面のタブ）
        js(window, "document.getElementById('settings-open').click()")
        wait_for(window, "document.getElementById('settings-dialog').open === true && document.getElementById('display-font-size').value !== ''")
        for tab in ("display", "connect", "credentials", "commands", "log", "safety", "storage"):
            js(window, "document.getElementById('settings-tab-" + tab + "').click()")
            time.sleep(0.3)
            out["settings_" + tab] = json.loads(js(window, "window.__cp.measure('settings-dialog', 'panel:" + tab + "')"))
        js(window, "document.getElementById('settings-close').click()")
        # 登録コマンドの一覧と、一覧を直す窓
        js(window, "document.getElementById('commands-open').click()")
        wait_for(window, "document.getElementById('commands-dialog').open === true")
        time.sleep(0.3)
        out["commands"] = json.loads(js(window, "window.__cp.measure('commands-dialog', '#commands-message')"))
        # ［一覧を編集］は、設定の画面の「登録コマンド」のタブを開く
        js(window, "document.getElementById('commands-edit').click()")
        out["commands_edit_tab"] = wait_for(window, "document.getElementById('settings-dialog').open === true && !document.getElementById('settings-panel-commands').hidden")
        js(window, "document.getElementById('settings-close').click()")
        time.sleep(0.3)
        # 機器の窓
        js(window, "document.getElementById('device-add').click()")
        wait_for(window, "document.getElementById('device-dialog').open === true")
        time.sleep(0.3)
        out["device"] = json.loads(js(window, "window.__cp.measure('device-dialog', '#dev-message')"))
        js(window, "document.getElementById('dev-cancel').click()")
        # 確認の窓：10台の入ったフォルダを別のフォルダへ落とす（中の機器ごとの表が10個並ぶ）
        wait_for(window, "!!window.__cp.folderRow('検証')")
        js(window, "window.__cp.drag(window.__cp.folderRow('検証'), window.__cp.folderRow('別').parentNode)")
        wait_for(window, "document.getElementById('protect-dialog').open === true")
        time.sleep(0.3)
        out["protect"] = json.loads(js(window, "window.__cp.measure('protect-dialog', 'body:')"))
        js(window, "document.getElementById('protect-cancel').click()")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_in_a_low_window_every_dialog_scrolls_to_its_last_field_and_keeps_its_button_row_visible(tmp_path):
    """REQ-30 の不具合の直し：窓を 720×480 にしても、設定の画面のタブ・登録コマンドの一覧・機器の窓・確認の窓は、
    中をスクロールして一番下の欄まで見え、ボタンの行がいつも窓の中にある。"""
    write_ui_devices(tmp_path)
    out = run_ui_child(tmp_path, B_BODY)
    assert out["ready"] is True and out["window"][1] <= 520, out["window"]
    assert out["commands_edit_tab"] is True
    names = ["settings_display", "settings_connect", "settings_log", "settings_safety", "settings_credentials", "settings_commands",
             "settings_storage", "commands", "device", "protect"]
    for name in names:
        measured = out[name]
        assert measured["open"] is True, name
        assert measured["dialog_inside"] is True, (name, measured)  # 窓が、アプリの窓の高さを越えない
        assert measured["last_visible"] is True, (name, measured)  # 一番下までスクロールすると、最後の欄が見える
        assert measured["buttons_inside"] is True, (name, measured)  # ボタンの行が窓の中にある
    assert out["settings_display"]["scrollable"] is True  # 高さに入りきらないので、実際にスクロールしている
    assert out["protect"]["scrollable"] is True


LIMITS_BODY = """
def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        js(window, "document.getElementById('settings-open').click()")
        wait_for(window, "document.getElementById('settings-dialog').open === true && document.getElementById('display-font-size').value !== ''")
        js(window, "document.getElementById('settings-tab-ai').click()")
        wait_for(window, "document.getElementById('llm-profile-rows').children.length > 0")
        time.sleep(0.5)
        box = "document.getElementById('llm-limits-box')"
        out["box_exists"] = js(window, "!!" + box)
        out["box_visible"] = js(window, "!!" + box + " && " + box + ".getBoundingClientRect().height > 0")
        out["note"] = js(window, "document.getElementById('llm-limits-note').textContent")
        out["body_hidden"] = js(window, "document.getElementById('llm-limits-body').hidden")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_the_ai_tab_shows_the_limits_box_and_says_why_it_cannot_be_edited_before_the_profile_is_saved(tmp_path):
    """REQ-62：設定の窓の「AI」タブに「上限」の区切りが出る。まだ保存していないプロファイルでは、理由を出して押せない。
    縛り方の選択・保存・接続テストの後の読み直しの見た目は、持ち主の手での確認（動きは dom_scenarios/ai_profiles.js が見る）。"""
    out = run_ui_child(tmp_path, LIMITS_BODY)
    assert out["ready"] is True
    assert out["box_exists"] is True and out["box_visible"] is True
    assert "保存してから" in out["note"] and out["body_hidden"] is True  # REQ-81：保存は下の［保存］の1つ（上限だけの保存のボタンは無い）


C_BODY = """
def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        config = Path(sys.argv[2])
        first_run = sys.argv[3] == "first"
        wait_for(window, "document.getElementById('devices-pane').getBoundingClientRect().width > 0")
        time.sleep(0.5)
        out["start_width"] = js(window, "Math.round(document.getElementById('devices-pane').getBoundingClientRect().width)")
        if first_run:
            js(window, "(() => { const s = document.getElementById('devices-splitter'), p = document.getElementById('devices-pane');"
                       "const fire = (el, type, x) => el.dispatchEvent(new PointerEvent(type, {bubbles: true, button: 0, clientX: x, pointerId: 1}));"
                       "fire(s, 'pointerdown', p.getBoundingClientRect().right); fire(document, 'pointermove', 420); fire(document, 'pointerup', 420); })()")
            time.sleep(0.5)
            out["dragged_width"] = js(window, "Math.round(document.getElementById('devices-pane').getBoundingClientRect().width)")
            for _ in range(50):
                if config.exists() and "devices_pane_width = 420" in config.read_text("utf-8"):
                    break
                time.sleep(0.2)
            out["saved"] = config.exists() and "devices_pane_width = 420" in config.read_text("utf-8")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_dragging_the_splitter_changes_the_devices_width_and_the_next_start_opens_with_the_same_width(tmp_path):
    """REQ-30：機器一覧と端末の境目をドラッグすると幅が変わり、config.toml に書かれ、開き直しても同じ幅になる。"""
    from commandpilot.settings.config import load_config

    config = tmp_path / "base" / "config.toml"
    first = run_ui_child(tmp_path, C_BODY, str(config), "first")
    assert first["ready"] is True and first["start_width"] != 420  # 初めは既定（16em）
    assert first["dragged_width"] == 420 and first["saved"] is True
    assert load_config(config).comfort.devices_pane_width == 420
    second = run_ui_child(tmp_path, C_BODY, str(config), "second")
    assert second["start_width"] == 420  # 次の起動でも同じ幅で開く


D_BODY = """
def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        js(window, HELPERS)
        wait_for(window, "!!window.__cp.folderRow('別')")
        out["add_above_tree"] = js(window, "(() => { const a = document.getElementById('device-add'), t = document.getElementById('device-tree');"
                                           "return a.getBoundingClientRect().bottom <= t.getBoundingClientRect().top + 1; })()")
        js(window, "document.getElementById('device-add').click()")
        out["add_opens"] = wait_for(window, "document.getElementById('device-dialog').open === true")
        js(window, "document.getElementById('dev-cancel').click()")
        time.sleep(0.3)
        js(window, "window.__cp.folderRow('別').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, clientX: 40, clientY: 80}))")
        out["menu_open"] = wait_for(window, "!document.getElementById('folder-menu').hidden")
        out["menu_items"] = js(window, "Array.from(document.querySelectorAll('#folder-menu .cp-menu-item')).map(e => e.textContent).join('|')")
        js(window, "document.getElementById('folder-menu-add-device').click()")
        out["folder_add_device_opens"] = wait_for(window, "document.getElementById('device-dialog').open === true")
        out["folder_field"] = js(window, "document.getElementById('dev-folder').value")
        js(window, "document.getElementById('dev-cancel').click()")
        time.sleep(0.3)
        js(window, "window.__cp.folderRow('検証').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, clientX: 40, clientY: 60}))")
        js(window, "document.getElementById('folder-menu-add-folder').click()")
        out["folder_add_opens"] = wait_for(window, "document.getElementById('name-dialog').open === true")
        out["folder_add_prompt"] = js(window, "document.getElementById('name-prompt').textContent")
        js(window, "document.getElementById('name-cancel').click()")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_the_add_device_button_and_the_folder_right_click_menu_open_the_device_window_with_that_folder(tmp_path):
    """REQ-30：機器一覧の枠の上の「機器を足す」と、フォルダを右クリックしたメニューから、機器を足す画面が開く（フォルダの欄は、そのフォルダ）。"""
    write_ui_devices(tmp_path)
    out = run_ui_child(tmp_path, D_BODY)
    assert out["ready"] is True and out["add_above_tree"] is True and out["add_opens"] is True
    assert out["menu_open"] is True and out["menu_items"] == "この中に機器を追加|フォルダを追加|機器一覧を取り込む…|名前変更|削除|フォルダの設定（AI・承認）"
    assert out["folder_add_device_opens"] is True and out["folder_field"] == "別"
    assert out["folder_add_opens"] is True and "検証" in out["folder_add_prompt"]


E_BODY = """
def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        devices_file = Path(sys.argv[2])
        js(window, HELPERS)
        wait_for(window, "!!window.__cp.device('dev01')")
        time.sleep(0.5)
        # 機器を別のフォルダへ落とす → 確認の窓が開く。「やめる」なら変わらない
        out["over_prevented"] = js(window, "window.__cp.drag(window.__cp.device('dev01'), window.__cp.folderRow('別').parentNode)")
        out["confirm_open"] = wait_for(window, "document.getElementById('protect-dialog').open === true")
        out["apply_text"] = js(window, "document.getElementById('protect-apply').textContent")
        out["move_shown"] = js(window, "document.getElementById('protect-moves').textContent.includes('dev01')")
        before = devices_file.read_text("utf-8")
        js(window, "document.getElementById('protect-cancel').click()")
        time.sleep(0.8)
        out["unchanged_after_cancel"] = devices_file.read_text("utf-8") == before
        # 「移す」なら移って、機器一覧に出る
        js(window, "window.__cp.drag(window.__cp.device('dev01'), window.__cp.folderRow('別').parentNode)")
        wait_for(window, "document.getElementById('protect-dialog').open === true")
        js(window, "document.getElementById('protect-apply').click()")
        for _ in range(50):  # 機器一覧のファイルが書き換わる（移した）のを待つ
            if devices_file.read_text("utf-8") != before:
                break
            time.sleep(0.2)
        time.sleep(0.8)
        out["moved_in_tree"] = js(window, "Array.from(window.__cp.folderRow('別').parentNode.querySelectorAll('.cp-device')).map(e => e.dataset.name).includes('dev01')")
        # フォルダを自分の下へ落としても何も起きない
        out["self_drop_prevented"] = js(window, "window.__cp.drag(window.__cp.folderRow('検証'), window.__cp.folderRow('検証/下').parentNode)")
        time.sleep(0.5)
        out["self_drop_confirm_open"] = js(window, "document.getElementById('protect-dialog').open === true")
        out["self_drop_into_itself_prevented"] = js(window, "window.__cp.drag(window.__cp.folderRow('検証'), window.__cp.folderRow('検証').parentNode)")
        time.sleep(0.5)
        out["itself_confirm_open"] = js(window, "document.getElementById('protect-dialog').open === true")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_dragging_a_device_opens_the_confirm_window_and_moves_it_only_on_move_and_a_folder_cannot_go_into_itself(tmp_path):
    """REQ-30：機器を別のフォルダへドラッグすると確認の窓が開く。「やめる」なら変わらず、「移す」なら移って監査ログに残る。
    フォルダを自分の下（自分自身を含む）へ落としても何も起きない。"""
    from commandpilot.settings.devices.store import load_devices

    devices_file, audit_file = write_ui_devices(tmp_path)
    audit_before = audit_file.read_text("utf-8").count("\n")
    out = run_ui_child(tmp_path, E_BODY, str(devices_file))
    assert out["ready"] is True
    assert out["over_prevented"] is True and out["confirm_open"] is True and out["apply_text"] == "移す" and out["move_shown"] is True
    assert out["unchanged_after_cancel"] is True  # 「やめる」では、何も書かない
    assert out["moved_in_tree"] is True
    assert load_devices(devices_file).find_device("dev01").folder == ("別",)
    lines = [json.loads(line) for line in audit_file.read_text("utf-8").splitlines()][audit_before:]
    assert [(line["kind"], line["payload"]["place"], line["payload"]["before"], line["payload"]["after"]) for line in lines] == [
        ("protected_setting_changed", "device:dev01", "検証", "別")]  # 「移す」を押した1回だけ、監査ログに残る
    assert out["self_drop_prevented"] is False and out["self_drop_confirm_open"] is False
    assert out["self_drop_into_itself_prevented"] is False and out["itself_confirm_open"] is False
    assert load_devices(devices_file).folder(("検証", "下")) is not None  # フォルダは動いていない


MEMORY_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def wait_ready(window):
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-open')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def probe(window):
    shown = ""
    if wait_ready(window):
        window.evaluate_js("document.getElementById('settings-open').click()")
        time.sleep(0.5)
        window.evaluate_js("document.getElementById('settings-tab-storage').click()")
        for _ in range(50):
            time.sleep(0.2)
            shown = window.evaluate_js("document.getElementById('storage-mode-target').value + ' ' + document.getElementById('storage-mode-open').disabled") or ""
            if shown.startswith("memory"):
                break
    print("MODE", shown, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_memory_mode_window_shows_the_mode_writes_nothing_by_hand_and_removes_the_webview_folder_when_closed(tmp_path):
    """REQ-33：③で窓を開くと、保存のタブに「③ 閉じたら必ず忘れる」と出る。閉じたあと、画面の部品の置き場所（webview/）は消え、手元に機器一覧などは書かれない。"""
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.toml").write_text('schema_version = "1"\n[storage]\nmode = "memory"\n', encoding="utf-8")
    env = ui_env(base)
    done = subprocess.run([sys.executable, "-I", "-c", MEMORY_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "MODE memory true" in done.stdout, done.stdout  # REQ-88 件41：プルダウンが今のモード（保存しない）を選んだ状態で、［モードを変更］は押せない
    assert not (base / "webview").exists()  # ③は、閉じるときに置き場所を消す
    for name in ("devices.json", "credentials.toml", "commands.toml"):
        assert not (base / name).exists(), name
    assert not (base / "data" / "known_hosts.json").exists()


# ---- REQ-58：置き場所の欄 ----

PLACES_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-open')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    seen = ""
    if ready:
        time.sleep(0.5)
        window.evaluate_js("document.getElementById('settings-open').click()")
        time.sleep(0.5)
        window.evaluate_js("document.getElementById('settings-tab-storage').click()")
        measure = (
            "(() => { const el = document.querySelector('[data-place-path=data]');"
            " const label = document.querySelector('[data-place-row=data] .cp-place-label');"
            " const title = document.getElementById('places-title');"
            " return JSON.stringify({text: el.textContent, shown: !!title.offsetParent, over: el.scrollWidth > el.clientWidth,"
            " tall: el.getBoundingClientRect().height > label.getBoundingClientRect().height * 2}); })()"
        )
        for _ in range(50):
            time.sleep(0.2)
            seen = window.evaluate_js(measure) or ""
            if '"text":"/' in seen or '"text":"C:' in seen:
                break
    print("PLACES", seen, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_places_box_shows_and_a_very_long_path_wraps_without_going_sideways(tmp_path):
    """REQ-58：長い名前のデータの置き場所で起動し、「設定の覚え方」タブを開くと、置き場所の欄が見え、長いパスは横にはみ出さず複数行に折り返す。"""
    import json as _json

    base = tmp_path.joinpath(*(f"very-long-folder-name-for-wrapping-{i:02d}-" + "x" * 40 for i in range(6)))
    env = ui_env(base)
    done = subprocess.run([sys.executable, "-I", "-c", PLACES_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(row for row in done.stdout.splitlines() if row.startswith("PLACES "))
    seen = _json.loads(line[len("PLACES "):])
    assert seen["text"] == str(base / "data") and len(seen["text"]) > 250
    assert seen["shown"] is True  # 欄が見える
    assert seen["over"] is False  # 横にはみ出さない（scrollWidth <= clientWidth）
    assert seen["tall"] is True  # 複数の行に折り返している


# ---- REQ-45：AI に頼む欄 ----

AI_PANE_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def js(window, script):
    return window.evaluate_js(script)

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('ai-toggle')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    closed = right = width = None
    if ready:
        time.sleep(0.5)
        closed = js(window, "document.getElementById('ai-pane').hidden === true && getComputedStyle(document.getElementById('ai-pane')).display === 'none'")
        js(window, "document.getElementById('ai-toggle').click()")
        time.sleep(0.5)
        rect = "(() => { const t = document.getElementById('terminal').getBoundingClientRect(); const p = document.getElementById('ai-pane').getBoundingClientRect(); "
        right = js(window, rect + "return p.left >= t.right - 1; })()")
        width = js(window, "Math.round(document.getElementById('ai-pane').getBoundingClientRect().width)")
    print("AIPANE", ready, closed, right, width, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_ai_pane_is_closed_at_first_and_opens_to_the_right_of_the_terminal_at_360px(tmp_path):
    """REQ-45：最初は畳んでいる。「AI」を押すと端末の右に開き、幅は 360px。幅の引っぱり・見た目の崩れは持ち主の手での確認。"""
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", AI_PANE_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("AIPANE "))
    assert line == "AIPANE True True True 360", done.stdout


AI_ASK_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from commandpilot.gui import launch
from tests.terminal.test_session_open import FakeTelnetServer

server = FakeTelnetServer(b"", False)

def js(window, script):
    return window.evaluate_js(script)

ASK = '''(() => {
  window.__answers = 0;
  const api = window.pywebview.api;
  const original = api.ai_answer;
  api.ai_answer = (...args) => { window.__answers += 1; return original.apply(api, args); };
  window.commandpilot.receive({ type: 'ai_ask', gen: 1, id: 'q1', kind: 'approval', title: '承認が要ります', device: 'sw1', hostname: '', stage_label: '半自動',
    unit: '1手ごと', unit_note: '', commands: ['systemctl restart nginx'], send_texts: ['systemctl restart nginx'], reply_to: null, reply: null,
    lines: [{ label: '設定を変える', marks: [], opaque: false, danger_words: [], llm_judgment: '', reasons: [] }], heavy_read: false,
    need_reasons: ['設定を変えるため'], must_off: [], batch: false, binding_hash: 'h1',
    choices: [{ value: 'approve', label: '承認する（OK）' }, { value: 'decline', label: '断る' }] });
  return true;
})()'''

KEYS = '''(() => {
  const targets = [document.activeElement, document.querySelector('.xterm-helper-textarea'), document.getElementById('ai-ask-box')];
  for (const target of targets) {
    if (!target) continue;
    for (const key of ['Enter', ' ']) {
      for (const type of ['keydown', 'keypress', 'keyup']) target.dispatchEvent(new KeyboardEvent(type, { key, bubbles: true, cancelable: true }));
    }
  }
  const button = document.querySelector('#ai-ask-box button');
  if (button) button.click();
  return window.__answers;
})()'''

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('connect-form')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    connected = buttons = focused = answers = typing = held = released = None
    if ready:
        time.sleep(0.5)
        js(window, f"document.getElementById('kind').value = 'telnet'; document.getElementById('kind').dispatchEvent(new Event('change')); document.getElementById('host').value = '127.0.0.1'; document.getElementById('port').value = '{server.port}'; document.getElementById('connect-form').requestSubmit();")
        for _ in range(50):
            time.sleep(0.2)
            connected = js(window, "document.getElementById('status-main').textContent.startsWith('接続中')")
            if connected:
                break
        js(window, "document.getElementById('ai-toggle').click()")
        js(window, ASK)
        time.sleep(0.3)
        held = js(window, "[...document.querySelectorAll('#ai-ask-box button')].every(button => button.disabled)")  # 出した直後（REQ-46）：1秒は押せない形
        time.sleep(1.2)  # 1秒たって押せる形になってから、キーと作ったクリックでは答えにならないことを見る
        released = js(window, "[...document.querySelectorAll('#ai-ask-box button')].every(button => !button.disabled)")
        buttons = js(window, "document.querySelectorAll('#ai-ask-box button').length")
        focused = js(window, "!!document.activeElement && !!document.activeElement.closest('#ai-ask-box')")  # 承認のボタンにフォーカスが無い
        answers = js(window, KEYS)  # Enter・Space と、作ったクリックでは、答えを送らない
        js(window, "window.commandpilot.receive({ type: 'title', gen: 1, title: 'x - Telnet [AI 操作中]', ai_turn: true })")
        time.sleep(0.3)
        typing = js(window, "getComputedStyle(document.getElementById('ai-typing-badge')).display !== 'none' && document.getElementById('ai-typing-badge').textContent")
    print("AIASK", connected, buttons, focused, answers, typing, held, released, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_approval_buttons_have_no_focus_enter_and_space_do_not_approve_and_the_frame_shows_ai_typing(tmp_path):
    """REQ-45：承認の画面を出しても、承認のボタンにフォーカスが無い。Enter・Space の打鍵と、作ったクリックでは ai_answer が呼ばれない。
    AI の番の間は、端末の枠に「AI がコマンドを実行中」が出る。端末に Enter を打っている最中に承認が出る場面は、持ち主の手での確認。"""
    root = Path(__file__).resolve().parents[2]
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", AI_ASK_CHILD, str(SRC), str(root)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("AIASK "))
    assert line == "AIASK True 2 False 0 AI がコマンドを実行中 True True", done.stdout  # 出した直後は押せない形・1秒たつと押せる形（REQ-46）


LLM_TAB_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def js(window, script):
    return window.evaluate_js(script)

def wait_for(window, script, tries=60):
    value = None
    for _ in range(tries):
        time.sleep(0.2)
        try:
            value = js(window, script)
        except Exception:
            value = None
        if value:
            break
    return value

def probe(window):
    ready = wait_for(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-save-all')")
    out = []
    if ready:
        js(window, "document.getElementById('settings-open').click()")
        wait_for(window, "document.getElementById('display-font-size').value === '14'")
        js(window, "document.getElementById('settings-tab-ai').click()")
        wait_for(window, "document.querySelectorAll('#llm-profile-rows tr').length > 0")
        # 左右の列：一覧と、選んだプロファイルの欄。窓を開いただけでは、まだファイルは無い
        out.append(js(window, "document.querySelectorAll('#llm-profile-rows tr').length"))
        out.append(js(window, "(() => { const l = document.getElementById('llm-list-wrap').getBoundingClientRect(); const m = document.getElementById('llm-name').getBoundingClientRect(); return l.right <= m.left; })()"))
        # 形式を変えると欄が変わる（CLI は接続先を隠して CLI の場所を出す）
        before = js(window, "!document.querySelector('[data-llm-field=base_url]').hidden")
        js(window, "const s = document.getElementById('llm-api-format'); s.value = 'claude-code-cli'; s.dispatchEvent(new Event('change'))")
        after = js(window, "document.querySelector('[data-llm-field=base_url]').hidden && !document.querySelector('[data-llm-field=cli_path]').hidden && document.getElementById('llm-key-box').hidden")
        out += [before, after]
        js(window, "const s = document.getElementById('llm-api-format'); s.value = 'chat-completions'; s.dispatchEvent(new Event('change'))")
        # キーの入力欄は、保存のあとに空になる（保管庫は触らない：形の合わないキーを渡して、断られた後も空になることだけを見る）
        js(window, "document.getElementById('llm-key-input').value = 'short'")
        js(window, "document.getElementById('llm-key-save').click()")
        out.append(wait_for(window, "document.getElementById('llm-key-input').value === '' && document.getElementById('llm-message').textContent.length > 0"))
        out.append(js(window, "!document.getElementById('settings-save-all').hidden"))
    print("LLMTAB", ready, *out, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_ai_tab_has_the_list_and_the_editor_columns_the_fields_follow_the_format_and_the_key_field_empties(tmp_path):
    """REQ-57：設定の「AI」タブの左右の列・形式を変えると欄が変わる・キーの入力欄が保存の後に空になる・「役割の設定を保存」が見える。
    見た目（日本語の表示・欄の並び・色）と、本物の保管庫・本物の LLM は、持ち主の手での確認。窓を開いただけではファイルを作らないことは、シナリオとブリッジのテストが見る。"""
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", LLM_TAB_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("LLMTAB "))
    assert line == "LLMTAB True 1 True True True True True", done.stdout
    assert not (tmp_path / "base" / "llm-profiles.json").exists()  # 開いて見ただけ（保存の操作はしていない）


# ---- REQ-59：AI の欄の音声入力（マイクのボタンの位置・録音中の音量と秒・「直す前に戻す」）----
# 音声入力の状態の知らせは、画面へ届く知らせ（window.commandpilot.receive）を直に流して作る。本物の PartsPilot・マイク・LLM は使わない。

VOICE_UI_CHILD = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from commandpilot.gui import launch
from tests.terminal.test_session_open import FakeTelnetServer

server = FakeTelnetServer(b"", False)

def js(window, script):
    return window.evaluate_js(script)

def wait_for(window, script, tries=40):
    value = None
    for _ in range(tries):
        time.sleep(0.2)
        try:
            value = js(window, script)
        except Exception:
            value = None
        if value:
            break
    return value

STATE = '''((state, extra) => window.commandpilot.receive(Object.assign({ type: 'voice_state', seq: 1000 + (window.__seq = (window.__seq || 0) + 1),
  state, available: true, ready: state === 'idle', gen: 1, reason: '', message: '', button_mode: 'toggle', llm_correct: true }, extra || {})))'''

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('connect-form')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    out = {"ready": ready}
    if ready:
        time.sleep(0.5)
        js(window, f"document.getElementById('kind').value = 'telnet'; document.getElementById('kind').dispatchEvent(new Event('change')); document.getElementById('host').value = '127.0.0.1'; document.getElementById('port').value = '{server.port}'; document.getElementById('connect-form').requestSubmit();")
        out["connected"] = wait_for(window, "document.getElementById('status-main').textContent.startsWith('接続中')")
        js(window, "document.getElementById('ai-toggle').click()")
        time.sleep(1.0)  # 開いたときの voice_open の答え（PartsPilot が無い環境：使えない）が済んでから、知らせを流す
        out["hidden_when_unavailable"] = js(window, "document.getElementById('ai-voice').hidden")
        js(window, "(" + STATE + ")('idle')")
        time.sleep(0.3)
        out["shown"] = js(window, "!document.getElementById('ai-voice').hidden && getComputedStyle(document.getElementById('ai-voice')).display !== 'none'")
        out["position"] = js(window, '''(() => { const ask = document.getElementById('ai-ask'); const a = ask.getBoundingClientRect(); const b = document.getElementById('ai-voice').getBoundingClientRect();
          const send = document.getElementById('ai-start').getBoundingClientRect(); const frame = ask.closest('.pilot-chat-input').getBoundingClientRect();
          const p = document.getElementById('ai-pane').getBoundingClientRect(); const pad = parseFloat(getComputedStyle(ask).paddingRight);
          return { frame: b.left >= frame.left - 1 && b.right <= frame.right + 1 && b.top >= frame.top - 1 && b.bottom <= frame.bottom + 1 && send.left >= b.right - 1 && send.right <= frame.right + 1,
                   noText: b.left >= a.right - pad - 1 && send.left >= a.right - pad - 1, bottom: b.bottom > a.bottom - 40,
                   inside: b.right <= p.right + 1 && b.left >= p.left - 1, wide: b.width > 8 && b.height > 8 }; })()''')
        js(window, "(" + STATE + ")('recording')")
        time.sleep(1.4)
        out["recording"] = js(window, '''(() => { const shown = id => { const el = document.getElementById(id); return !el.hidden && getComputedStyle(el).display !== 'none'; };
          return { status: shown('ai-voice-status'), dot: shown('ai-voice-dot'), meter: shown('ai-voice-meter'), text: document.getElementById('ai-voice-text').textContent,
                   seconds: document.getElementById('ai-voice-seconds').textContent, red: document.getElementById('ai-voice').classList.contains('cp-ai-voice--recording') }; })()''')
        js(window, "window.commandpilot.receive({ type: 'voice_level', gen: 1, rms: 0.3 })")
        time.sleep(0.2)
        out["bar"] = js(window, "document.getElementById('ai-voice-meter-bar').getBoundingClientRect().width > 0")
        js(window, "(" + STATE + ")('transcribing')")
        js(window, "window.commandpilot.receive({ type: 'voice_text', gen: 1, id: 'v1', text: 'ショイント', correcting: true })")
        js(window, "(" + STATE + ")('correcting')")
        time.sleep(0.2)
        out["correcting_text"] = js(window, "document.getElementById('ai-voice-text').textContent")
        js(window, "window.commandpilot.receive({ type: 'voice_corrected', gen: 1, id: 'v1', text: 'show int', before: 'ショイント', changed: true, rejected: null })")
        js(window, "(" + STATE + ")('idle')")
        time.sleep(0.3)
        out["undo"] = js(window, '''(() => { const u = document.getElementById('ai-voice-undo'); const s = document.getElementById('ai-voice-status').getBoundingClientRect();
          return { shown: !u.hidden && getComputedStyle(u).display !== 'none', text: u.textContent, value: document.getElementById('ai-ask').value, below: s.top >= document.getElementById('ai-ask').getBoundingClientRect().bottom - 1 }; })()''')
        js(window, "document.getElementById('ai-voice-undo').click()")
        time.sleep(0.3)
        out["undone"] = js(window, "document.getElementById('ai-ask').value")
    print("VOICEUI", json.dumps(out, ensure_ascii=False), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_mic_button_sits_beside_the_request_field_shows_the_level_and_seconds_while_recording_and_the_undo_button(tmp_path):
    """REQ-59・REQ-86：PartsPilot が無い環境ではボタンは出ない。使えるとき、マイクのボタンは入力欄の枠の中の右下（送信の左）・入力した文字と重ならない・AI の欄の中。録音中は赤い印・音量・経過の秒が出る。
    LLM の直しの後は、小さく「直す前に戻す」が出て、押すと直す前の文字に戻る。本物のマイクの許可・本物の PartsPilot での録音は、持ち主の手での確認。"""
    import json as _json

    root = Path(__file__).resolve().parents[2]
    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", VOICE_UI_CHILD, str(SRC), str(root)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=150)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("VOICEUI "))
    out = _json.loads(line[len("VOICEUI "):])
    assert out["ready"] is True and out["connected"]
    assert out["hidden_when_unavailable"] is True  # PartsPilot が無い環境では、今と何も変わらない
    assert out["shown"] is True
    assert out["position"] == {"frame": True, "noText": True, "bottom": True, "inside": True, "wide": True}  # REQ-86：入力欄の枠の中の右下・マイクの左に送信・入力した文字と重ならない
    recording = out["recording"]
    assert recording["status"] and recording["dot"] and recording["meter"] and recording["red"] and recording["text"] == "録音中"
    assert recording["seconds"] in ("1 秒", "2 秒")
    assert out["bar"] is True and out["correcting_text"] == "LLM で補正中"
    assert out["undo"] == {"shown": True, "text": "補正前に戻す", "value": "show int", "below": True}
    assert out["undone"] == "ショイント"


LAYERS_CHILD = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def js(window, code):
    return window.evaluate_js(code)

def wait_ready(window):
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-open')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

VISIBLE = "(id => { const e = document.getElementById(id); const r = e.getBoundingClientRect(); return !e.hidden && e.checkVisibility() && r.width > 0 && r.height > 0; })"

def probe(window):
    out = {"ready": wait_ready(window)}
    if out["ready"]:
        time.sleep(0.5)
        out["summary"] = js(window, "document.querySelector('#connect-advanced > summary').textContent")
        out["note_closed"] = js(window, VISIBLE + "('connect-advanced-note')")
        js(window, "document.getElementById('connect-advanced').open = true")
        time.sleep(0.3)
        out["note_open"] = js(window, VISIBLE + "('connect-advanced-note')")
        out["note_text"] = js(window, "document.getElementById('connect-advanced-note').textContent")
        out["note_one_line"] = js(window, "(() => { const e = document.getElementById('connect-advanced-note'); return e.getBoundingClientRect().height < 2.5 * parseFloat(getComputedStyle(e).lineHeight || '16'); })()")
        js(window, "document.getElementById('settings-open').click()")
        time.sleep(0.8)
        js(window, "document.getElementById('settings-tab-safety').click()")
        time.sleep(0.3)
        out["button"] = js(window, VISIBLE + "('settings-open-folder-settings')")
        out["button_text"] = js(window, "document.getElementById('settings-open-folder-settings').textContent")
        out["intro"] = js(window, "document.getElementById('settings-safety-intro').textContent")
    print("LAYERSUI", json.dumps(out, ensure_ascii=False), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_main_window_says_this_connection_only_and_the_safety_tab_shows_the_open_folder_settings_button(tmp_path):
    """REQ-60：メインの窓の「今回の接続設定」を開くと、保存しない注記が1行で見える。設定の「安全」のタブに、説明の文と「フォルダの設定を開く…」のボタンが見える。
    折り返しの見え方・窓を重ねたときの見え方は、持ち主の手での確認。"""
    import json as _json

    env = ui_env(tmp_path / "base")
    done = subprocess.run([sys.executable, "-I", "-c", LAYERS_CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=150)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("LAYERSUI "))
    out = _json.loads(line[len("LAYERSUI "):])
    assert out["ready"] is True
    assert out["summary"] == "今回の接続設定"
    assert out["note_closed"] is False  # 閉じている間は見えない
    assert out["note_open"] is True and out["note_one_line"] is True
    assert "保存しません" in out["note_text"]
    assert out["button"] is True and out["button_text"] == "フォルダの設定を開く…"
    assert "全体の安全設定です" in out["intro"]


# ---- REQ-94：本物の窓で確かめる（件5・10・18・W4・W9）

REQ94_BODY = """
RECT = "(id => { const r = document.getElementById(id).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom].map(Math.round); })"

def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        js(window, HELPERS)
        wait_for(window, "!!window.__cp.device('dev01')")
        rect = lambda name: json.loads(js(window, "JSON.stringify(" + RECT + "('" + name + "'))"))
        # 件18：最初の大きさで、上の接続の欄が1行に収まる。W9：今回の接続設定を開いても［接続］が動かない
        out["width"] = js(window, "window.innerWidth")
        out["top_row"] = [rect(name) for name in ("kind", "host", "port", "username", "password", "connect", "connect-advanced", "open-log-folder", "ai-toggle")]
        before = rect("connect")
        js(window, "document.getElementById('connect-advanced').open = true")
        time.sleep(0.2)
        out["connect_stays"] = rect("connect") == before
        js(window, "document.getElementById('connect-advanced').open = false")
        # N1：長い機器名は名前だけが省略され、「に接続」はボタンの中に残る
        js(window, "window.__cp.device('dev01').click()")
        out["long_name"] = json.loads(js(window, "(() => { const b = document.getElementById('device-connect'); const [name, action] = b.children; const old = name.textContent;"
                                         " name.textContent = 'very-long-device-name-'.repeat(4); const r = e => e.getBoundingClientRect();"
                                         " const got = JSON.stringify({cut: name.scrollWidth > name.clientWidth, inside: r(action).right <= r(b).right && r(action).width > 20,"
                                         " middle: Math.abs((r(action).top + r(action).bottom) - (r(b).top + r(b).bottom)) <= 3, fits: r(b).right <= r(document.getElementById('devices-pane')).right, text: action.textContent}); name.textContent = old; return got; })()"))
        # 件5：右上の［設定］→ タブの順で、適用範囲と今の保存モードが出る
        js(window, "document.getElementById('settings-open').click()")
        time.sleep(0.5)
        js(window, "document.getElementById('settings-tab-commands').click()")
        out["places"] = wait_for(window, "document.getElementById('cmd-place').options.length >= 3")
        js(window, "document.getElementById('settings-tab-credentials').click()")
        time.sleep(0.5)
        out["cred_form"] = js(window, "!document.getElementById('cred-auth').disabled && document.getElementById('cred-message').textContent === ''")
        js(window, "document.getElementById('settings-close').click()")
        time.sleep(0.3)
        out["settings_closed"] = js(window, "!document.getElementById('settings-dialog').open")
        # W4：機器を追加を開いたとき、頭の「機器名」が見える
        window.resize(720, 480)
        time.sleep(0.8)
        js(window, "document.getElementById('device-add').click()")
        wait_for(window, "document.getElementById('device-dialog').open === true")
        time.sleep(0.4)
        out["device_dialog_top"] = js(window, "document.querySelector('#device-dialog .pilot-dialog-body').scrollTop")
        js(window, "document.getElementById('dev-cancel').click()")
        # 件10・W10：いちばん小さい窓で AI の欄を開くと、［×］と［送信］が窓の中にあり、端末が読める幅で残る。開け直しても、はみ出さない。広げると戻る
        js(window, "document.getElementById('ai-toggle').click()")
        time.sleep(0.5)
        narrow = lambda: {"width": js(window, "window.innerWidth"), "devices": rect("devices-pane"), "terminal": rect("terminal"), "close": rect("ai-close"), "send": rect("ai-start")}
        out["narrow"] = narrow()
        js(window, "document.getElementById('devices-open').click()")
        time.sleep(0.5)
        out["reopened"] = narrow()
        window.resize(1180, 780)
        wait_for(window, "window.innerWidth >= 1100")
        time.sleep(0.5)
        out["wide"] = narrow()
        # N4：低い窓（150% の倍率の 1180x780 と同じ中の大きさ）でも、依頼の欄と［送信］が、スクロールせずに入力の所の見える範囲にある
        window.resize(800, 500)
        wait_for(window, "window.innerWidth <= 820")
        time.sleep(0.5)
        js(window, "document.getElementById('ai-options').open = true; document.getElementById('ai-request').scrollTop = 0")
        time.sleep(0.2)
        out["low"] = {"box": rect("ai-request"), "ask": rect("ai-ask"), "send": rect("ai-start"),
                      "scrolls": js(window, "document.getElementById('ai-request').scrollHeight > document.getElementById('ai-request').clientHeight")}
        js(window, "document.getElementById('ai-options').open = false; document.getElementById('connect-advanced').open = true")
        time.sleep(0.4)
        out["low_advanced"] = {"height": js(window, "window.innerHeight"), "box": rect("ai-request"), "ask": rect("ai-ask"), "send": rect("ai-start")}
        js(window, "document.getElementById('connect-advanced').open = false")
        # N5：音声入力のパスの欄と［参照…］が横に並ぶ。AI タブのボタンの2つの並びの間が空いている
        js(window, "document.getElementById('settings-open').click()")
        time.sleep(0.5)
        js(window, "document.getElementById('settings-tab-voice').click()")
        time.sleep(0.2)
        out["voice_row"] = [rect("voice-cli"), rect("voice-choose-cli")]
        js(window, "document.getElementById('settings-tab-ai').click()")
        time.sleep(0.2)
        out["ai_rows"] = [rect("llm-delete"), rect("llm-export")]
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_the_top_row_fits_the_settings_tabs_are_filled_and_the_panes_fit_the_smallest_window(tmp_path):
    write_ui_devices(tmp_path)
    out = run_ui_child(tmp_path, REQ94_BODY)
    assert out["ready"] is True
    top = out["top_row"]
    assert all(box[1] < 30 and box[2] <= out["width"] for box in top), top  # どれも1行目で、窓の中
    assert all(left[2] <= right[0] for left, right in zip(top, top[1:], strict=False)), top  # 左から順に並び、重ならない
    assert out["connect_stays"] is True
    assert out["long_name"] == {"cut": True, "inside": True, "middle": True, "fits": True, "text": " に接続"}
    assert out["places"] is True and out["cred_form"] is True and out["settings_closed"] is True
    assert out["device_dialog_top"] == 0
    for name in ("narrow", "reopened", "wide"):
        state = out[name]
        assert state["close"][2] <= state["width"] and state["send"][2] <= state["width"], (name, state)
        assert state["terminal"][2] - state["terminal"][0] >= 220, (name, state)
    assert out["narrow"]["devices"][2] == 0  # 狭いので、機器一覧を自動でたたむ
    assert out["reopened"]["devices"][2] >= 160  # 利用者が開け直せる
    assert out["wide"]["devices"][2] > out["reopened"]["devices"][2], out  # 広げると、元の幅に戻る
    low = out["low"]
    assert low["scrolls"] is True, low  # 中がスクロールする低さで確かめている
    for state in (low, out["low_advanced"]):  # 後ろは「今回の接続設定」も開いたとき
        for part in ("ask", "send"):
            assert state["box"][1] <= state[part][1] and state[part][3] <= state["box"][3], (part, state)
    path, choose = out["voice_row"]
    assert path[2] < choose[0] and path[1] < choose[3] and choose[1] < path[3], out["voice_row"]
    assert abs((choose[3] - choose[1]) - (path[3] - path[1])) <= 4, out["voice_row"]  # ［参照…］が2行に割れない
    assert out["ai_rows"][1][1] - out["ai_rows"][0][3] >= 4, out["ai_rows"]
