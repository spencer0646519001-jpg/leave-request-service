# 請假申請服務（Leave Request Service）

員工用自然語言送出請假申請，LLM 只負責把文字解析成結構化資料，
由程式依規則決定 **核准 / 駁回 / 送主管審核**。LLM 的輸出沒有任何欄位可以表達「核准」。

> 規格：[`specs/M-01-leave-request-service.md`](specs/M-01-leave-request-service.md)（唯一真相來源）

## 進度

| Milestone | 狀態 |
|---|---|
| M0 骨架（domain model、ports、fake adapters、架構測試） | ✅ |
| M1 工作日曆與國定假日 | ✅ |
| M2 日期解析與驗證 | ⏳ |
| M3 餘額與規則 | ⏳ |
| M4 決策、fail-closed、餘額預留 | ⏳ |
| M4b 資料庫層防護 | ⏳ |
| M5 LLM Parser | ⏳ |
| M6 HTTP API、身分、權限、冪等、審核 | ⏳ |
| M7 評估集 | ⏳ |
| M9 簡單前端 | ⏳ |
| M8 文件 | ⏳ |

## 快速開始

需要 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
cp .env.example .env   # LLM_PROVIDER 必填：fake 或 openai_compat
uv run pytest
```

`LLM_PROVIDER` 沒有設定或值不正確時，程式啟動就會報錯，不會自動改用 fake（fail-closed）。

## 架構：六角架構（Ports & Adapters）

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
| `BalanceRepository` | `InMemoryBalanceRepo`（樂觀鎖） |
| `LeaveRequestRepository` | `InMemoryRequestRepo`（樂觀鎖） |
| `Directory` | `FakeDirectory`（§4.3 的 6 位員工） |
| `IdentityProvider` | `FakeIdentity` |
| `Clock` | `FixedClock`（預設 2026-11-24 09:00 Asia/Taipei） |
| `AuditLog` | `InMemoryAuditLog` |

時數與餘額一律以**分鐘（整數）**儲存，API 與畫面才換算成小時，避免浮點誤差。

## 業務規則與假設

題目沒有規定上班時間，以下是本服務自訂的假設。

- **工作時間**：08:30–17:30，午休 12:00–13:00，每日 8h。
  - 上午半天 08:30–12:00（3.5h）、下午半天 13:00–17:30（4.5h），兩段刻意不等長。
  - 請假時數只算落在上班時段內的部分：午休、上班前、下班後都不計。例：11:00 → 14:00 = 2h。
- **上班日**：以行政院人事行政總處「政府行政機關辦公日曆表」為準（含補班日），不用星期幾判斷。
  - 資料來源：政府資料開放平臺 dataset 14718。已下載 2026、2027 年資料到 `data/holidays/<西元年>.csv`，服務執行時只讀這些本地檔。
  - 更新資料：`python scripts/fetch_holidays.py 2026 2027`。
  - 查詢的日期不在已載入的資料內時，回傳 `CALENDAR_UNAVAILABLE` 並轉人工，不改用星期幾推測。
  - CSV 缺少欄位、日期不是 `YYYYMMDD`、或 `是否放假` 不是 0／2 時，載入當下就報錯。

（M2–M4 的規則隨進度補上）

## 安全設計

（隨 M4–M6 補上）

## 規模考量：2,000 筆／天

（隨 M4b、M6 補上）

## 評估

（M7 補上）

## 未完成與後續規劃

（被砍的項目會在同一個 commit 寫進這裡，註明原本的設計與沒做的原因）

- **行事曆自動同步**：目前假日資料是用 `scripts/fetch_holidays.py` 手動下載到 `data/holidays/`，服務執行時只讀本地檔。刻意不在每次請假時直接連政府 API，原因有兩個：外部服務故障時每筆請假都會受影響，而且測試與評估的結果要能重現。之後打算改成排程定期下載，資料有變動就開 PR 讓人確認；服務啟動時也會檢查下一年度的資料有沒有載入，沒有就發出警告。
