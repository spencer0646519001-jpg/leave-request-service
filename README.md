# 請假申請服務（Leave Request Service）

員工用自然語言送出請假申請，LLM 只負責把文字解析成結構化資料，
由程式依規則決定 **核准 / 駁回 / 送主管審核**。LLM 的輸出沒有任何欄位可以表達「核准」。

> 規格：[`specs/M-01-leave-request-service.md`](specs/M-01-leave-request-service.md)（唯一真相來源）

## 進度

| Milestone | 狀態 |
|---|---|
| M0 骨架（domain model、ports、fake adapters、架構測試） | ✅ |
| M1 工作日曆與國定假日 | ✅ |
| M2 日期解析與驗證 | ✅ |
| M3 餘額與規則 | ✅ |
| M4 決策、fail-closed、餘額預留 | ✅ |
| M4b 資料庫層防護 | ✅ |
| M5 LLM Parser | ✅ |
| M6 HTTP API、身分、權限、冪等、審核 | ✅ |
| M7 評估集 | ⏳ |
| M9 簡單前端 | ⏳ |
| M8 文件 | ⏳ |

## 快速開始

需要 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
cp .env.example .env   # LLM_PROVIDER 必填：fake 或 openai_compat
DATABASE_PATH=leave.db uv run python -m scripts.seed   # 建立種子資料庫（已存在就拒絕覆寫）
uv run pytest
```

`LLM_PROVIDER` 沒有設定或值不正確時，程式啟動就會報錯，不會自動改用 fake（fail-closed）。

啟動 API（開 <http://127.0.0.1:8000/docs> 看完整 schema）：

```bash
DATABASE_PATH=leave.db LLM_PROVIDER=fake uv run uvicorn app.bootstrap:build_app --factory
```

`DATABASE_PATH` 必填；資料庫不存在或 schema 版本不符時拒絕啟動。

| 端點 | 說明 |
|---|---|
| `POST /leave-requests` | body `{"text": "..."}`；必須帶 `X-User-Id` 與 `Idempotency-Key`。回 201 與決策 |
| `GET /leave-requests/{id}` | 查單筆 |
| `GET /leave-requests?status=PENDING_REVIEW` | 待審清單（主管：直屬部屬的；HR：全部） |
| `POST /leave-requests/{id}/review` | body `{"action": "approve" \| "reject", "version": int}` |
| `GET /balances/{employee_id}` | 餘額（小時） |
| `GET /me` | 目前身分與角色 |

CLI（評估用）：以指定身分與時間送出一筆，印出決策 JSON。每次都用全新的 in-memory 資料與種子資料，不碰資料庫，結果可重現。

```bash
LLM_PROVIDER=fake uv run python -m app.adapters.cli --user E001 --now 2026-11-24T09:00:00+08:00 "下週三請特休"
```

使用真正的 LLM（任何 OpenAI 相容的 chat-completions 端點）時，設定 `LLM_PROVIDER=openai_compat`，並且**全部必填**以下 5 個變數，少一個或值不合法，啟動就報錯。沒有預設金鑰。

| 變數 | 說明 |
|---|---|
| `LLM_BASE_URL` | 例 `https://api.openai.com/v1`；程式會呼叫 `{LLM_BASE_URL}/chat/completions` |
| `LLM_MODEL` | 模型名稱 |
| `LLM_API_KEY` | 金鑰 |
| `LLM_TIMEOUT_SECONDS` | 單次呼叫逾時秒數（正數） |
| `LLM_MAX_CONCURRENCY` | 同時進行中的 LLM 呼叫上限（正整數） |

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
| `BalanceRepository` | `InMemoryBalanceRepo`（只讀餘額） |
| `LeaveRequestRepository` | `InMemoryRequestRepo`（樂觀鎖；核准並預留時和餘額共用同一份資料） |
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

