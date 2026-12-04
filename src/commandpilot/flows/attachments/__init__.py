"""AI の欄の資料の添付（REQ-72、ADR-0037）：読み取り（reading）・文言（texts）・送る前の確認と札（confirm）・部品ごとの区切り（payload）。

画面も CLI も知らない（流れの層）。資料の読み取りは共通部品 pilot_attachments、LLM へ送るのは関所だけ。
"""
