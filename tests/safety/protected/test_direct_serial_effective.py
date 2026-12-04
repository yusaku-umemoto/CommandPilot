"""直接つないだシリアルの仮の機器の「今効いている値」（REQ-80。safety/protected/guard.py の ``with_direct_serial``）。値はすべて架空。

仮の機器はファイルにも監査ログの置き場所の記録にも無いので、置き場所を「シリアル」フォルダそのものとして計算する。結果は、フォルダの設定の窓に出る
今効いている値（ファイルの値と保存した値の安全なほう）と同じ。登録した機器の計算は変えない。
"""

from __future__ import annotations

from pathlib import Path

from commandpilot.flows.serial_direct import DirectSerial, build_device
from commandpilot.safety.protected import guard, values
from commandpilot.safety.protected.history import SavedState
from commandpilot.settings.config import Config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder, LlmPermission
from tests.protected_support import World, make_device

NAME = "シリアル"
A, B = "a" * 32, "b" * 32


def tree(*, llm=model.PERMISSION_INHERIT, must=None) -> DeviceList:
    folder = Folder(NAME, llm_profiles=llm)
    if must is not None:
        folder.must_approve = {**folder.must_approve, **must}
    return DeviceList(roots=[Folder("本番", llm_profiles=LlmPermission(model.LIST_MODE, (B,))), folder],
                      devices=[make_device("core1", ("本番",), host="192.0.2.11")])


def recorded(devices: DeviceList, config: Config | None = None) -> SavedState:
    """ファイルの値をすべて「画面で保存した値」にした記録（手での書き換えが無い状態）。"""
    config = config or Config()
    return SavedState(recorded={item.key: item.value for item in values.file_values(config, devices)})


def temp(name_hint: str = "C1000") -> model.Device:
    return build_device(DirectSerial("COM3", 9600, "cisco-ios", name_hint))


def effective_with(devices: DeviceList, saved: SavedState | None = None) -> tuple[guard.Effective, model.Device]:
    base = guard.compute(Config(), devices, saved if saved is not None else recorded(devices))
    device = temp()
    return guard.with_direct_serial(base, device), device


def test_the_serial_folders_permission_and_must_approve_apply_to_the_temporary_device():
    devices = tree(llm=LlmPermission(model.LIST_MODE, (A,)), must={"dangerous": False})
    effective, device = effective_with(devices)
    safety = effective.device(device)
    assert safety.llm_profiles == (A,) and safety.allows_llm(A) and not safety.allows_llm(B)  # LLM の許可
    assert safety.must_approve["dangerous"] is False and safety.must_approve["unknown"] is True  # 承認必須（フォルダの値。上まで引き継ぐなら初期値のオン）
    assert effective.device_by_name(device.name) == safety  # 名前でも引ける（流れ・送信ゲート・関所の引き方）
    folder_view = effective.folder_view((NAME,))
    assert safety.llm_profiles == folder_view.effective.llm_profiles and safety.must_approve == folder_view.effective.must_approve


def test_without_permission_the_temporary_device_has_none_and_every_must_approve_is_on():
    effective, device = effective_with(tree())
    safety = effective.device(device)
    assert safety.any_llm is False and safety.llm_profiles == () and all(safety.must_approve.values())


def test_the_global_default_flows_through_the_serial_folder_when_it_inherits():
    from commandpilot.settings.config import Safety

    devices = tree()
    config = Config(safety=Safety(llm_profiles_default=LlmPermission(model.LIST_MODE, (A,))))
    base = guard.compute(config, devices, recorded(devices, config))
    device = temp()
    effective = guard.with_direct_serial(base, device)
    assert effective.device(device).llm_profiles == (A,)  # 全体の既定に従う（フォルダの設定の窓と同じ）


def test_a_hand_edit_of_the_serial_folder_does_not_count_until_it_is_confirmed_on_screen():
    devices = tree()
    saved = recorded(devices)  # 保存した値：許可なし
    devices.folder((NAME,)).llm_profiles = LlmPermission(model.LIST_MODE, (A,))  # ファイルを手で書き換えた（許可を広げた）
    effective, device = effective_with(devices, saved)
    safety = effective.device(device)
    assert safety.any_llm is False and safety.pending is True  # 画面で確かめるまで効かない（共通部分）


def test_the_saved_value_matters_too_the_safer_of_file_and_saved_wins():
    devices = tree(llm=LlmPermission(model.LIST_MODE, (A,)))
    saved = recorded(devices)
    effective, device = effective_with(devices, saved)
    assert effective.device(device).llm_profiles == (A,)  # ファイルと保存した値の両方が許している
    devices.folder((NAME,)).llm_profiles = LlmPermission(model.LIST_MODE, (A, B))
    effective, device = effective_with(devices, saved)
    assert effective.device(device).llm_profiles == (A,)  # 保存した値に無い B は、まだ効かない


def test_a_registered_device_is_calculated_as_before():
    devices = tree(llm=LlmPermission(model.LIST_MODE, (A,)))
    saved = recorded(devices)
    plain = guard.compute(Config(), devices, saved)
    effective, _device = effective_with(devices, saved)
    core1 = devices.find_device("core1")
    assert effective.device(core1) == plain.device(core1)
    assert effective.device(core1).llm_profiles == (B,)  # 「本番」フォルダの許可
    # 保存した置き場所が無い登録の機器は、これまでどおり初期値（許可なし）。仮の機器のような置き場所の特例を受けない
    no_record = guard.compute(Config(), devices, SavedState(recorded={k: v for k, v in saved.recorded.items() if not k[0].startswith("device:")}))
    with_temp = guard.with_direct_serial(no_record, temp())
    assert with_temp.device(core1) == no_record.device(core1) and with_temp.device(core1).any_llm is False


def test_the_temporary_device_is_not_in_the_files_and_the_original_is_not_changed(tmp_path: Path):
    world = World(tmp_path)
    world.write_devices(tree())
    world.confirm_everything()
    base = world.effective()
    device = temp()
    effective = guard.load_effective(world.paths, device)
    assert effective.devices.find_device(device.name) == device and base.devices.find_device(device.name) is None
    assert world.read_devices().find_device(device.name) is None  # ファイルには足さない
    assert effective.is_direct_serial(device.name) and not effective.is_direct_serial("core1") and not base.is_direct_serial(device.name)


def test_the_name_does_not_collide_with_a_registered_device():
    devices = tree()
    devices.devices.append(make_device("C1000（シリアル COM3）", ("本番",)))
    base = guard.compute(Config(), devices, recorded(devices))
    device = build_device(DirectSerial("COM3", 9600, "cisco-ios", "C1000"), [d.name for d in devices.devices])
    assert device.name == "C1000（シリアル COM3） 2"
    effective = guard.with_direct_serial(base, device)
    assert effective.devices.find_device("C1000（シリアル COM3）").folder == ("本番",)  # 登録した機器が見えなくならない
    assert effective.device_by_name("C1000（シリアル COM3）").llm_profiles == base.device_by_name("C1000（シリアル COM3）").llm_profiles


def test_without_the_serial_folder_the_temporary_device_gets_the_built_in_defaults():
    devices = DeviceList(roots=[Folder("本番")], devices=[])
    base = guard.compute(Config(), devices, recorded(devices))
    device = temp()
    effective = guard.with_direct_serial(base, device)
    safety = effective.device(device)
    assert safety.any_llm is False and all(safety.must_approve.values())