- **LLM 解析**（`app/adapters/llm/openai_compat.py`）：LLM 只把原文轉成 `ParsedRequest` 的 7 個欄位，不做任何決定。
  - 輸出必須是 JSON 物件，而且**剛好** 7 個欄位，不知道的值填 null。型別錯誤（例 `leave_type: "vacation"`）、多出欄位（例 `"approved": true`）、缺少欄位、`NaN`／`Infinity`、包在 markdown 圍欄裡，都算壞輸出。
  - `start`／`end` 沒有時區時視為台北時間；有其他時區（例 `Z`）就換算成台北時間的同一個瞬間。下游的工時計算靠時區判斷上班時段，所以進入 domain 的時間一律是台北時區。
  - 每次解析**總共最多呼叫 LLM 2 次**：逾時就用同一個 request 重送；壞輸出就送 repair，把上次的輸出和錯在哪裡告訴 LLM，請它重出。兩次都失敗時，看最後一次的失敗類型：逾時記 `LLM_TIMEOUT`，壞輸出記 `LLM_BAD_OUTPUT`。兩者都轉人工，不預留。
  - 逾時以外的連線錯誤（HTTP 500、連線被拒）不重試，轉成 `INTERNAL_ERROR` 轉人工。
- **日期驗證**：LLM 會回傳原文日期片段（`date_span`）和它算的 `start`／`end`。程式不相信 LLM 算的日期，自己從 `date_span` 重算一次再比對（`app/domain/dates.py`）。
  - 基準是申請時間 `submitted_at` 換成 Asia/Taipei 之後的日期。
  - 認得的說法：今天、明天、後天、這週X、下週X（X = 一～日，一週從週一開始）、M/D、M月D日。
    - 「下週X」是下一個日曆週的週X。例：11/24（二）和 11/29（日）說「下週三」都是 12/2。
    - 「這週X」已經過去就是過去的日期，不會自動改成下週。
    - 沒寫年份的日期推最近的未來日期，申請當天算當天。例：11/24 說「1/5」是 2027-01-05，說「11/24」是 2026-11-24。
  - 多天用「A 到 B」或「A 至 B」，兩端各自重算，分別比對 `start`、`end`。
  - 轉人工的情況：
    - 認不得的說法，或 span 多了任何其他字（例「月底」「下星期三」「下週三下午」）→ `DATE_UNVERIFIED`。
    - 同一段裡兩個說法指向不同天（例「下週三 12/5」）→ `DATE_CONFLICT`。
    - 重算結果和 LLM 的日期不同 → `DATE_MISMATCH`。
    - 開始日期早於申請當天 → `DATE_IN_PAST`。
    - 結束時間不晚於開始時間 → `INVALID_RANGE`。
  - 已知限制：沒寫年份的「2/29」只往後找今年和明年，找不到就回 `DATE_UNVERIFIED`（例 2026-03-01 說「2/29」不會推到 2028）。辦公日曆只載入到 2027，就算推到 2028 也會因 `CALENDAR_UNAVAILABLE` 轉人工，結果一樣。
- **沒說上午或下午的「半天」**：不猜，轉人工（`PARSE_AMBIGUOUS`）。
- **待出題主管確認的設定值**：收到回覆後只要改 `.env`，不用改程式。
  - `DECISION_MODE`：`auto`（預設）由系統直接核准或駁回；`recommend` 時系統只給建議，每一筆都交給當班主管確認。目前只實作 `auto`；設成 `recommend` 會在啟動時報錯，不會默默照 `auto` 自動核准（見「未完成與後續規劃」）。
  - `LEAVE_UNIT_MINUTES`：最小請假單位，單位是分鐘，預設 `1`。內部一律用分鐘儲存，改單位不用改資料。目前請假時數不進位，照實際分鐘數扣（請 1.5 小時就扣 90 分鐘）。
  - 值打錯時，程式啟動就會報錯，不會默默改用預設值。

