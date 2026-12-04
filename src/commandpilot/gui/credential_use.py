"""機器の資格情報を、つなぐときに使う（REQ-23。ADR-0027 決定1・2）。機器から接続先を作る処理（device_request.py）の隣に置く。

設定の部品（settings/）は端末の部品を読めない（ADR-0004）ので、資格情報（settings/credentials）と端末の部品（terminal/）をつなぐのは
safety/connect/identity.py（ユーザー名・鍵ファイルの決め方と、SSH の認証の答えの包み。画面と CLI が共有する。REQ-34）と、この画面の部品。
この画面の部品に残るのは、機器から選んだ接続が資格情報をどう使うか（`CredentialUse`）。ログインの見張りへの指定（`LoginSpec`）を作る `build_login_spec` は、画面と CLI が共有するので `safety/connect/login_spec.py` へ移した（今の名前でもここから引ける）。
今までの名前（`CredentialLookup`・`identify_hop`・`wrap_prompts` など）も、ここから引ける。

- **ユーザー名・鍵ファイル**：機器の欄が先、無ければ資格情報のもの（機器ごとの上書き）。踏み台の各段も同じ
- **SSH の自動ログイン**：認証の順番は REQ-17 のまま（公開鍵 → パスワード → keyboard-interactive）。人に聞く関数のまとめ（`SshPrompts`）を包み、
  その段の資格情報にパスワードがあれば keyring から読んで返す。無い・読めないときは、今の小さな窓で人に聞く。パスフレーズは、使う鍵ファイルが
  資格情報の鍵ファイルと同じで、パスフレーズが保存されているときだけ返す。keyboard-interactive には保存したパスワードを自動では答えない
  （REQ-17 が、パスワードを keyboard-interactive へ自動で回す動きを止めて作られているため）。画面には打たない
- **Telnet・シリアルの自動ログイン**と**特権のパスワードの確認**：ログインの見張りへの指定（`LoginSpec`）を作る。聞く形は
  機器ごとの形と、フォルダごとの形（下へ引き継ぐ）を足す
- 資格情報の名前が一覧に無いときは、「資格情報『○○』がありません」と知らせて、自動ログインせずに人に任せる（つなぐのは止めない）

秘密は、keyring から読んで使うときだけ持つ。覚えない。例外の文・知らせに秘密は入れない。
"""

from __future__ import annotations

from dataclasses import dataclass

from commandpilot.safety.connect.identity import (  # 画面と CLI が共有する部分（REQ-34）。今までの名前でも引ける
    CredentialLookup,
    HopIdentity,
    Notify,
    SecretReader,
    StageCredential,
    identify_hop,
    wrap_prompts,
)
from commandpilot.safety.connect.login_spec import build_login_spec  # REQ-38：画面と CLI が共有するので safety/connect へ移した。今の名前でも引ける
from commandpilot.terminal.login_watch import LoginSpec

__all__ = ["CredentialLookup", "CredentialUse", "HopIdentity", "Notify", "SecretReader", "StageCredential", "build_login_spec",
           "identify_hop", "wrap_prompts"]


@dataclass(frozen=True)
class CredentialUse:
    """機器一覧から選んだ接続が、資格情報をどう使うか（`ConnectionRequest` に入れて、開く処理まで運ぶ）。秘密そのものは持たない。

    - `stages`：SSH の段ごと（踏み台 → 機器）の資格情報。段の数と同じ長さ
    - `login`：ログインの見張りへの指定（資格情報が無ければ None）
    - `read`：keyring から秘密を読む関数（使うときだけ読む）
    - `notices`：資格情報が見つからないときの知らせの文（画面の帯に出す）
    """

    stages: tuple[StageCredential, ...] = ()
    login: LoginSpec | None = None
    read: SecretReader | None = None
    notices: tuple[str, ...] = ()
