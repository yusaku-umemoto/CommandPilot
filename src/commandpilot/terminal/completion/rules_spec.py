"""プロンプトの照合が使う規則の値（写し元：ConvoyPilot 2e09088 の core/engine/rules_spec.py の `ENGINE_RULES` の一部）。

写したのは `prompt`・`hostname_candidate`・`login_question` の3つの値だけ（値は写し元のまま変えない）。
写し元の残りの値（自分で打つ入力・対話・正規化・待ちなど）と、規則の版を作る関数（正準形のハッシュ・深い写し）は、
CommandPilot では使わないので写さない。値はすべて文字列（並びは文字列の list）。
"""

from __future__ import annotations

from typing import Final

ENGINE_RULES: Final[dict] = {
    "prompt": {"default_terminators": [">", "#"], "learnable_terminators": ["#", "$", "%", ">"],
               "min_truncated_base": "8", "mode_part": "zero_or_one", "base_spaces": "single_inner",
               "learn_quiet": "0.5", "privilege_drop": "proceed"},
    "hostname_candidate": {"charset": "[A-Za-z0-9._-]+", "requires_alnum": "true",
                           "prefix_exclusion": "mode_part_only", "rename_accept": "hostname_command_two_words"},
    "login_question": {"suffixes": ["username:", "login:", "password:"], "case": "insensitive"},
}
