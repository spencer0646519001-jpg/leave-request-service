# 專案規則

- 規格：`specs/M-01-leave-request-service.md` 是唯一真相來源。
- 開始任何 milestone 前，只讀 spec 的 §0（開發方式）和該 milestone 的章節，不要讀整份。
- 先用 Plan Mode 說明計畫（檔案、測試、對應的 AC），Spencer 確認後才動手。
- TDD：先寫測試（Red）→ Spencer 確認測試清單 → 實作（Green）。
- 不得修改、刪除、skip、xfail 任何測試來讓它通過（包含套用 Codex review 修正時）；認為測試錯了就停下回報。
- 發現 spec 有漏洞或矛盾：停下回報，不要自行決定。
- 每個 milestone 結束依 spec §0.4 回報時間；落後時主動提醒並依 §0.6 砍除順序提出建議。
- Spencer 擋下 AI 決定的時刻，記到 `notes/ai-decisions.md`。
- Claude 可以 git commit 與 push，但每次都要先列出內容、取得 Spencer 確認同意後才執行；不得 push 到 main。