- **餘額與規則**（`app/domain/rules.py`）：檢查時回報所有違反的規則，准駁由決策層決定。
  - 時數一律由起訖時間計算；LLM 解析出的 `stated_hours` 只拿來交叉比對，不一致 → `HOURS_MISMATCH` 轉人工（精確比對，不設容差）。
  - 區間內沒有工作時數（例：只請週末）→ `ZERO_HOURS` 轉人工。
  - **可用餘額 = 餘額 − 已預留**。申請時數大於可用餘額 → `INSUFFICIENT_BALANCE` 轉人工，訊息寫出差幾小時（例「差 4 小時」）；剛好等於可用餘額可以通過。
  - 員工不在名錄 → `UNKNOWN_EMPLOYEE` 轉人工。員工在名錄、卻查不到該假別的餘額資料 → 視為資料錯誤拋例外，由決策層轉成 `INTERNAL_ERROR`，不當成餘額 0。
  - **特休提前 1 天**：以台北的日曆日計，開始日期必須晚於申請日期，不要求滿 24 小時（11/24 17:00 申請 11/25 08:30 可以）；同一天申請，即使時間在後面也不行 → `ANNUAL_NOTICE_VIOLATION`（駁回）。
  - **病假、事假**：當天可以申請；日期早於申請當天由日期驗證回報 `DATE_IN_PAST` 轉人工。

- **決策**（`app/domain/decision.py`、`app/application/submit.py`）：把解析、日期驗證、規則三個階段的 reason 合起來決定。
  - 沒有任何 reason → **核准**，同時預留時數。
  - 只有駁回類的 reason（目前只有 `ANNUAL_NOTICE_VIOLATION`）→ **駁回**，不預留。
  - 只要有一個轉人工的 reason → **送主管審核**（`PENDING_REVIEW`），不預留；就算同時有駁回類的 reason，也交給人判斷，不直接駁回。
  - 所有 reason 都列出來，依 spec §4.4 表格的順序排列並去重，跟哪個階段先產生無關。
  - 沒有假別 → `PARSE_NO_TYPE`；沒有起訖時間 → `PARSE_NO_DATE`；LLM 標出不確定點 → `PARSE_AMBIGUOUS`，一律轉人工。
- **fail-closed**：任何階段（LLM 解析、名錄、餘額查詢、辦公日曆、預留）拋出例外，都轉成 `INTERNAL_ERROR` 送主管審核，絕不核准、不預留。辦公日曆查不到日期則是 `CALENDAR_UNAVAILABLE`；LLM 逾時或輸出不合法則是 `LLM_TIMEOUT`／`LLM_BAD_OUTPUT`。唯一的例外：連「送主管審核」的紀錄都寫不進資料庫時，已經沒有地方記錄，錯誤直接往外拋（M6 會回 500），此時同樣不預留、不會留下核准紀錄。
- **餘額預留（樂觀鎖）**：核准時由 `approve_and_reserve` 在**同一個交易**裡先預留餘額、再寫入核准的申請，任一步失敗就整筆回滾，不會出現「已預留但沒有申請」或「已核准但沒有預留」。預留的假別與分鐘數直接取自申請本身，記錄的時數和實際預留的不會對不上。
  - 預留時比對餘額的版本號；版本已被別人改過（同時有人送出申請）→ 重讀餘額、**重跑規則**後重試 1 次，不重新呼叫 LLM。重跑後餘額不足就照新結果轉人工。
  - 重試後仍然衝突 → `CONCURRENT_UPDATE` 轉人工。
  - 實測：E003 只有 8h 特休，兩個執行緒同時各請 8h，只會有 1 筆核准，另 1 筆因 `INSUFFICIENT_BALANCE` 轉人工，預留剛好 8h（CONC-01）。

## 安全設計

### 資料庫層防護（SQLite，`app/adapters/sqlite/`）

應用程式是第一道防線，資料庫是最後一道：就算程式有 bug，資料庫也拒絕寫入不合法的資料。這些都有測試直接下原始 SQL 驗證（DB-01～14）。

- **每條連線**：`foreign_keys = ON`（SQLite 預設是關的）、`journal_mode = WAL`（讀寫可同時進行）、`busy_timeout = 5000`、`synchronous = NORMAL`。
- **Schema 約束**（`schema.sql`，STRICT 表，型別不符直接拒絕）：
  - `reserved_minutes <= balance_minutes`：資料庫本身拒絕超額預留。
  - `UNIQUE(employee_id, idempotency_key)`：重複申請在資料庫層就擋下。
  - 角色、假別、狀態都有 `CHECK IN (...)`；分鐘數不得為負；外鍵指向員工表。
