"""乗り込みのコマンドを見分ける（ADR-0035 決定1〜2。REQ-65 の1。REQ-67 の6で認める形を広げた）。計算だけの部品（端末も画面も作業記録も知らない）。

AI がつないでいる機器から、機器一覧にある別の機器へ **1段だけ** ssh・telnet で乗り込むときの、コマンドの形を決める。
コマンドの行全体が、次の形のときだけ「乗り込みの形」として扱う（行全体を空白で語に分けて、決まった形と比べる。推しはかりはしない）。

- Linux の ssh：``[ip vrf exec 名前] ssh [-l ユーザー] [-p ポート] [-b 送り元のアドレス] [ユーザー@]ホスト``
  （各オプションはそれぞれ1回まで。置き場所はホストの前でも後ろでもよい。``-l`` と ``ユーザー@`` は同時に使えない。``-b`` の値は IP アドレスだけ）
- Cisco IOS の ssh：``ssh [-v 2] [-l ユーザー] [-vrf 名前] [-p ポート] ホスト``（``ユーザー@`` の形は認めない。``-v`` の値は 2 だけ）
- Linux の telnet：``telnet ホスト [ポート]``（``ip vrf exec`` は付けられない）
- Cisco IOS の telnet：``telnet ホスト [ポート] [/vrf 名前] [/source-interface 名前]``（``/`` の付いた2つはそれぞれ1回まで・順は問わない）
- 文字の決まり：ホストは英数字・``.``・``-``・``_``・``:``（IPv6 のため）、ユーザーは英数字・``.``・``-``・``_``、ポートは 1〜65535 の数字、
  VRF の名前は英数字・``.``・``-``・``_``（``-`` で始めない）、インタフェース名は英字で始まり英数字・``.``・``/``・``-``。
  行にこれ以外の文字（引用符・``; | & $ < > ( ) ` \\``・改行など）があれば、乗り込みの形ではない（今までどおりの扱い）
- ほかのオプション（``-L``・``-R``・``-D``・``-o``・``-J``・``-W`` など）・続け書き（``-lroot``・``-p22``）・パスで呼ぶ形（``/usr/bin/ssh``）・
  後ろに付いたコマンド・``ip vrf exec`` の後ろが telnet の形、も乗り込みの形ではない
- Cisco IOS の ``connect ホスト`` は認めない（依頼書の前の質問の答え）

機器一覧と比べる：ホストを、機器一覧の各機器の「ホスト（接続方式が ssh・telnet の機器だけ）」と「名前」に、大文字・小文字を区別せず当てる。
1台だけ当たったらその機器が行き先。当たらない・2台以上・乗り込み元そのもの、のときは送らない（理由は ``reasons`` の HOP_*）。

名前を登録のホストに置き換える（REQ-88）：行き先が名前だけで当たり、その機器の登録のホスト（``Device.host``）と書かれたホストが違うときは、
送る文のホストの語だけを登録のホストに置き換える（機器が名前を引けない場合があるため）。置き換えた文をもう一度見分けて、同じ行き先・種類・ポート・ユーザーにならなければ送らない。
乗り込みに使える登録のホスト（接続方式が ssh・telnet・空でない・ホストの文字だけ）が無い機器（シリアルなど）は、名前で当たっても送らない（``HOP_ADDRESS_UNUSABLE``）。

ユーザーを足す：ssh でユーザーが書かれていないとき、行き先のユーザー名（機器一覧の欄 → 認証情報の順。呼ぶ側が引く関数を渡す）があれば、
ssh の直後に ``-l ユーザー`` を入れた文を作り、もう一度見分けて同じ行き先になることを確かめる。AI がユーザーを書いたときはそのまま。

乗り込むときのオプションを足す（REQ-67。ADR-0036 決定5）：行き先の機器に登録した VRF・送り元を、AI が付け忘れた項目にだけ足す
（AI が同じ項目を付けていれば AI のものを残す）。形は乗り込み元の機種で決める（打つのは乗り込み元だから）。
そのコマンドの形に合わない値は、その項目だけ付けず ``HopPlan.options_skipped`` に理由を残す（乗り込みは止めない）。
足した後の文をもう一度見分けて、同じ行き先・同じユーザー・足したとおりのオプションにならなければ送らない。
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from commandpilot.safety.gate import reasons
from commandpilot.settings.devices.model import KIND_SSH, KIND_TELNET, Device, name_key

KIND_HOP_SSH: Final = "ssh"
KIND_HOP_TELNET: Final = "telnet"

OS_LINUX: Final = "linux"
OS_CISCO: Final = "cisco-ios"

OPTION_VRF: Final = "vrf"
OPTION_SOURCE: Final = "source"

_ALLOWED_LINE: Final = re.compile(r"[A-Za-z0-9._:@/\- ]+")  # タブは入れない（機器の補完で、送った文と違う行き先になるおそれ）
_HOST: Final = re.compile(r"[A-Za-z0-9._:\-]+")
_USER: Final = re.compile(r"[A-Za-z0-9._\-]+")
_PORT: Final = re.compile(r"[0-9]{1,5}")
_VRF: Final = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._\-]*")
_IFACE: Final = re.compile(r"[A-Za-z][A-Za-z0-9./\-]*")
_ADDRESS_CHARS: Final = re.compile(r"[0-9A-Fa-f.:]+")


@dataclass(frozen=True)
class ParsedHop:
    """乗り込みの形に当たったコマンド。"""

    kind: str  # ssh・telnet
    host: str
    user: str | None  # 書かれていたユーザー（-l か ユーザー@）。無ければ None
    port: int | None
    tokens: tuple[str, ...]
    vrf: str | None = None  # 書かれていた VRF の名前（Linux の ip vrf exec・Cisco の -vrf・/vrf）
    source: str | None = None  # 書かれていた送り元（Linux の -b のアドレス・Cisco telnet の /source-interface のインタフェース名）
    host_index: int = -1  # tokens の中で、ホストが書かれた語（ユーザー@ホスト の形ならその語）の位置。決まらなければ -1（REQ-88）


@dataclass(frozen=True)
class OptionSkip:
    """登録の乗り込みオプションのうち、そのコマンドの形に合わず付けなかった項目。"""

    option: str  # OPTION_VRF・OPTION_SOURCE
    value: str
    reason: str


@dataclass(frozen=True)
class HopPlan:
    """行き先が決まった乗り込み。``text`` は機器へ送る文（ユーザー・登録のオプションを足したあと）。"""

    source: str  # 乗り込み元の機器名
    dest: str  # 行き先の機器名
    dest_folder: tuple[str, ...]
    dest_platform: str
    original: str  # AI が書いた文
    text: str  # 実際に送る文
    kind: str  # ssh・telnet
    user_added: bool = False
    options_added: tuple[tuple[str, str], ...] = ()  # CommandPilot が足した項目（OPTION_VRF・OPTION_SOURCE と値）
    options_skipped: tuple[OptionSkip, ...] = ()  # 付けなかった項目と理由
    host_replaced: tuple[str, str] | None = None  # 行き先が名前で当たったとき、送る文のホストを登録のホストに置き換えた（AI が書いた名前, 登録のホスト）（REQ-88）


@dataclass(frozen=True)
class HopScope:
    """ゲートに渡す、乗り込みのための設定（REQ-65 の2）。渡さなければ、乗り込みを見ず今までと同じ動き。

    ``main_profile_id``：いま使っている LLM のプロファイル（行き先のフォルダが許しているか確かめる）。
    ``username_of``：機器から、ssh に足すユーザー名（機器一覧の欄 → 認証情報の順）を引く関数。
    ``destination``：真なら、乗り込んだ後の機器用のゲート（乗り込みの形の行は「1段だけ」の決まりで止める。さらに乗り込めない）。
    """

    main_profile_id: str
    username_of: Callable[[Device], str | None]
    destination: bool = False
    # REQ-67（ADR-0036）：道を選ぶ部品（``hop_route.HopRouter``）。渡したときだけ、承認の後・送る前に呼ぶ。渡さなければ、今の機器から乗り込む（REQ-65）だけ。
    # 承認の答えを持たない（承認を外から渡す口ではない）。循環 import を避けるため型は Any
    router: Any = None


@dataclass(frozen=True)
class HopRefusal:
    """乗り込みの形だが、送れない。``code`` は ``reasons`` の名前。"""

    code: str
    detail: str


def parse_hop(command: str, os_kind: str = OS_LINUX) -> ParsedHop | None:
    """コマンドの行全体が乗り込みの形なら、その中身。違えば None。"""
    text = command.strip()
    if not text or _ALLOWED_LINE.fullmatch(text) is None:
        return None
    tokens = tuple(text.split())
    head = tokens[0]
    if head == "ssh":
        return _parse_ssh(tokens, os_kind)
    if head == "telnet":
        return _parse_telnet(tokens, os_kind)
    if head == "ip" and os_kind != OS_CISCO:
        return _parse_ip_vrf_exec(tokens)
    return None


def _valid_port(text: str) -> int | None:
    if _PORT.fullmatch(text) is None:
        return None
    number = int(text)
    return number if 1 <= number <= 65535 else None


def valid_vrf(name: str | None) -> bool:
    return bool(name) and _VRF.fullmatch(name or "") is not None


def valid_interface(name: str | None) -> bool:
    return bool(name) and _IFACE.fullmatch(name or "") is not None


def valid_source_address(text: str | None) -> bool:
    """Linux の ``-b`` の値：IP アドレスだけ（ipaddress で確かめる。``%`` 付きの範囲指定などは認めない）。"""
    if not text or _ADDRESS_CHARS.fullmatch(text) is None:
        return False
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _parse_ip_vrf_exec(tokens: tuple[str, ...]) -> ParsedHop | None:
    """Linux の ``ip vrf exec 名前 ssh ...``。後ろは ssh の形だけ（telnet などは認めない）。"""
    if len(tokens) < 6 or tokens[1] != "vrf" or tokens[2] != "exec" or tokens[4] != "ssh":
        return None
    name = tokens[3]
    if not valid_vrf(name):
        return None
    inner = _parse_ssh(tokens[4:], OS_LINUX)
    if inner is None:
        return None
    return replace(inner, vrf=name, tokens=tokens, host_index=inner.host_index + 4)


def _parse_ssh(tokens: tuple[str, ...], os_kind: str) -> ParsedHop | None:
    cisco = os_kind == OS_CISCO
    user: str | None = None
    port: int | None = None
    spec: str | None = None
    spec_index = -1
    vrf: str | None = None
    source: str | None = None
    version = False
    index = 1
    while index < len(tokens):
        token = tokens[index]
        has_value = index + 1 < len(tokens)
        if token == "-l":
            if user is not None or not has_value:
                return None
            user = tokens[index + 1]
            if _USER.fullmatch(user) is None or user.startswith("-"):
                return None
            index += 2
        elif token == "-p":
            if port is not None or not has_value:
                return None
            port = _valid_port(tokens[index + 1])
            if port is None:
                return None
            index += 2
        elif token == "-v" and cisco:
            if version or not has_value or tokens[index + 1] != "2":
                return None
            version = True
            index += 2
        elif token == "-vrf" and cisco:
            if vrf is not None or not has_value or not valid_vrf(tokens[index + 1]):
                return None
            vrf = tokens[index + 1]
            index += 2
        elif token == "-b" and not cisco:
            if source is not None or not has_value or not valid_source_address(tokens[index + 1]):
                return None
            source = tokens[index + 1]
            index += 2
        elif token.startswith("-"):
            return None  # ほかのオプション・続け書き
        else:
            if spec is not None:
                return None  # 後ろにコマンドなど
            spec = token
            spec_index = index
            index += 1
    if spec is None:
        return None
    host = spec
    if "@" in spec:
        if cisco or user is not None or spec.count("@") != 1:
            return None
        name, host = spec.split("@")
        if _USER.fullmatch(name) is None or name.startswith("-"):
            return None
        user = name
    if _HOST.fullmatch(host) is None or host.startswith("-"):
        return None
    return ParsedHop(KIND_HOP_SSH, host, user, port, tokens, vrf=vrf, source=source, host_index=spec_index)


def _parse_telnet(tokens: tuple[str, ...], os_kind: str) -> ParsedHop | None:
    rest = tokens[1:]
    if not rest:
        return None
    host = rest[0]
    if _HOST.fullmatch(host) is None or host.startswith("-") or "@" in host:
        return None
    port: int | None = None
    options = rest[1:]
    if options and not options[0].startswith("/"):
        port = _valid_port(options[0])
        if port is None:
            return None
        options = options[1:]
    vrf: str | None = None
    source: str | None = None
    if options:
        if os_kind != OS_CISCO:
            return None
        index = 0
        while index < len(options):
            if index + 1 >= len(options):
                return None
            key, value = options[index], options[index + 1]
            if key == "/vrf" and vrf is None and valid_vrf(value):
                vrf = value
            elif key == "/source-interface" and source is None and valid_interface(value):
                source = value
            else:
                return None
            index += 2
    return ParsedHop(KIND_HOP_TELNET, host, None, port, tokens, vrf=vrf, source=source, host_index=1)


def match_devices(host: str, devices: Sequence[Device]) -> list[Device]:
    """ホスト（か名前）に当たる機器。大文字・小文字を区別しない。"""
    wanted = host.casefold()
    found: list[Device] = []
    for device in devices:
        by_host = device.kind in (KIND_SSH, KIND_TELNET) and device.host.casefold() == wanted
        if by_host or name_key(device.name) == wanted:
            found.append(device)
    return found


def usable_user(name: str | None) -> bool:
    return bool(name) and _USER.fullmatch(name or "") is not None and not (name or "").startswith("-")


def plan_hop(
    command: str,
    *,
    os_kind: str,
    source: Device | None,
    source_name: str,
    devices: Sequence[Device],
    username_of: Callable[[Device], str | None],
) -> HopPlan | HopRefusal | None:
    """コマンドを見分ける。乗り込みの形でなければ None。形だが送れなければ ``HopRefusal``。送れるなら ``HopPlan``。"""
    parsed = parse_hop(command, os_kind)
    if parsed is None:
        return None
    found = match_devices(parsed.host, devices)
    if not found:
        return HopRefusal(reasons.HOP_NOT_LISTED, f"行き先: {parsed.host}")
    own = name_key(source.name if source is not None else source_name)
    if len(found) == 1 and name_key(found[0].name) == own:
        return HopRefusal(reasons.HOP_SELF, f"行き先: {parsed.host}")
    if len(found) > 1:
        return HopRefusal(reasons.HOP_AMBIGUOUS, f"行き先 {parsed.host} に当たる機器: " + "・".join(device.name for device in found))
    dest = found[0]
    text = command.strip()
    host_replaced: tuple[str, str] | None = None
    if not _matches_by_host(parsed.host, dest):
        # 名前だけで当たった：送る文のホストを、その機器の登録のホストに置き換える（REQ-88。名前を引けない機器へ送らないため）
        written = parsed.host
        if not _usable_registered_host(dest):
            return HopRefusal(
                reasons.HOP_ADDRESS_UNUSABLE, f"行き先の機器: {dest.name}（乗り込みに使える登録のホストがありません）",
            )
        swapped = _replace_host(text, parsed, dest.host)
        again = parse_hop(swapped, os_kind) if swapped is not None else None
        check = match_devices(again.host, devices) if again is not None else []
        if (
            swapped is None or again is None or again.host != dest.host or again.kind != parsed.kind
            or again.port != parsed.port or again.user != parsed.user or again.vrf != parsed.vrf
            or again.source != parsed.source or len(check) != 1 or check[0].name != dest.name
        ):
            return HopRefusal(
                reasons.HOP_ADDRESS_UNUSABLE, f"行き先の機器: {dest.name}（置き換えた文が元の行き先と合いません）",
            )
        text = swapped
        parsed = again
        host_replaced = (written, dest.host)
    added = False
    user_after = parsed.user
    if parsed.kind == KIND_HOP_SSH and parsed.user is None:
        user = username_of(dest)
        if user:
            if not usable_user(user):
                return HopRefusal(reasons.HOP_USER_UNUSABLE, f"行き先の機器: {dest.name}")
            text = _insert_after_ssh(text, "-l", user)
            again = parse_hop(text, os_kind)
            if again is None or again.host != parsed.host or again.user != user:
                return HopRefusal(reasons.HOP_USER_UNUSABLE, f"行き先の機器: {dest.name}")
            check = match_devices(again.host, devices)
            if len(check) != 1 or check[0].name != dest.name:
                return HopRefusal(reasons.HOP_USER_UNUSABLE, f"行き先の機器: {dest.name}")
            added = True
            user_after = user
    text, options_added, options_skipped = _add_registered_options(text, os_kind, dest)
    if options_added:
        again = parse_hop(text, os_kind)
        check = match_devices(again.host, devices) if again is not None else []
        if (
            again is None or again.host != parsed.host or again.kind != parsed.kind or again.port != parsed.port
            or again.user != user_after or len(check) != 1 or check[0].name != dest.name
            or not _options_as_expected(again, parsed, options_added)
        ):
            return HopRefusal(
                reasons.HOP_OPTION_UNUSABLE, f"行き先の機器: {dest.name}（登録の乗り込みオプションを足した文が、元の行き先と合いません）",
            )
    return HopPlan(
        source=source.name if source is not None else source_name, dest=dest.name, dest_folder=tuple(dest.folder),
        dest_platform=dest.platform, original=command.strip(), text=text, kind=parsed.kind, user_added=added,
        options_added=options_added, options_skipped=options_skipped, host_replaced=host_replaced,
    )


def _matches_by_host(host: str, device: Device) -> bool:
    """書かれたホストが、機器の登録のホスト（接続方式が ssh・telnet のとき）と、大文字・小文字を問わず同じか。"""
    return device.kind in (KIND_SSH, KIND_TELNET) and device.host.casefold() == host.casefold()


def _usable_registered_host(device: Device) -> bool:
    """乗り込みのコマンドのホストに使える登録のホストか（ssh・telnet の機器で、空でなく、ホストの文字だけで、``-`` で始まらない）。"""
    host = device.host
    return device.kind in (KIND_SSH, KIND_TELNET) and bool(host) and _HOST.fullmatch(host) is not None and not host.startswith("-")


def _replace_host(text: str, parsed: ParsedHop, host: str) -> str | None:
    """見分けた結果の、ホストが書かれた語だけを ``host`` に置き換える（``ユーザー@`` は残す）。語は1つの空白でつなぐ。"""
    tokens = text.split()
    index = parsed.host_index
    if tuple(tokens) != parsed.tokens or not 0 <= index < len(tokens):
        return None
    word = tokens[index]
    tokens[index] = f"{word.split('@')[0]}@{host}" if "@" in word else host
    return " ".join(tokens)


def _insert_after_ssh(text: str, flag: str, value: str) -> str:
    """ssh（``ip vrf exec 名前`` の後ろの ssh を含む）の直後に ``flag 値`` を入れる。"""
    tokens = text.split()
    at = 4 if tokens[:3] == ["ip", "vrf", "exec"] else 0  # ip vrf exec 名前 ssh：VRF の名前が ssh でも、ssh の位置を取り違えない
    return " ".join((*tokens[: at + 1], flag, value, *tokens[at + 1 :]))


def _add_registered_options(
    text: str, os_kind: str, dest: Device,
) -> tuple[str, tuple[tuple[str, str], ...], tuple[OptionSkip, ...]]:
    """行き先の機器に登録した VRF・送り元を足す。足した項目と、付けなかった項目（理由つき）も返す。"""
    parsed = parse_hop(text, os_kind)
    wanted_vrf, wanted_source = (dest.hop_vrf or None), (dest.hop_source or None)
    if parsed is None or (wanted_vrf is None and wanted_source is None):
        return text, (), ()
    cisco = os_kind == OS_CISCO
    ssh = parsed.kind == KIND_HOP_SSH
    added: list[tuple[str, str]] = []
    skipped: list[OptionSkip] = []
    new = text
    if wanted_vrf is not None and parsed.vrf is None:
        if not valid_vrf(wanted_vrf):
            skipped.append(OptionSkip(OPTION_VRF, wanted_vrf, "VRF の名前に使えない文字があります"))
        elif ssh and cisco:
            new = _insert_after_ssh(new, "-vrf", wanted_vrf)
            added.append((OPTION_VRF, wanted_vrf))
        elif ssh:
            new = f"ip vrf exec {wanted_vrf} {new}"
            added.append((OPTION_VRF, wanted_vrf))
        elif cisco:
            new = f"{new} /vrf {wanted_vrf}"
            added.append((OPTION_VRF, wanted_vrf))
        else:
            skipped.append(OptionSkip(OPTION_VRF, wanted_vrf, "Linux の telnet には VRF を指定する形がありません"))
    if wanted_source is not None and parsed.source is None:
        if ssh and cisco:
            skipped.append(OptionSkip(OPTION_SOURCE, wanted_source, "Cisco IOS の ssh には送り元を指定する形がありません"))
        elif ssh:
            if valid_source_address(wanted_source):
                new = _insert_after_ssh(new, "-b", wanted_source)
                added.append((OPTION_SOURCE, wanted_source))
            else:
                skipped.append(OptionSkip(OPTION_SOURCE, wanted_source, "Linux の ssh の送り元（-b）は IP アドレスだけです"))
        elif cisco:
            if valid_interface(wanted_source) and not valid_source_address(wanted_source):
                new = f"{new} /source-interface {wanted_source}"
                added.append((OPTION_SOURCE, wanted_source))
            else:
                skipped.append(OptionSkip(OPTION_SOURCE, wanted_source, "Cisco IOS の telnet の送り元はインタフェース名だけです"))
        else:
            skipped.append(OptionSkip(OPTION_SOURCE, wanted_source, "Linux の telnet には送り元を指定する形がありません"))
    return new, tuple(added), tuple(skipped)


def _options_as_expected(again: ParsedHop, before: ParsedHop, added: tuple[tuple[str, str], ...]) -> bool:
    """足した後の文を見分け直した結果が、元の文に、足した項目だけを足したものか。"""
    expect_vrf, expect_source = before.vrf, before.source
    for option, value in added:
        if option == OPTION_VRF:
            expect_vrf = value
        else:
            expect_source = value
    return again.vrf == expect_vrf and again.source == expect_source


def is_hop_form(command: str, os_kind: str = OS_LINUX) -> bool:
    """乗り込みの形か（機器一覧は見ない）。2段目を止める側が使う。"""
    return parse_hop(command, os_kind) is not None


__all__ = [
    "OPTION_SOURCE",
    "OPTION_VRF",
    "HopPlan",
    "HopRefusal",
    "HopScope",
    "OptionSkip",
    "ParsedHop",
    "is_hop_form",
    "match_devices",
    "parse_hop",
    "plan_hop",
    "usable_user",
    "valid_interface",
    "valid_source_address",
    "valid_vrf",
]
