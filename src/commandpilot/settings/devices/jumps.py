"""機器の「踏み台」の欄（機器の名前の並び）を、機器の並びに直す（REQ-17。ADR-0007 決定2）。

踏み台の機器も機器一覧の SSH の機器。次の場合はエラー（`JumpError`）にする：一覧に無い・SSH でない・6段以上・同じ機器が重なる
（機器自身が踏み台に入っている場合も含む。名前は大文字小文字を区別しない）。踏み台の機器が持つ踏み台の欄はたどらない
（機器の欄の並びだけを使う）。

機器一覧の機器を端末の接続先（``SshTarget``）に写すのは、つなぐ画面の仕事（設定の部品は端末の部品を import できない。ADR-0004）。
つなぐときにここで直した並びを使うので、踏み台の機器を消しただけで一覧全体が読めなくなることはない（読むときは名前の形だけ確かめる）。
"""

from __future__ import annotations

from commandpilot.settings.devices.model import KIND_SSH, MAX_JUMPS, Device, DeviceList, name_key


class JumpError(ValueError):
    """踏み台の欄を機器の並びに直せない。文は機器の名前だけで、ほかの値は入れない。"""


def jump_chain(devices: DeviceList, device: Device) -> tuple[Device, ...]:
    """`device` の踏み台の機器（通る順。機器自身は含まない）。踏み台なしなら空。"""
    names = device.jump_hosts
    if not names:
        return ()
    if len(names) > MAX_JUMPS:
        raise JumpError(f"{device.name}: 踏み台は最大 {MAX_JUMPS} 段です（{len(names)} 段ある）")
    seen = {name_key(device.name)}
    chain: list[Device] = []
    for name in names:
        key = name_key(name)
        if key in seen:
            raise JumpError(f"{device.name}: 踏み台に同じ機器が重なっています（{name}。機器自身を含む）")
        seen.add(key)
        found = devices.find_device(name)
        if found is None:
            raise JumpError(f"{device.name}: 踏み台の {name} は機器一覧にありません")
        if found.kind != KIND_SSH:
            raise JumpError(f"{device.name}: 踏み台の {name} は SSH の機器ではありません")
        chain.append(found)
    return tuple(chain)
