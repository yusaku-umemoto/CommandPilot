"""人がホスト鍵を受け入れる口と、受け入れ直す口・消す口（REQ-17・REQ-25・REQ-34。ADR-0013 決定1・ADR-0027 決定6）。known_hosts.json に書くのは、このモジュールだけ。

**人の操作から呼ぶためのもの**（確認の画面と、CLI の TTY の確かめが使う。REQ-19・20・25・34）。AI・CLI の引数・依頼のファイルからは呼べない：

- CLI の引数で受け入れる口を作らない（CLI は TTY で人が打った答えを比べたあとにだけ、ホスト鍵の中核（safety/hostkeys/operations.py）を通して呼ぶ）
- `cli`・`flows`・`parts`・`tools`・`pilot_call` からこのモジュールを import しない。import してよいのは、ホスト鍵の中核（safety/hostkeys/operations.py。人が確かめた印が
  要る）と、取り込みの中核（safety/transfer/importing.py）だけ（`tests/test_host_key_accept_rules.py` が見張る）
- `terminal/__init__.py` ほか、ほかのモジュールからも出さない（遠回りに呼べてしまうため）

受け入れの口（`accept_host_key`）に渡すのは「知らない鍵」の例外（`UnknownHostKey`）。受け取った指紋・鍵・機器名を記録する。
同じホスト:ポートに記録が既にあるとき：同じ鍵なら何もしない。違う鍵なら断る（受け入れの口は差し替えない）。

差し替えの口（`replace_host_key`）に渡すのは「違う鍵」の例外（`ChangedHostKey`。断るときに取り直した今の鍵を持っている）。
画面が、古い鍵と新しい鍵の指紋を並べて見せ、人が機器の名前を打って一致したあとだけ呼ぶ。鍵を取ってから記録を読み直し、記録の指紋が
断ったときの「古い指紋」と同じときだけ差し替える（違えば断る）。ホスト鍵の自動許可（REQ-25）も、この口で差し替える。

取り込みの口（`add_imported_host_keys`。REQ-32）：設定の書き出しファイルを取り込むときに、**手元に無いホスト:ポートの記録だけ**を足す。違う鍵は
書き換えず手元のまま残す（書き換える口は `replace_host_key` だけ）。呼べるのは、画面と、取り込みの中核（safety/transfer/importing.py）だけ。

書き方は devices.json と同じ：同じフォルダの一時ファイルに書いて fsync し、置き換える。同じプロセスの中では鍵を取ってから読み直して書く。

監査ログ（REQ-24）：新しく記録するときは、known_hosts.json を書く前に `audit`（記録する KnownHost を受け取る関数。画面が
監査ログの `host_key_accepted` を書く関数を渡す）を呼ぶ。`audit` が例外を投げたら、そのまま外へ出し、known_hosts.json は書かない
（記録された鍵は必ず監査に残る）。同じ鍵の記録が既にあるとき・違う鍵で断るときは呼ばない。端末の層は安全の層（監査ログ）を知らない
（依存の向きは安全 → 端末。ADR-0004）ので、書く関数は必須の引数にして渡してもらう（既定値を付けない。渡し忘れると呼べない）。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from commandpilot.settings.storage import memory
from commandpilot.terminal.known_hosts import KnownHost, KnownHosts, KnownHostsError, load_known_hosts, to_data
from commandpilot.terminal.ssh_errors import ChangedHostKey, UnknownHostKey

_WRITE_LOCK = threading.Lock()


def accept_host_key(path: Path, unknown: UnknownHostKey, *, audit: Callable[[KnownHost], None],
                    now: Callable[[], datetime] | None = None) -> KnownHost:
    """人が指紋を確かめた「知らない鍵」を `path`（known_hosts.json）に記録して、記録を返す。

    記録のファイルが壊れていれば `KnownHostsError`（書かない）。同じホスト:ポートに違う鍵の記録があれば
    `KnownHostsError`（差し替えない）。同じ鍵の記録が既にあれば、書き換えずにその記録を返す（`audit` も呼ばない）。
    新しく記録するときは、書く前に `audit(記録)` を呼ぶ。`audit` が失敗したら、その例外を出して書かない。
    """
    if not isinstance(unknown, UnknownHostKey):
        raise TypeError("受け入れるのは UnknownHostKey の例外だけ")
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("受け入れた日時はタイムゾーン付きにする")
    info = unknown.host_key
    target = unknown.target
    with _WRITE_LOCK:
        current = load_known_hosts(path)  # 鍵を取ってから読み直す
        have = current.get(target)
        if have is not None:
            if (have.key_type, have.key_base64) == (info.key_type, info.key_base64):
                return have
            raise KnownHostsError(
                f'{path}: "{target}" には別の SSH ホストキーが登録されています。再登録はしません'
                "（SSH ホストキーが正当に変更された場合は、その項目を削除すると次の接続で改めて確認できます）")
        record = KnownHost(target=target, key_type=info.key_type, key_base64=info.key_base64,
                           fingerprint=info.fingerprint, accepted_at=moment, device=unknown.device_name)
        audit(record)  # 先に監査ログへ。失敗したら例外のまま出て、下の書き込みに進まない
        _write(path, KnownHosts({**current.hosts, target: record}))
    return record


def replace_host_key(path: Path, changed: ChangedHostKey, *, audit: Callable[[KnownHost, KnownHost], None],
                     now: Callable[[], datetime] | None = None) -> KnownHost:
    """「違う鍵」で断った機器の記録を、断るときに取り直した新しい鍵に差し替えて、新しい記録を返す。

    記録の指紋が `changed` の古い指紋と同じときだけ差し替える（記録が無い・変わっている・新しい鍵を取り直せていないときは
    `KnownHostsError`）。記録がすでに新しい鍵なら、何も書かずにその記録を返す（`audit` も呼ばない）。
    書く前に `audit(古い記録, 新しい記録)` を呼ぶ。`audit` が例外を投げたら、そのまま出して書かない。
    """
    if not isinstance(changed, ChangedHostKey):
        raise TypeError("差し替えるのは ChangedHostKey の例外だけ")
    info = changed.host_key
    if info is None:
        raise KnownHostsError("現在の SSH ホストキーを取得し直せなかったため、再登録しません。もう一度接続してください")
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("受け入れた日時はタイムゾーン付きにする")
    target = changed.target
    with _WRITE_LOCK:
        current = load_known_hosts(path)  # 鍵を取ってから読み直す
        have = current.get(target)
        if have is None:
            raise KnownHostsError(f'{path}: "{target}" の登録がありません。再登録ではなく、初めての SSH ホストキーとして受け入れてください')
        if (have.key_type, have.key_base64) == (info.key_type, info.key_base64):
            return have  # もう差し替わっている
        if have.fingerprint != changed.expected_fingerprint:
            raise KnownHostsError(f'{path}: "{target}" の記録が、断ったときと変わっています。差し替えません。もう一度接続してください')
        record = KnownHost(target=target, key_type=info.key_type, key_base64=info.key_base64,
                           fingerprint=info.fingerprint, accepted_at=moment,
                           device=changed.device_name if changed.device_name is not None else have.device)
        audit(have, record)  # 先に監査ログへ。失敗したら例外のまま出て、下の書き込みに進まない
        _write(path, KnownHosts({**current.hosts, target: record}))
    return record


def remove_host_key(path: Path, target: str, expected_fingerprint: str, *, audit: Callable[[KnownHost], None]) -> KnownHost:
    """人が機器の名前を打って確かめた、ホスト鍵の記録1件を消して、消した記録を返す（REQ-34。``hostkeys remove``）。

    消すと、そのホスト:ポートの次の接続は「初めての鍵」になり、人が受け入れ直すことになる（「鍵が変わった」警告が働かなくなる安全を下げる操作）。
    鍵を見せたあとに記録を読み直し、記録の指紋が見せた指紋（``expected_fingerprint``）と同じときだけ消す
    （記録が無い・変わっているときは ``KnownHostsError``）。消す前に ``audit(消す記録)`` を呼ぶ。``audit`` が例外を投げたら、
    そのまま出して消さない（消した記録は必ず監査に残る）。
    """
    with _WRITE_LOCK:
        current = load_known_hosts(path)  # 見せてから読み直す
        have = current.get(target)
        if have is None:
            raise KnownHostsError(f'{path}: "{target}" の記録がありません')
        if have.fingerprint != expected_fingerprint:
            raise KnownHostsError(f'{path}: "{target}" の登録内容が、表示したときと変わっています。削除しません。もう一度確認してください')
        audit(have)  # 先に監査ログへ。失敗したら例外のまま出て、下の書き込みに進まない
        _write(path, KnownHosts({key: value for key, value in current.hosts.items() if key != target}))
    return have


@dataclass(frozen=True)
class ImportedHostKeys:
    """取り込みの結果。``added`` は足した記録、``different`` は手元と違う鍵があるので手元のまま残した（手元の記録, ファイルの記録）、
    ``same`` は手元に同じ鍵があった記録のホスト:ポート。"""

    added: tuple[KnownHost, ...] = ()
    different: tuple[tuple[KnownHost, KnownHost], ...] = ()
    same: tuple[str, ...] = ()


def add_imported_host_keys(path: Path, imported: Mapping[str, KnownHost], *,
                           audit: Callable[[KnownHost], None]) -> ImportedHostKeys:
    """設定の取り込み（REQ-32）で、**手元に無いホスト:ポートの記録だけ**を足す。人が取り込みの確認で確かめたあとに呼ぶ（確認の窓・CLI の TTY の確かめ）。

    手元に同じホスト:ポートの記録があるとき：同じ鍵なら何もしない。違う鍵なら**書き換えず**、手元のまま残して結果に入れる
    （受け入れ直しは `replace_host_key`、機器の名前を打つ確かめだけ。ADR-0027 決定6）。手元にあってファイルに無い記録は消さない。
    1件ずつ、書く前に `audit(記録)` を呼ぶ（初めての鍵の受け入れと同じ。`audit` が例外を投げたら、そのまま出して、その記録は書かない。
    それより前の記録は書いてある）。記録のファイルが壊れていれば `KnownHostsError`（書かない）。
    """
    added: list[KnownHost] = []
    different: list[tuple[KnownHost, KnownHost]] = []
    same: list[str] = []
    with _WRITE_LOCK:
        current = load_known_hosts(path)
        hosts = dict(current.hosts)
        try:
            for target, record in imported.items():
                have = hosts.get(target)
                if have is None:
                    audit(record)  # 先に監査ログへ。失敗したら例外のまま出て、この記録は書かない
                    hosts[target] = record
                    added.append(record)
                elif (have.key_type, have.key_base64) == (record.key_type, record.key_base64):
                    same.append(target)
                else:
                    different.append((have, record))
        finally:
            # 監査ログに書けた記録を、1回で書く（1件ずつ書き直すと、件数が多いときに時間が2乗で増える）。途中で監査ログが失敗したときも、書けた分は書く
            if added:
                _write(path, KnownHosts(dict(hosts)))
    return ImportedHostKeys(tuple(added), tuple(different), tuple(same))


def _write(path: Path, known: KnownHosts) -> None:
    text = json.dumps(to_data(known), ensure_ascii=False, indent=2) + "\n"
    tmp_name: str | None = None
    try:
        if memory.is_placed(path):  # モード②③（REQ-33）：手元に書かず、メモリへ
            memory.write(path, text.encode("utf-8"))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise KnownHostsError(f"{path}: 書けません（{exc.strerror or type(exc).__name__}）") from None
    except BaseException:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise
