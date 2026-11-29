# 架構與延伸範圍

> 從 [README](../README.md) 拆出來的完整說明。

### 架構：六角架構（Ports & Adapters）

```
inbound adapters (HTTP / CLI)
        │
        ▼
application（use cases）──── ports（typing.Protocol）──── outbound adapters
        │                                                 (LLM、假日、SQLite、時鐘…)
        ▼
domain（純邏輯：不碰時間、網路、資料庫、LLM）
```

- `app/domain/`：資料模型與業務規則。架構測試（ARCH-01）會用 AST 掃描，確保這一層不 import adapters、fastapi、openai、httpx、sqlite3。
- `app/ports/`：每個外部依賴一個 `Protocol`。不使用 DI 框架。
- `app/adapters/`：真正的實作；`fakes/` 是測試用的版本，每個 port 都有一個（ARCH-02）。
- `app/bootstrap.py`：依照環境變數組裝 adapters。換 LLM 只要改設定（ARCH-03）。

| Port | Fake |
|---|---|
| `LeaveParser` | `FakeParser` |
| `HolidayCalendar` | `FakeHolidayCalendar`（週六日放假，可設定額外假日與補班日） |
| `BalanceRepository` | `InMemoryBalanceRepo`（只讀餘額） |
| `LeaveRequestRepository` | `InMemoryRequestRepo`（樂觀鎖；核准並預留時和餘額共用同一份資料） |
| `Directory` | `FakeDirectory`（§4.3 的 6 位員工） |
| `IdentityProvider` | `FakeIdentity` |
| `Clock` | `FixedClock`（預設 2026-11-24 09:00 Asia/Taipei） |
| `AuditLog` | `InMemoryAuditLog` |

時數與餘額一律以**分鐘（整數）**儲存，API 與畫面才換算成小時，避免浮點誤差。

#### 取捨：考慮過「先用規則 parser，模糊才給 LLM」，沒有採用

另一種設計是讓 regex 先解析，有把握就不呼叫 LLM。我們沒有採用，每筆申請都交給 LLM 解析，原因如下：

- **規則 parser 沒有可靠的信心度**：regex 完全比對成功，不代表理解正確。例如「明天要開會，改後天請特休」「不是這週三，是下週三」「如果主管同意的話明天請假」「幫 E002 請明天特休」，regex 可能自認有把握而走快速路徑，跳過 LLM 標 `ambiguities` 的保護。這樣就從「LLM 解析、程式驗證」變成「程式解析、沒有人驗證」。
- **兩條解析路徑，兩個真相來源**：前置 parser 只認得日期，認不得假別、半天、原因。兩條路徑的結果要一致，評估也要分開計分。
- **省下的成本不大**：每天 2,000 筆用 gpt-4o 約 9 美元，尖峰約 0.17 筆／秒（見「規模考量」），成本和吞吐量都不是瓶頸。

確定性的日期解析還是有用，但放在 LLM **之後**當驗證：`resolve_span` 依 `date_span` 自己重算日期，`text_date_reasons` 掃描原文，找 LLM 漏掉的日期（見「評估」H03）。想讓日期完全不靠 LLM，比較好的做法是「程式自己算日期」（見「未完成與後續規劃」）：LLM 只從原文抄出日期片段，日期由程式算，仍然只有一條解析路徑。個資不能外送時，parser port 換成內網的本地模型（見「規模考量」）。前置 parser 只能讓一部分申請不送出公司，換本地模型則所有申請都不會送出。

#### 延伸的部分（題目沒有要求）

| 延伸 | 為什麼做 |
|---|---|
| 用政府辦公日曆判斷上班日（含補班日） | 用星期幾判斷，遇到國定假日和補班日就會算錯時數 |
| 程式重算日期、掃描原文日期 | 評估發現 LLM 會算錯「下週X」、丟掉矛盾的日期（H03） |
| 身分、權限（deny by default、看不到就回 404）、主管與 HR 的審核佇列 | 轉人工之後要有人能處理，否則「轉人工」只是另一種失敗 |
| `Idempotency-Key`、餘額預留與樂觀鎖、重疊請假 | 2,000 筆／天的真正風險是並發與重送，不是吞吐量 |
| SQLite 資料庫層防護（CHECK、狀態轉移 trigger、參數化查詢的 AST 測試） | 程式有 bug 時，資料庫是最後一道防線 |
| LLM 最小權限、並發上限、排隊期限 | 對應交付 2 的個資與規模問題 |
| 稽核紀錄 | 准駁要查得到是誰、何時決定的 |
| 評估：hold-out 只跑一次、每筆 3 次、資料集與程式碼 sha 保護、兩個模型比較 | 讓評估結果不能被「調到好看」 |
| 單頁前端 | 題目不看前端；只是讓審閱者打開瀏覽器就能 demo，不需要建置 |
