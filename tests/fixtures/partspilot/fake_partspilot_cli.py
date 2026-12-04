"""偽の PartsPilot の CLI（試験用。標準入出力だけで動く。ポートは開かない。値はすべて架空）。

呼び方：``python fake_partspilot_cli.py pilot-call capabilities`` と
``python fake_partspilot_cli.py pilot-call voice-serve --request <ファイル>``。動きは環境変数で変える：

- ``FAKE_PRODUCT``：capabilities の product（既定 PartsPilot）
- ``FAKE_NO_VOICE``：あれば capabilities に voice-serve を載せない
- ``FAKE_RECORD``：あれば、受け取った依頼のファイルの中身と標準入力の行を、このファイルに1行ずつ書き足す（JSON）
- ``FAKE_MODE``：``garbage``（ready の前に、JSON でない行・オブジェクトでない行・知らない type・1MiB を超える行を出す）／
  ``crash``（ready の後、stopped も error も書かずに終わる）／``hang``（標準入力が閉じても終わらない）／
  ``no_ready``（ready を出さない）
- ``FAKE_TEXT``：``text`` の文字（既定 ``show interfaces status``）
- ``FAKE_CORRECT``：``stop`` の ``correct`` が真のとき、llm_request を出して llm_response を待ち、text_corrected を出す
"""

from __future__ import annotations

import json
import os
import sys
import time


def out(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def record(kind: str, value) -> None:
    path = os.environ.get("FAKE_RECORD")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"kind": kind, "value": value}, ensure_ascii=False) + "\n")


def capabilities() -> None:
    operations = {"investigate": {"protocol_versions": [1], "kind": "task"}}
    if not os.environ.get("FAKE_NO_VOICE"):
        operations["voice-serve"] = {"protocol_versions": [1], "kind": "service", "component_version": "0.1.0-fake"}
    out({"product": os.environ.get("FAKE_PRODUCT", "PartsPilot"), "version": "9.9.9-fake", "operations": operations})


def voice_serve(request_path: str) -> int:
    with open(request_path, encoding="utf-8") as handle:
        record("request", json.load(handle))
    mode = os.environ.get("FAKE_MODE", "")
    out({"type": "accepted", "correlation_id": "fake"})
    if mode == "garbage":
        sys.stdout.write("これは JSON ではない\n")
        sys.stdout.write("[1, 2, 3]\n")
        sys.stdout.write(json.dumps({"type": "unknown_type_x", "value": 1}) + "\n")
        sys.stdout.write(json.dumps({"no_type": True}) + "\n")
        sys.stdout.write("x" * (1024 * 1024 + 10) + "\n")
        sys.stdout.flush()
    if mode != "no_ready":
        out({"type": "ready", "engine": "fast", "model": "fake-model", "llm_correct": {"default": False, "prompt_version": "voice-correct-1"}})
    if mode == "crash":
        return 3
    counter = 0
    current = ""
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        record("line", message)
        kind = message.get("type")
        if kind == "start":
            out({"type": "recording"})
            out({"type": "level", "rms": 0.25})
        elif kind == "stop":
            counter += 1
            current = f"v{counter}"
            text = os.environ.get("FAKE_TEXT", "show interfaces status")
            correcting = bool(message.get("correct")) and bool(os.environ.get("FAKE_CORRECT"))
            out({"type": "text", "id": current, "text": text, "raw": text, "seconds": 2.0, "elapsed": 0.5, "correcting": correcting})
            if correcting:
                context = message.get("context") or []
                messages = [
                    {"role": "system", "content": "機器用語を直してください（偽の指示文）"},
                    {"role": "user", "content": json.dumps({"context": context, "text": text}, ensure_ascii=False)},
                ]
                out({"type": "llm_request", "id": current, "purpose": "voice-correct", "prompt_version": "voice-correct-1",
                     "messages": messages, "temperature": 0, "max_tokens": 500})
        elif kind == "llm_response":
            if message.get("error"):
                out({"type": "text_corrected", "id": message.get("id"), "text": os.environ.get("FAKE_TEXT", "show interfaces status"),
                     "before": os.environ.get("FAKE_TEXT", "show interfaces status"), "changed": False, "rejected": "llm_error"})
            else:
                before = os.environ.get("FAKE_TEXT", "show interfaces status")
                content = message.get("content", "")
                out({"type": "text_corrected", "id": message.get("id"), "text": content, "before": before,
                     "changed": content != before, "rejected": None})
        elif kind == "cancel":
            out({"type": "cancelled"})
        else:
            out({"type": "warning", "code": "unknown_command", "message": "知らない命令"})
    if mode == "hang":
        time.sleep(3600)
    out({"type": "stopped"})
    return 0


def main(argv: list[str]) -> int:
    if argv[:2] == ["pilot-call", "capabilities"]:
        capabilities()
        return 0
    if argv[:2] == ["pilot-call", "voice-serve"] and "--request" in argv:
        return voice_serve(argv[argv.index("--request") + 1])
    sys.stderr.write("unsupported\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
