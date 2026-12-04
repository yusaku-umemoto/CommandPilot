"""秘密ファイルの印の追加（ADR-0014 決定4・注記。REQ-41）：kubectl get で secret の中身を出す形と、shadow の控え。値はすべて架空。"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import R, SECRET, U, run

MARKED = [
    # 依頼書
    "kubectl get secret db -o yaml",
    "kubectl get secrets -ojson",
    "kubectl -n app get secret/db --output=jsonpath='{.data}'",
    "kubectl get secret,configmap -o yaml",
    "cat /etc/shadow-",
    "cat /etc/gshadow-",
    "cat /mnt/backup/etc/shadow-",
    # 出力の形のつなぎ方
    "kubectl get secret -o=yaml",
    "kubectl get secret --output yaml",
    "kubectl get secret -Ao yaml",
    "kubectl get secret -o YAML",
    # 出力の形の種類
    "kubectl get secret -o kyaml",
    "kubectl get secret -o 'go-template={{.data}}'",
    "kubectl get secret -o go-template-file=t.tpl",
    "kubectl get secret -o custom-columns=D:.data",
    "kubectl get secret -o 'template={{.data}}'",
    "kubectl get secret -o templatefile=t.tpl",
    "kubectl get secret -o jsonpath-file=p.txt",
    "kubectl get secret --template='{{.data}}'",
    # 資源の書き方
    "kubectl get Secret -o json",
    "kubectl get secrets.v1. -o json",
    "kubectl get pod/a secret/b -o yaml",
    # オプションの位置
    "kubectl --request-timeout 5 get secret -o yaml",
    "kubectl -o yaml get secret",
    # 決められない形
    "kubectl get $R -o yaml",
    "kubectl get secret -o $F",
    "kubectl get -f x.yaml -o yaml",
    # --raw
    "kubectl get --raw /api/v1/namespaces/app/secrets/db",
    "kubectl get --raw=/API/V1/SECRETS",
    "kubectl get --raw $P",
    "kubectl get --raw /api/v1/namespaces/app/%73ecrets/db",
    "kubectl get --raw /api/v1/namespaces/app/secr%65ts/db",
    "kubectl get --raw=/api/v1/namespaces/app/%53ECRETS",
    # 前に付くもの
    "sudo kubectl get secret db -o yaml",
    # shadow の控えを、ほかの読み方で
    "grep root /etc/shadow-",
    "cat /etc/gshadow- 2>/dev/null",
]

NOT_MARKED = [
    "kubectl get secrets",
    "kubectl describe secret db",
    "kubectl get configmap x -o yaml",
    "kubectl get secret db",
    "kubectl get secret db -o wide",
    "kubectl get secret db -o name",
    "kubectl get pods -o yaml",
    "kubectl get pods -o jsonpath='{.items[*].metadata.name}'",
    "kubectl get pods -l app=secret -o yaml",
    "kubectl get --raw /metrics",
    "kubectl config get-contexts -o name",
    "cat /etc/shadow.d/x",
    "cat /etc/shadowx",
]


@pytest.mark.parametrize("line", MARKED)
def test_the_secret_file_mark_is_added(line):
    result = run(line)
    assert SECRET in result.marks, [r.text for r in result.reasons]


@pytest.mark.parametrize("line", NOT_MARKED)
def test_the_secret_file_mark_is_not_added(line):
    result = run(line)
    assert SECRET not in result.marks, [r.text for r in result.reasons]


def test_kubectl_get_secret_is_still_a_read_with_the_mark_and_names_where_the_mark_comes_from():
    result = run("kubectl get secret db -o yaml")
    assert result.category is R
    assert result.marks == (SECRET,)
    reason = next(r for r in result.reasons if r.section == "フラグ（秘密ファイル）")
    assert reason.source == "linux.yaml" and reason.item == "kubectl"
    assert "kubectl get で secret の中身（data）を出す形" in reason.text


def test_an_unknown_global_option_before_get_does_not_hide_the_mark():
    result = run("kubectl --request-timeout 5 get secret -o yaml")
    assert result.category is U  # 値を取るオプションは一覧に書いていないので、分類は「わからない」のまま
    assert SECRET in result.marks


def test_the_existing_kubeconfig_mark_is_unchanged():
    assert SECRET in run("kubectl config view --raw").marks
    assert SECRET not in run("kubectl config view").marks


def test_the_shadow_backup_names_come_from_the_rules_file():
    result = run("cat /etc/shadow-")
    reason = next(r for r in result.reasons if r.section == "フラグ（秘密ファイル）")
    assert reason.source == "linux.yaml" and reason.item == "/etc/shadow-"
    assert result.category is R