- **狀態轉移 trigger**：只允許 `PENDING_REVIEW → APPROVED / REJECTED`，其他改狀態的 UPDATE 一律中止。寫回同一個狀態不算轉移。
- **交易**：寫入一律 `BEGIN IMMEDIATE`（一開始就拿寫入鎖），成功 commit、任何例外 rollback。
- **查詢安全**：只用 `?` 參數化查詢；AST 測試（DB-09）確保 `execute` 的 SQL 都是字串常數，不能用 f-string、`%`、`.format()` 或字串相加組出來。
- **存取邊界**：整個 `app/` 只有 `adapters/sqlite/` 可以 import `sqlite3`（DB-10）；GET 端點用唯讀連線（`mode=ro`）。
- **檔案**：路徑由 `DATABASE_PATH` 設定；資料庫檔不進 git；POSIX 上建立時權限 `0600`。`PRAGMA user_version` 記錄 schema 版本，版本不符時拒絕啟動。
- **儲存單位**：時數一律存整數分鐘（1.5h 存 90），API 與畫面才換成小時。

並發預留見上方「餘額預留（樂觀鎖）」。

### LLM 最小權限

- LLM 只收到三樣東西：請假原文、`submitted_at`（換成台北時間，例 `2026-11-24T09:00:00+08:00`）、時區 `Asia/Taipei`（LLM-06、07）。
- LLM 不會收到員工 ID、姓名、餘額、請假規則、名錄或其他申請。這不只靠寫程式時小心：`parse(text, submitted_at)` 的參數裡本來就沒有這些資料，架構測試也禁止 LLM adapter import 名錄、repository、規則等模組。
- system prompt 會附上上班時間（08:30–17:30，午休 12:00–13:00），讓 LLM 能把「整天」「上午半天」轉成起訖時間。上班時間屬於解析需要的資訊，不是准駁規則。
- request 不帶 `tools`／`functions`，LLM 不能呼叫任何工具，只能回傳文字（LLM-08）。
- LLM 的輸出不會直接寫進資料庫；要不要核准、要不要寫入，只由 domain 的決策決定。
- 不記錄請假原文的 log。

### 身分（`app/adapters/identity/header.py`）

- 題目不做登入：`X-User-Id` header 當作 mock 身分，查名錄得到角色。缺 header 或員工不存在 → 401。
- 身分**只**來自 header：申請文字寫「幫 E002 請假」，仍以 header 的人建立。
- 正式環境以公司 IdP（OIDC／JWT）的 adapter 取代這一個檔案，domain、policy、use case 都不用改。

### 權限（`app/domain/policy.py`）

純函式 `can(principal, action, owner)`，沒定義的動作一律拒絕（deny by default）。

| 動作 | 員工 | 主管 | HR |
|---|---|---|---|
| 送出申請 | 只能替自己 | 只能替自己 | 只能替自己 |
| 查看申請（含原因與原文） | 自己的 | 自己的 + 直屬部屬 | 全部 |
| 查看餘額 | 自己的 | 自己的 + 直屬部屬 | 全部 |
| 審核轉人工申請、看待審清單 | ✗ | 直屬部屬的 | 全部 |
| 審核自己的申請 | ✗ | ✗ | ✗ |

- 看不到的資源回 **404**，內容和「不存在」完全相同，不洩漏資源存在；看得到但不能做（例：員工審核自己的申請）回 **403**。
- 主管看直屬部屬的申請**不遮罩**原因：轉人工的申請要讀原文才能判斷，遮掉就審不了；只遮原因、不遮原文也保護不了個資。病假原因等健康資訊的保護，交給公司的個資政策。

### 冪等

- `POST /leave-requests` 必須帶 `Idempotency-Key`，沒帶 → 400。
- 同一人、同一 key 重送 → 回傳第一次的結果（201），不再呼叫 LLM、不重複預留；同 key 但內容不同 → 422。不同人用同一個 key 互不影響。
- 兩個同 key 的請求**同時**送出：資料庫的 `UNIQUE(employee_id, idempotency_key)` 擋下後到的那筆（連同它的預留一起回滾），程式再查出先寫入的那筆回傳，不會出現 500（IDEM-05）。

### 審核

- 審核必須帶 `version`；版本不是目前的、或申請已不是待審 → 409。兩人同時審同一筆，只有一個成功（CONC-02）。
- 人工核准和自動核准走同一個「預留 + 寫入申請」交易。人工核准只重查餘額、不重跑其他規則；餘額已不足 → 409 `INSUFFICIENT_BALANCE`，申請維持待審。
- 申請沒有假別或時數（例 LLM 逾時、沒寫日期）時無法預留，核准回 422，只能駁回請員工重送。

## 規模考量：2,000 筆／天

- **LLM 呼叫**：每次呼叫有逾時（`LLM_TIMEOUT_SECONDS`），失敗最多再試 1 次，所以單筆申請**實際呼叫 LLM** 的時間最多 2 倍逾時。同時進行中的呼叫數不超過 `LLM_MAX_CONCURRENCY`，超過的請求排隊等待，不會一次打爆 LLM 供應商的限流；排隊時間目前沒有上限，不算在上述 2 倍逾時內（見「未完成與後續規劃」）（SCALE-02：上限 2、同時 5 個請求，實測最多 2 個同時進行）。LLM 故障時一律轉人工，服務本身不中斷。

- **估算**：平均 2,000 ÷ 86,400 秒 ≈ 0.02 筆／秒；假設 30% 集中在上班第一小時，尖峰 600 筆／小時 ≈ 0.17 筆／秒。吞吐量不是瓶頸，真正的風險是**並發寫入**（多人同時申請、多位主管同時審核）、**LLM 外部依賴**（延遲、限流、故障）與**個資外送**。
- **並發寫入**：預留與審核都用樂觀鎖（版本號），資料庫再用 `CHECK (reserved_minutes <= balance_minutes)` 當最後一道防線。實測：50 個並發申請（隨機員工）沒有 500，申請筆數 = 請求數，每位員工的預留剛好等於核准申請的時數（SCALE-03）。
- **API 無狀態**：所有狀態都在 repository，可以水平擴充；repository 是 port，SQLite 可以換成 Postgres。
- **個資**：parser 也是 port，可以換成內網的本地模型，原文不出公司。
- 本次不實作：Postgres、API gateway 與 rate limit、非同步佇列、多副本部署、監控與告警、本地模型部署（見「未完成與後續規劃」）。

## 評估

（M7 補上）

## 未完成與後續規劃

（被砍的項目會在同一個 commit 寫進這裡，註明原本的設計與沒做的原因）

- **LLM 排隊期限**：目前超過 `LLM_MAX_CONCURRENCY` 的請求會一直等到有空位。尖峰流量下（§7 估算約 0.17 筆／秒）排隊時間很短，所以先不處理。之後可以替排隊設定期限，逾期就記 `LLM_TIMEOUT` 轉人工，讓單筆申請的總等待時間有上限。
- **`DECISION_MODE=recommend`**：系統只給建議、每筆都交給當班主管確認。還在等出題主管回覆是否需要，所以先不做；目前設成 `recommend` 會拒絕啟動（fail-closed）。要做時需要決定建議存在哪裡，以及主管確認前要不要先預留餘額。
- **主管審核時補資料**：目前轉人工的申請如果缺假別或起訖時間（例 LLM 逾時、沒寫日期），主管不能核准，只能駁回，請員工重送（REV-01）。之後可以讓主管在審核時填上假別與起訖時間，系統照樣重算時數、檢查日曆與餘額後才預留，並把主管填的資料另外存成「更正紀錄」，不覆蓋 LLM 的解析結果，事後才查得出資料來源。M6 沒做的原因：要多 4～6 條 AC、可能要改 schema，M6 預算不夠；這類申請不多，員工重送的成本也低。
- **行事曆自動同步**：目前假日資料是用 `scripts/fetch_holidays.py` 手動下載到 `data/holidays/`，服務執行時只讀本地檔。刻意不在每次請假時直接連政府 API，原因有兩個：外部服務故障時每筆請假都會受影響，而且測試與評估的結果要能重現。之後打算改成排程定期下載，資料有變動就開 PR 讓人確認；服務啟動時也會檢查下一年度的資料有沒有載入，沒有就發出警告。
