"""ホスト鍵の記録を書く中核：受け入れ・受け入れ直し・自動許可・記録を消す、と、段をたどる確かめ（REQ-34。ADR-0013 決定1・ADR-0027 決定6・ADR-0022）。

もとは gui/bridge.py の中で ``terminal/host_key_accept.py``（known_hosts.json を書く口）を呼んでいた。画面（gui/bridge.py）と CLI（cli/hostkeys_cmd.py）が、
**同じこの口**を呼ぶ。書く口を import してよいのは、ここと取り込みの中核（safety/transfer/importing.py）だけ。この中核を import してよいのは、画面と
cli/hostkeys_cmd.py だけ（tests/test_host_key_accept_rules.py が見張る）。flows・parts・tools・pilot_call・ほかの CLI のファイルは import しない。

- **人が確かめた印（``Confirmed``）が要る**：受け入れ・受け入れ直し・消す は、印が無ければ何も書かずに断る（``HostKeyOperationError`` の ``confirmation_required``）。
  印を作る口は safety/protected/confirmed.py の ``human_confirmed``（画面は確認の窓を押した後、CLI は端末で人が打った答えを比べたあとだけ）
- **先に監査ログ、そのあとファイル**：監査ログに書けなければ（場所が無い・鎖が切れている・書けない）、記録は書かない・消さない。
  監査ログの記録の中身は、画面が今まで書いていたものと同じ（入口だけが画面と CLI で違う）
- 自動許可（``auto_accept_changed``）は、人の確かめを要さない（人が前もって決めた設定。保護された設定の確認を通ったもの）。記録を差し替えるだけで、初めての鍵には効かない
- 段をたどる確かめ（``probe``）はシェルを開かず何も送らない。踏み台の段にはログインする（認証の答えは呼ぶ側が渡す。パスワードは持たない）
"""

from __future__ import annotations

from pathlib import Path

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected.confirmed import Confirmed, is_confirmed
from commandpilot.terminal.host_key_accept import accept_host_key, remove_host_key, replace_host_key
from commandpilot.terminal.known_hosts import KnownHost, load_known_hosts
from commandpilot.terminal.ssh_errors import ChangedHostKey, UnknownHostKey
from commandpilot.terminal.ssh_open import SshPrompts, SshTarget, probe_host_keys

__all__ = ["HostKeyOperationError", "accept", "auto_accept_changed", "list_records", "probe", "remove", "replace"]

NOT_CONFIRMED = "人が確認していないので、書き込んでいません（確認用の文字を入力するか、確認ダイアログで承認したときだけ書き込めます）"


class HostKeyOperationError(Exception):
    """書けない。``code`` は理由の種類（confirmation_required・audit_unavailable）。文は利用者向け（鍵・指紋は入れない）。
    監査ログに書けない（``AuditError``）・記録のファイルを読めない書けない（``KnownHostsError``）は、そのまま出る。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _need_confirmed(confirmed: Confirmed | None) -> None:
    if not is_confirmed(confirmed):
        raise HostKeyOperationError("confirmation_required", NOT_CONFIRMED)


def _need_audit(audit: AuditLog | None, message: str) -> AuditLog:
    if audit is None:
        raise HostKeyOperationError("audit_unavailable", message)
    return audit


def list_records(known_hosts: Path) -> tuple[KnownHost, ...]:
    """記録の一覧（ホスト:ポートの順）。読むだけ。壊れていれば ``KnownHostsError``。"""
    records = load_known_hosts(known_hosts)
    return tuple(sorted(records.hosts.values(), key=lambda item: item.target))


def probe(target: SshTarget, *, known_hosts: Path, prompts: SshPrompts | None = None) -> UnknownHostKey | ChangedHostKey | None:
    """段をたどって、記録の無い段か記録と違う段を最初の1つだけ見つける（シェルは開かず、何も送らない）。全部記録と同じなら None。"""
    return probe_host_keys(target, known_hosts=known_hosts, prompts=prompts)


def accept(known_hosts: Path, unknown: UnknownHostKey, audit: AuditLog | None, *, confirmed: Confirmed | None) -> KnownHost:
    """人が指紋を確かめた「知らない鍵」を記録する。監査ログに host_key_accepted を書いてから、記録を書く。"""
    _need_confirmed(confirmed)
    log = _need_audit(audit, "監査ログの保存先が決まっていないので、SSH ホストキーは登録していません")

    def write(record: KnownHost) -> None:
        log.record("host_key_accepted", target=record.target, device=record.device,
                   key_type=record.key_type, fingerprint=record.fingerprint)

    return accept_host_key(known_hosts, unknown, audit=write)


def replace(known_hosts: Path, changed: ChangedHostKey, audit: AuditLog | None, *, confirmed: Confirmed | None) -> KnownHost:
    """人が古い指紋と新しい指紋を確かめて機器の名前を打った「違う鍵」を、新しい鍵に差し替える。監査ログに host_key_replaced を書いてから、記録を書く。"""
    _need_confirmed(confirmed)
    log = _need_audit(audit, "監査ログの保存先が決まっていないので、SSH ホストキーは再登録していません")
    label = changed.stage.label()

    def write(old: KnownHost, new: KnownHost) -> None:
        log.record("host_key_replaced", target=new.target, device=new.device, key_type=new.key_type,
                   fingerprint=new.fingerprint, old_key_type=old.key_type, old_fingerprint=old.fingerprint, stage=label)

    return replace_host_key(known_hosts, changed, audit=write)


def auto_accept_changed(known_hosts: Path, changed: ChangedHostKey, audit: AuditLog | None, *, in_device_list: bool) -> KnownHost:
    """ホスト鍵の自動許可（保護された設定でオンにした値）で、違う鍵を差し替える。監査ログに host_key_auto_accepted を書いてから、記録を書く。
    初めての鍵には使えない（``ChangedHostKey`` だけを受ける）。人の確かめは要らない（人が前もって決めた設定）。"""
    log = _need_audit(audit, "監査ログの保存先が決まっていないので、SSH ホストキーは自動で受け入れていません")
    label = changed.stage.label()

    def write(old: KnownHost, new: KnownHost) -> None:
        log.record("host_key_auto_accepted", target=new.target, device=new.device, key_type=new.key_type,
                   fingerprint=new.fingerprint, old_key_type=old.key_type, old_fingerprint=old.fingerprint,
                   stage=label, in_device_list=in_device_list)

    return replace_host_key(known_hosts, changed, audit=write)


def remove(known_hosts: Path, record: KnownHost, audit: AuditLog | None, *, confirmed: Confirmed | None) -> KnownHost:
    """人が機器の名前を打って確かめた記録を消す（CLI の ``hostkeys remove``。画面には無い）。監査ログに host_key_removed を書いてから消す。
    見せたあとに記録が変わっていたら（指紋が違えば）消さない（``KnownHostsError``）。"""
    _need_confirmed(confirmed)
    log = _need_audit(audit, "監査ログの保存先が決まっていないので、SSH ホストキーの登録は削除していません")

    def write(have: KnownHost) -> None:
        log.record("host_key_removed", target=have.target, device=have.device, key_type=have.key_type,
                   fingerprint=have.fingerprint)

    return remove_host_key(known_hosts, record.target, record.fingerprint, audit=write)
