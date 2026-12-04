"""ログインの見張りへの指定（``LoginSpec``）を、機器と資格情報から作る（REQ-23。ADR-0027 決定1・2）。

もとは ``gui/credential_use.py`` にあった。画面（``gui/device_request.py``）と CLI（``tools/open_device.py``。REQ-38）が共有するので、ここへ移した
（``gui/credential_use.py`` は、今の名前でここから引けるように残している）。

- Telnet・シリアル：自動ログイン（ユーザー名・パスワード）と特権のパスワードの確認。聞く形は最初から持つ形に、フォルダごと・機器ごとの形を足す
- SSH：認証は接続の手続きの中で済むので、自動ログインはせず、特権のパスワードの確認だけ（特権のパスワードを持つときだけ）
- 資格情報が無ければ、作らない（None）

秘密は、keyring から読んで使うときだけ持つ（``read`` を呼ぶ関数だけを渡す）。覚えない。
"""

from __future__ import annotations

from commandpilot.safety.connect.identity import HopIdentity, SecretReader
from commandpilot.settings.credentials.book import AUTH_PASSWORD, TYPE_ENABLE, TYPE_LOGIN
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList
from commandpilot.terminal.login_watch import LoginSpec


def build_login_spec(devices: DeviceList, device: Device, identity: HopIdentity, read: SecretReader) -> LoginSpec | None:
    """ログインの見張りへの指定。資格情報があるときだけ作る（無ければ None）。"""
    credential = identity.credential
    if credential is None:
        return None
    name = credential.name
    read_password = (lambda: read(name, TYPE_LOGIN)) if credential.auth == AUTH_PASSWORD else None
    read_enable = (lambda: read(name, TYPE_ENABLE)) if credential.has_enable else None
    if device.kind == model.KIND_SSH:
        if read_enable is None:
            return None
        return LoginSpec(credential=name, read_enable=read_enable, auto=False)
    prompts = devices.effective_login_prompts(device)
    return LoginSpec(credential=name, username=identity.username, read_password=read_password, read_enable=read_enable,
                     username_patterns=prompts.username, password_patterns=prompts.password, auto=True)


__all__ = ["build_login_spec"]
