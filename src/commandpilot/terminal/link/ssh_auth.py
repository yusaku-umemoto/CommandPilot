"""SSH の認証（ADR-0007 決定1）：公開鍵・パスワード・keyboard-interactive。CommandPilot が書いた（写し元に無い）。

paramiko の `auth_strategy`（公開の口）に渡す `SshAuth` を作る。認証の順番は次のとおり。

1. 試す方式が1つでもあるとき（鍵ファイル・パスワードを答える関数・keyboard-interactive の答えを返す関数のどれか）は、
   `none` を送らずに 2. から始める（Cisco IOSv は `none` を断ったあと、その場で接続を切るため）
2. 鍵ファイルがあれば公開鍵 → パスワードがあればパスワード → keyboard-interactive の関数があれば keyboard-interactive
   （機器が最初に出している方式の一覧は分からないので、まず試す。ある方式が断られて機器が方式の一覧を返したら
   〔`BadAuthenticationType`〕、その一覧に無い方式は飛ばす。一部だけ通って機器が次の方式を求めたら、それで続ける）
3. 入れなかったときは、接続がまだ生きていれば最後に `none` を1回だけ送る（`none` を受け入れる機器ならそのまま入れる。
   試す方式が1つも無いときは、ここで初めて送ることになる）。`none` は試した方式の一覧に入れない
4. それでも入れなかったら `AuthFailed`（試した方式だけを持つ。機器が「受け付けない」と一覧を返した方式は試した方式に数えない）

paramiko のパスワードの自動の切り替え（パスワードを keyboard-interactive の質問へ勝手に送る）は使わない（`fallback=False`）。
鍵は使うときに読む。ssh-agent は使わない。種類は ed25519・ECDSA・RSA だけ。パスフレーズは1回だけ聞く。

パスワード・パスフレーズ・答えは、使ったら持たない（`forget`）。例外の文・`repr` に入れない。機器から来た質問の文は
信用しないデータで、呼ぶ側の関数にだけ渡す（例外の文には入れない）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import paramiko
from paramiko.auth_strategy import AuthStrategy
from paramiko.ssh_exception import BadAuthenticationType

METHOD_PUBLICKEY: Final = "publickey"
METHOD_PASSWORD: Final = "password"
METHOD_KEYBOARD_INTERACTIVE: Final = "keyboard-interactive"
METHODS: Final = (METHOD_PUBLICKEY, METHOD_PASSWORD, METHOD_KEYBOARD_INTERACTIVE)

KEY_TYPES: Final = (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey)

# 公開鍵が使えなかった理由（文にそのまま入れる。値は入れない）
KEY_UNREADABLE: Final = "秘密鍵ファイルを読み取れない"
KEY_UNSUPPORTED: Final = "対応していない秘密鍵の種類（ed25519・ECDSA・RSA のみ）"
KEY_NO_PASSPHRASE: Final = "パスフレーズが答えられなかった"
KEY_WRONG_PASSPHRASE: Final = "パスフレーズが合わない"


@dataclass(frozen=True)
class Question:
    """keyboard-interactive で機器が出した質問1つ。`echo` は打った文字を見せてよいか。"""

    text: str
    echo: bool


PasswordGetter = Callable[[], "str | None"]
PassphraseGetter = Callable[[str], "str | None"]  # 鍵ファイルのパスを受ける
InteractiveHandler = Callable[[str, str, "tuple[Question, ...]"], "Sequence[str] | None"]  # 名前・説明・質問の並び


class AuthFailed(paramiko.AuthenticationException):
    """全部の方式が断られた（試せる方式が無かったときも）。`tried` は試した方式、`key_problem` は公開鍵が使えなかった理由。"""

    def __init__(self, tried: Sequence[str], key_problem: str | None = None) -> None:
        self.tried: tuple[str, ...] = tuple(tried)
        self.key_problem = key_problem
        super().__init__("認証に失敗した")

    def describe(self) -> str:
        """人が読む文（試した方式と、公開鍵が使えなかった理由だけ。入力した値は入らない）。"""
        tried = "・".join(self.tried) if self.tried else "試せる方式がなかった"
        text = f"認証に失敗した（試した方式：{tried}）"
        if self.key_problem:
            text += f"。公開鍵：{self.key_problem}"
        return text


class _InteractiveRefused(paramiko.SSHException):
    """keyboard-interactive の答えを呼ぶ側が返さなかった（None・数が合わない・関数の失敗）。"""


class SshAuth(AuthStrategy):
    """1つの接続の認証。`connect(auth_strategy=…)` に渡す。使い終わったら `forget` で持っている関数を放す。"""

    def __init__(self, username: str, *, key_file: Path | None = None, password_getter: PasswordGetter | None = None,
                 passphrase_getter: PassphraseGetter | None = None,
                 interactive_handler: InteractiveHandler | None = None) -> None:
        super().__init__(ssh_config=None)
        self.username = username
        self._key_file = key_file
        self._password_getter = password_getter
        self._passphrase_getter = passphrase_getter
        self._interactive_handler = interactive_handler
        self._key_problem: str | None = None

    def __repr__(self) -> str:
        return f"SshAuth(key_file={self._key_file is not None}, password={self._password_getter is not None}, " \
               f"interactive={self._interactive_handler is not None})"

    def forget(self) -> None:
        """パスワード・パスフレーズ・答えを返す関数を放す（認証が済んだら呼ぶ）。"""
        self._password_getter = None
        self._passphrase_getter = None
        self._interactive_handler = None

    def get_sources(self):  # AuthStrategy の決まり。順番を自分で決めるので `authenticate` を作り直している
        return iter(())

    # ---------------------------------------------------------------- 認証

    def authenticate(self, transport: paramiko.Transport) -> tuple[str, ...]:
        """認証する。成功したら試した方式を返し、全部断られたら `AuthFailed`。"""
        allowed: set[str] | None = None  # 機器が受け付ける方式。分からないうちは None（全部試す）
        tried: list[str] = []
        for method in self._plan():
            if allowed is not None and method not in allowed:
                continue
            outcome = self._attempt(method, transport)
            if outcome is _SKIPPED:
                continue  # 試せなかった（パスワードを答えられなかった・鍵が読めなかった）
            if isinstance(outcome, _Refused):
                allowed = set(outcome.allowed)  # 「その方式は受け付けない」：機器が出した一覧に無い方式は飛ばす
                continue
            tried.append(method)
            if outcome is _FAILED:
                continue
            if not outcome:
                return tuple(tried)  # 空 = 成功
            allowed = set(outcome)  # 一部だけ通った：機器が次に求める方式で続ける
        if self._try_none(transport):
            return tuple(tried)  # `none` で入れた（`none` は試した方式に入れない）
        raise AuthFailed(tried, self._key_problem)

    def _plan(self) -> tuple[str, ...]:
        steps: list[str] = []
        if self._key_file is not None:
            steps.append(METHOD_PUBLICKEY)
        if self._password_getter is not None:
            steps.append(METHOD_PASSWORD)
        if self._interactive_handler is not None:
            steps.append(METHOD_KEYBOARD_INTERACTIVE)
        return tuple(steps)

    def _try_none(self, transport: paramiko.Transport) -> bool:
        """最後に `none` を1回送る（接続が生きているときだけ）。入れたら True。断られた・接続が失敗したら False。"""
        try:
            if not transport.is_active():
                return False
            return not transport.auth_none(self.username)  # 空 = 成功
        except (paramiko.SSHException, OSError, EOFError):
            return False

    def _attempt(self, method: str, transport: paramiko.Transport):
        if method == METHOD_PUBLICKEY:
            return self._attempt_publickey(transport)
        if method == METHOD_PASSWORD:
            return self._attempt_password(transport)
        return self._attempt_interactive(transport)

    def _attempt_password(self, transport: paramiko.Transport):
        getter = self._password_getter
        password = getter() if getter is not None else None
        if not password:
            return _SKIPPED
        try:
            return transport.auth_password(self.username, password, fallback=False)
        except BadAuthenticationType as exc:
            return _Refused(exc.allowed_types)
        except paramiko.AuthenticationException:
            return _FAILED
        finally:
            del password

    def _attempt_publickey(self, transport: paramiko.Transport):
        key = self._load_key()
        if key is None:
            return _SKIPPED
        try:
            return transport.auth_publickey(self.username, key)
        except BadAuthenticationType as exc:
            return _Refused(exc.allowed_types)
        except paramiko.AuthenticationException:
            return _FAILED

    def _load_key(self) -> paramiko.PKey | None:
        path = self._key_file
        if path is None:
            return None
        try:
            key = paramiko.PKey.from_path(path)
        except TypeError:  # 暗号化された鍵（パスフレーズ無しでは読めない）
            key = self._load_encrypted(path)
        except paramiko.UnknownKeyType:
            self._key_problem = KEY_UNSUPPORTED
            return None
        except (OSError, ValueError, paramiko.SSHException):
            self._key_problem = KEY_UNREADABLE
            return None
        if key is not None and not isinstance(key, KEY_TYPES):
            self._key_problem = KEY_UNSUPPORTED
            return None
        return key

    def _load_encrypted(self, path: Path) -> paramiko.PKey | None:
        getter = self._passphrase_getter
        answer = getter(str(path)) if getter is not None else None  # 1回だけ聞く
        if not answer:
            self._key_problem = KEY_NO_PASSPHRASE
            return None
        try:
            return paramiko.PKey.from_path(path, password=answer.encode("utf-8"))
        except paramiko.UnknownKeyType:
            self._key_problem = KEY_UNSUPPORTED
        except (TypeError, ValueError, paramiko.SSHException):
            self._key_problem = KEY_WRONG_PASSPHRASE
        except OSError:
            self._key_problem = KEY_UNREADABLE
        finally:
            del answer
        return None

    def _attempt_interactive(self, transport: paramiko.Transport):
        handler = self._interactive_handler
        if handler is None:
            return _SKIPPED

        def answer(title: str, instructions: str, prompts: Sequence[tuple[str, bool]]) -> list[str]:
            if not prompts:
                return []  # 質問が0個の回は、関数を呼ばずに空の答えを返す
            questions = tuple(Question(str(text), bool(echo)) for text, echo in prompts)
            try:
                replies = handler(str(title), str(instructions), questions)
            except Exception:
                raise _InteractiveRefused("答えを用意できなかった") from None
            if replies is None or isinstance(replies, str) or len(replies) != len(questions):
                raise _InteractiveRefused("答えの数が質問と合わない")
            return [str(reply) for reply in replies]

        try:
            return transport.auth_interactive(self.username, answer)
        except BadAuthenticationType as exc:
            return _Refused(exc.allowed_types)
        except (paramiko.AuthenticationException, _InteractiveRefused):
            return _FAILED


class _Refused:
    """「その方式は受け付けない」と断られ、機器が受け付ける方式の一覧を返した（試した方式には数えない）。"""

    def __init__(self, allowed: Sequence[str]) -> None:
        self.allowed: tuple[str, ...] = tuple(allowed)

    def __repr__(self) -> str:
        return f"Refused({', '.join(self.allowed)})"


class _Marker:
    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return self._name


_SKIPPED: Final = _Marker("SKIPPED")
_FAILED: Final = _Marker("FAILED")
