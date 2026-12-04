"""等幅のフォントの一覧（REQ-70。gui/fonts.py）。偽の Mac の口・偽の Windows の口で確かめる（本物の OS は呼ばない）。値はすべて架空。"""

from __future__ import annotations

from commandpilot.gui import fonts
from commandpilot.settings.config import default_font_families

FIXED_MASK = 1 << 10


class FakeFont:
    def __init__(self, family: str, display: str) -> None:
        self._family, self._display = family, display

    def familyName(self) -> str:  # noqa: N802
        return self._family

    def displayName(self) -> str:  # noqa: N802
        return self._display


class FakeManager:
    """NSFontManager の代わり。``members`` はファミリー → [(PostScript 名, 書体の名前, 太さ, 特徴の数)]。"""

    def __init__(self, fixed_names: list[str], members: dict[str, list[tuple]]) -> None:
        self.fixed_names, self.members = fixed_names, members
        self.asked: list[int] = []

    def availableFontNamesWithTraits_(self, mask: int):  # noqa: N802
        self.asked.append(mask)
        return self.fixed_names

    def availableMembersOfFontFamily_(self, family: str):  # noqa: N802
        return self.members.get(family)


def fake_appkit(fixed_names: list[str], families: dict[str, tuple[str, str]], members: dict[str, list[tuple]]):
    manager = FakeManager(fixed_names, members)

    class NSFontManager:
        @staticmethod
        def sharedFontManager():  # noqa: N802
            return manager

    class NSFont:
        @staticmethod
        def fontWithName_size_(name: str, size: float):  # noqa: N802
            found = families.get(name)
            return FakeFont(*found) if found is not None else None

    class AppKit:
        pass

    AppKit.NSFontManager, AppKit.NSFont, AppKit.NSFixedPitchFontMask = NSFontManager, NSFont, FIXED_MASK
    return AppKit, manager


def test_mac_uses_the_family_name_when_every_member_is_fixed_pitch_and_the_display_name_when_mixed():
    appkit, manager = fake_appkit(
        ["Menlo-Regular", "Menlo-Bold", "Osaka-Mono", "Monaco"],
        {"Menlo-Regular": ("Menlo", "Menlo Regular"), "Menlo-Bold": ("Menlo", "Menlo Bold"), "Osaka-Mono": ("Osaka", "Osaka−等幅"),
         "Monaco": ("Monaco", "Monaco")},
        {"Menlo": [("Menlo-Regular", "Regular", 5, FIXED_MASK), ("Menlo-Bold", "Bold", 9, FIXED_MASK)],
         "Osaka": [("Osaka", "Regular", 5, 0), ("Osaka-Mono", "等幅", 5, FIXED_MASK)],
         "Monaco": [("Monaco", "Regular", 5, FIXED_MASK)]},
    )
    found = fonts.mac_families(lambda: appkit)
    assert manager.asked == [FIXED_MASK]  # 等幅の印で集める
    assert sorted(found) == ["Menlo", "Menlo", "Monaco", "Osaka−等幅"]
    assert fonts.monospace_font_choices("darwin", mac=lambda: found) == ["Menlo", "Monaco", "Osaka−等幅"]  # 重なりを除いて並べる


def test_mac_without_pyobjc_or_with_a_broken_api_gives_nothing_and_the_default_candidates_show():
    assert fonts.mac_families(lambda: None) is None

    class Broken:
        class NSFontManager:
            @staticmethod
            def sharedFontManager():  # noqa: N802
                raise RuntimeError("no manager")

        NSFixedPitchFontMask = FIXED_MASK

    assert fonts.mac_families(lambda: Broken) is None
    assert fonts.monospace_font_choices("darwin", mac=lambda: None) == list(default_font_families("darwin"))
    assert fonts.monospace_font_choices("darwin", mac=lambda: []) == list(default_font_families("darwin"))


class FakeWindowsApi:
    """EnumFontFamiliesExW の代わり。(書体の名前, lfPitchAndFamily)。下 2 ビットが 1 なら FIXED_PITCH、2 なら VARIABLE_PITCH。"""

    def __init__(self, entries: list[tuple[str, int]], raises: bool = False) -> None:
        self.entries, self.raises = entries, raises

    def enum_families(self):
        if self.raises:
            raise OSError("no gdi")
        return self.entries


def test_windows_keeps_fixed_pitch_faces_and_drops_vertical_and_proportional_ones():
    api = FakeWindowsApi([
        ("MS Gothic", 0x31), ("@MS Gothic", 0x31), ("Consolas", 0x31), ("Consolas", 0x31),  # 文字セットごとに重なって出る
        ("Arial", 0x22), ("Yu Gothic UI", 0x22), ("BIZ UDGothic", 0x31), ("", 0x31), ("Cascadia Mono", 0x31),
    ])
    found = fonts.windows_families(api)
    assert "Arial" not in found and "Yu Gothic UI" not in found and "@MS Gothic" not in found and "" not in found
    assert fonts.monospace_font_choices("win32", windows=lambda: found) == ["BIZ UDGothic", "Cascadia Mono", "Consolas", "MS Gothic"]


def test_windows_with_a_failing_api_gives_nothing_and_the_default_candidates_show():
    assert fonts.windows_families(FakeWindowsApi([], raises=True)) is None
    assert fonts.monospace_font_choices("win32", windows=lambda: None) == list(default_font_families("win32"))


def test_other_platforms_show_the_default_candidates_and_odd_names_are_dropped():
    assert fonts.monospace_font_choices("linux") == list(default_font_families("linux"))
    tidy = fonts.monospace_font_choices("darwin", mac=lambda: ["  Menlo  ", "menlo", "bad\nname", "Monaco", ""])
    assert tidy == ["Menlo", "Monaco"]


def test_full_width_names_sort_by_their_half_width_form_and_keep_the_displayed_name():
    """REQ-81 件9：「ＭＳ ゴシック」は M の位置に並ぶ（NFKC でそろえて並べる）。出す名前は全角のまま。"""
    names = ["Ubuntu Mono", "ＭＳ ゴシック", "Consolas", "ＭＳ 明朝", "MS Gothic", "UD デジタル 教科書体"]
    tidy = fonts.monospace_font_choices("win32", windows=lambda: names)
    assert tidy == ["Consolas", "MS Gothic", "ＭＳ ゴシック", "ＭＳ 明朝", "Ubuntu Mono", "UD デジタル 教科書体"]


def test_the_real_collection_on_this_machine_returns_a_list_of_names_without_raising():
    found = fonts.monospace_font_choices()
    assert found and all(isinstance(name, str) and name and not name.startswith("@") for name in found)
