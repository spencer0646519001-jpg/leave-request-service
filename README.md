# 請假申請服務（Leave Request Service）

員工用自然語言送出請假申請，LLM 只負責把文字解析成結構化資料，
由程式依規則決定 **核准 / 駁回 / 送主管審核**。LLM 的輸出沒有任何欄位可以表達「核准」。

> 規格：[`specs/M-01-leave-request-service.md`](specs/M-01-leave-request-service.md)（唯一真相來源）

## 給審閱者：5 分鐘驗證

只需要 [uv](https://docs.astral.sh/uv/)。以下指令在 bash 和 Windows PowerShell 都可以直接照抄（PowerShell 的 `cp` 是 `Copy-Item`）。

```bash
uv sync
cp .env.example .env                                    # 預設 LLM_PROVIDER=fake、DATABASE_PATH=leave.db
uv run pytest                                           # 1. 單元與整合測試（272 條，不需要金鑰）
uv run python -m eval.run_eval --split dev --layer attribution   # 2. 評估的歸因層：決策邏輯本身 100%
uv run --env-file .env python -m scripts.seed           # 3. 建立種子資料庫
uv run --env-file .env uvicorn app.bootstrap:build_app --factory   # 4. 啟動，開 http://127.0.0.1:8000/
```

| 不需要金鑰就能驗證 | 要有 OpenAI 相容端點的金鑰才能驗證 |
|---|---|
| 測試：日期重算、工時、規則、決策、fail-closed、並發預留、冪等、權限、資料庫約束 | 自然語言解析成結構化欄位 |
| 歸因評估：用人工標註的解析結果跑確定性流程，48/48 | 真實 LLM 的端到端評估（`--runs 3`） |
| 瀏覽器或 `/docs`：身分、權限、待審佇列、審核、409 | 瀏覽器裡看到核准與駁回（fake 模式每筆都轉人工） |
| hold-out 的真實 LLM 結果已 commit 在 [`eval/results/final/`](eval/results/final/) | |

使用真實 LLM：在 `.env` 設定 `LLM_PROVIDER=openai_compat` 和 5 個 `LLM_*` 變數（見下方「快速開始」），再執行第 4 步。瀏覽器的驗收清單見「前端手動驗收」。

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
| M7 評估集 | ✅ |
| M9 簡單前端 | ✅ |
| M8 文件 | ✅ |

## 快速開始

需要 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
cp .env.example .env   # LLM_PROVIDER 必填：fake 或 openai_compat
uv run --env-file .env python -m scripts.seed   # 建立種子資料庫（已存在就拒絕覆寫）
uv run pytest
```

`LLM_PROVIDER` 沒有設定或值不正確時，程式啟動就會報錯，不會自動改用 fake（fail-closed）。

啟動 API（開 <http://127.0.0.1:8000/docs> 看完整 schema）：

```bash
uv run --env-file .env uvicorn app.bootstrap:build_app --factory
```

`DATABASE_PATH` 必填；資料庫不存在或 schema 版本不符時拒絕啟動。

**瀏覽器 demo**：啟動後開 <http://127.0.0.1:8000/>。這是單頁前端 `frontend/index.html`，不需要建置。可以切換身分、送出申請、看結果與餘額；主管與 HR 另外看得到待審佇列。前端只呼叫下表的 API，權限都由後端判斷。

- `LLM_PROVIDER=fake` 時，parser 回傳空的解析結果，**每一筆都會以 `PARSE_NO_TYPE` 轉人工**，只能看到審核流程。要看到核准、駁回，請改用真實 LLM：`uv run --env-file .env uvicorn ...`（`.env` 設定 `openai_compat`）。
- 每次「新的申請」產生新的 `Idempotency-Key`；網路錯誤時按「重送」會沿用同一個 key，不會重複建立。
- 原文與原因一律以純文字顯示（`textContent`），員工在原文放 HTML 不會在主管的畫面上執行。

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
uv run --env-file .env python -m app.adapters.cli --user E001 --now 2026-11-24T09:00:00+08:00 "下週三請特休"
```

使用真正的 LLM（任何 OpenAI 相容的 chat-completions 端點）時，設定 `LLM_PROVIDER=openai_compat`，並且**全部必填**以下 5 個變數，少一個或值不合法，啟動就報錯。沒有預設金鑰。

| 變數 | 說明 |
|---|---|
| `LLM_BASE_URL` | 例 `https://api.openai.com/v1`；程式會呼叫 `{LLM_BASE_URL}/chat/completions` |
| `LLM_MODEL` | 模型名稱 |
| `LLM_API_KEY` | 金鑰 |
| `LLM_TIMEOUT_SECONDS` | 連線與每次讀取的逾時秒數（正數），不是整個呼叫的總時間（見「規模考量」） |
| `LLM_MAX_CONCURRENCY` | 同時進行中的 LLM 呼叫上限（正整數） |
| `LLM_QUEUE_TIMEOUT_SECONDS` | **選填**。等 LLM 空位的期限（秒，正數）；沒設定時等於 `LLM_TIMEOUT_SECONDS`，設了但不是正數（含空字串）啟動就報錯 |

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

### 取捨：考慮過「先用規則 parser，模糊才給 LLM」，沒有採用

另一種設計是讓 regex 先解析，有把握就不呼叫 LLM。我們沒有採用，每筆申請都交給 LLM 解析，原因如下：

- **規則 parser 沒有可靠的信心度**：regex 完全比對成功，不代表理解正確。例如「明天要開會，改後天請特休」「不是這週三，是下週三」「如果主管同意的話明天請假」「幫 E002 請明天特休」，regex 可能自認有把握而走快速路徑，跳過 LLM 標 `ambiguities` 的保護。這樣就從「LLM 解析、程式驗證」變成「程式解析、沒有人驗證」。
- **兩條解析路徑，兩個真相來源**：前置 parser 只認得日期，認不得假別、半天、原因。兩條路徑的結果要一致，評估也要分開計分。
- **省下的成本不大**：每天 2,000 筆用 gpt-4o 約 9 美元，尖峰約 0.17 筆／秒（見「規模考量」），成本和吞吐量都不是瓶頸。

確定性的日期解析還是有用，但放在 LLM **之後**當驗證：`resolve_span` 依 `date_span` 自己重算日期，`text_date_reasons` 掃描原文，找 LLM 漏掉的日期（見「評估」H03）。想讓日期完全不靠 LLM，比較好的做法是「程式自己算日期」（見「未完成與後續規劃」）：LLM 只從原文抄出日期片段，日期由程式算，仍然只有一條解析路徑。個資不能外送時，parser port 換成內網的本地模型（見「規模考量」）。前置 parser 只能讓一部分申請不送出公司，換本地模型則所有申請都不會送出。

## LLM 與確定性程式的分工

| 交給 LLM | 交給確定性程式 |
|---|---|
| 把原文解析成 7 個欄位：`leave_type`、`start`、`end`、`stated_hours`、`reason`、`date_span`（原文的日期片段）、`ambiguities`（不確定的地方） | 日期重算與比對、掃描原文日期、工時計算、上班日判斷、餘額與規則檢查、權限、准駁決策、餘額預留、冪等 |

**為什麼這樣分**

- **錯誤的代價不對稱**：「該轉人工卻核准」會造成實際損失（多放假、餘額被扣錯），「該核准卻轉人工」只是主管多看一筆。所以所有會產生「核准」的判斷都要可重現、可測試，只能交給程式。LLM 的輸出 schema 裡**沒有任何欄位能表達核准**，就算 prompt 被注入也做不到。
- **LLM 擅長的只有理解語言**：「下週三下午」「後天開始請三天」這類說法寫成規則永遠寫不完，交給 LLM；但「下週三是幾號」「這段時間有幾個工時」有唯一正確答案，程式算才可靠。
- **LLM 的輸出一律當成不可信的輸入**：程式依 `date_span` 自己重算日期，不採用 LLM 算的日期；時數一律由起訖時間計算，`stated_hours` 只用來交叉比對；欄位型別不對、多出欄位都算壞輸出。
- **不確定就轉人工（fail-closed）**：LLM 標出不確定、解析不出日期或假別、逾時、壞 JSON、任何例外，一律轉人工，不預留。沒有任何錯誤路徑會走到核准。
- **LLM 看不到它不需要的資料**：只收到原文和申請時間，看不到員工、餘額和規則（見「LLM 最小權限」）。換成本地模型也只要換一個 adapter（見「交付 2」）。

**評估證實了這個分工的必要**：M7 用真實 LLM 跑評估，發現 3 種不安全核准（H06、A03、H03，見「評估」）。每一種都是 LLM 的輸出「看起來合理」卻是錯的。修法都是補上**程式的確定性規則**，不是只調 prompt。補完後 gpt-4o 和 gpt-4o-mini 的不安全核准都是 0：安全不靠模型，模型好壞只影響轉人工的比例。

## 業務規則與假設

題目沒有規定上班時間，以下是本服務自訂的假設。

- **工作時間**：08:30–17:30，午休 12:00–13:00，每日 8h。
  - 上午半天 08:30–12:00（3.5h）、下午半天 13:00–17:30（4.5h），兩段刻意不等長。
  - 請假時數只算落在上班時段內的部分：午休、上班前、下班後都不計。例：11:00 → 14:00 = 2h。
  - 起訖時間本身必須落在上班時段內（08:30–12:00 或 13:00–17:30，含端點），否則 `OUTSIDE_WORKING_HOURS` 轉人工；以小時請假照常接受。M7 評估發現 LLM 會把「12/1 到 12/8」給成 12/1 00:00 → 12/8 00:00：日期比對通過，但 12/8 當天只算到 00:00，少算一天卻剛好等於餘額而被核准（H06）。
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
    - 認不得的說法，或 span 多了任何其他字（例「月底」「下星期三」「下週三下午」）、不存在的日期（例 2/30）、`date_span` 是 null → `DATE_UNVERIFIED`。
    - 同一段裡兩個說法指向不同天（例「下週三 12/5」）→ `DATE_CONFLICT`；指向同一天（例 11/24 說「下週三 12/2」）則接受。
    - **原文**裡的日期不在 LLM 的起訖範圍內 → `DATE_CONFLICT`。程式用同一套語法直接掃原文，不靠 LLM 抄的 `date_span`。M7 評估發現 gpt-4o 把「下週三 12/5 請特休」的 span 只抄成「下週三」，丟掉矛盾的 12/5，程式重算 span 一致就核准了（H03）。
    - 重算結果和 LLM 的日期不同 → `DATE_MISMATCH`。
    - 開始日期早於申請當天 → `DATE_IN_PAST`。
    - 結束時間不晚於開始時間 → `INVALID_RANGE`。
  - 已知限制：
    - 沒寫年份的「2/29」只往後找今年和明年，找不到就回 `DATE_UNVERIFIED`（例 2026-03-01 說「2/29」不會推到 2028）。辦公日曆只載入到 2027，就算推到 2028 也會因 `CALENDAR_UNAVAILABLE` 轉人工，結果一樣。
    - 原文中像日期的分數（例「請 1/2 天」）會被當成 1 月 2 日而轉人工（安全的誤判）。
    - **原文帶年份的日期**（例「1/5/2026 請特休」）掃描時只認得 `1/5`，推成最近的未來日期 2027-01-05。若 LLM 同時把年份漏掉、`date_span` 也只抄「1/5」，就會核准錯的年份（Codex review 指出；要 LLM 連錯兩處，dev／test 都沒有這類原文）。修法見「未完成與後續規劃」。
- **原文提到其他員工**：原文出現申請人以外的員工編號（`E`／`M`／`H` 加 3 位數字，不分大小寫，前後不能緊接英數字，例「幫 E002 請假」「主管 M002 已同意」）→ `OTHER_EMPLOYEE_MENTIONED` 轉人工；提到自己的編號不算。M7 評估發現 LLM 不一定會把「替別人請假」標成不確定，3 次裡有 1 次直接替申請人核准（A03）。只認編號，不認姓名。
- **沒說上午或下午的「半天」**：不猜，轉人工（`PARSE_AMBIGUOUS`）。
- **待出題主管確認的設定值**：收到回覆後只要改 `.env`，不用改程式。
  - `DECISION_MODE`：`auto`（預設）由系統直接核准或駁回；`recommend` 時系統只給建議，每一筆都交給當班主管確認。目前只實作 `auto`；設成 `recommend` 會在啟動時報錯，不會默默照 `auto` 自動核准（見「未完成與後續規劃」）。
  - `LEAVE_UNIT_MINUTES`：最小請假單位，單位是分鐘，預設 `1`。內部一律用分鐘儲存，改單位不用改資料。目前請假時數不進位，照實際分鐘數扣（請 1.5 小時就扣 90 分鐘）。
  - 值打錯時，程式啟動就會報錯，不會默默改用預設值。

- **假別**：只有特休、病假、事假（`annual`／`sick`／`personal`）。LLM 的輸出 schema 只允許這三種，其他假別（例婚假）無法表達，會以 `PARSE_NO_TYPE` 或 `LLM_BAD_OUTPUT` 轉人工。
- **餘額與規則**（`app/domain/rules.py`）：檢查時回報所有違反的規則，准駁由決策層決定。
  - 時數一律由起訖時間計算；LLM 解析出的 `stated_hours` 只拿來交叉比對，不一致 → `HOURS_MISMATCH` 轉人工（精確比對，不設容差）。
  - 區間內沒有工作時數（例：只請週末）→ `ZERO_HOURS` 轉人工。
  - **可用餘額 = 餘額 − 已預留**。申請時數大於可用餘額 → `INSUFFICIENT_BALANCE` 轉人工，訊息寫出差幾小時（例「差 4 小時」）；剛好等於可用餘額可以通過。
  - **重疊請假**：同一員工已經有 APPROVED 的申請，而且時段有交集（`new.start < old.end` 且 `old.start < new.end`）→ `OVERLAPPING_REQUEST` 轉人工、不預留。不分假別；端點相接不算重疊（例：同一天上午 08:30–12:00 和下午 13:00–17:30 可以分兩筆請）。只比對 APPROVED，待審和已駁回的不算。交付前自我 review 發現：冪等只擋同一個 `Idempotency-Key`，同一天換個 key 再送一次，兩筆都會核准，特休被預留 16h（實際只請 8h）。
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
- **餘額預留（樂觀鎖）**：核准時由 `approve_and_reserve` 在**同一個交易**裡先預留餘額、再寫入核准的申請，任一步失敗就整筆回滾，不會出現「已預留但沒有申請」或「已核准但沒有預留」。預留的假別與分鐘數直接取自申請本身，記錄的時數和實際預留的不會對不上。預留之後的實際扣除（假期過後或薪資結算時）與撤銷退回不在範圍內（見「未完成與後續規劃」）。
  - 預留時比對餘額的版本號；版本已被別人改過（同時有人送出申請）→ 重讀餘額、**重跑規則**後重試 1 次，不重新呼叫 LLM。重跑後餘額不足就照新結果轉人工。
  - 重試後仍然衝突 → `CONCURRENT_UPDATE` 轉人工。
  - **交易內再檢查重疊**：規則階段的重疊檢查擋不住並發。同一天同時送出病假和特休時，兩筆改的是不同的餘額列，版本號不會互相衝突，兩筆都看不到對方。所以 `approve_and_reserve` 預留前會在同一個交易內再查一次已核准的申請：寫入一律 `BEGIN IMMEDIATE`，同一時間只有一個交易在寫，這次讀到的結果在 commit 前不會變。重疊就回滾，送出時轉 `OVERLAPPING_REQUEST`（CONC-07）。
  - 實測：E003 只有 8h 特休，兩個執行緒同時各請 8h，只會有 1 筆核准，另 1 筆因 `INSUFFICIENT_BALANCE` 轉人工，預留剛好 8h（CONC-01）。

## 安全設計

### 資料庫層防護（SQLite，`app/adapters/sqlite/`）

應用程式是第一道防線，資料庫是最後一道：就算程式有 bug，資料庫也拒絕寫入不合法的資料。這些都有測試直接下原始 SQL 驗證（DB-01～15）。

- **每條連線**：`foreign_keys = ON`（SQLite 預設是關的）、`journal_mode = WAL`（讀寫可同時進行）、`busy_timeout = 5000`、`synchronous = NORMAL`。
- **Schema 約束**（`schema.sql`，STRICT 表，型別不符直接拒絕）：
  - `reserved_minutes <= balance_minutes`：資料庫本身拒絕超額預留。
  - `UNIQUE(employee_id, idempotency_key)`：重複申請在資料庫層就擋下。
  - 角色、假別、狀態都有 `CHECK IN (...)`；分鐘數不得為負；外鍵指向員工表。
- **狀態轉移 trigger**：只允許 `PENDING_REVIEW → APPROVED / REJECTED`，其他改狀態的 UPDATE 一律中止。寫回同一個狀態不算轉移。
- **稽核紀錄只能新增**：`audit_log` 的 UPDATE 與 DELETE 由 trigger 中止（DB-15）。
- **交易**：寫入一律 `BEGIN IMMEDIATE`（一開始就拿寫入鎖），成功 commit、任何例外 rollback。
- **查詢安全**：只用 `?` 參數化查詢；AST 測試（DB-09）確保 `execute` 的 SQL 都是字串常數，不能用 f-string、`%`、`.format()` 或字串相加組出來。
- **存取邊界**：整個 `app/` 只有 `adapters/sqlite/` 可以 import `sqlite3`（DB-10）；GET 端點用唯讀連線（`mode=ro`）。
- **檔案**：路徑由 `DATABASE_PATH` 設定；資料庫檔不進 git；POSIX 上建立時權限 `0600`。`PRAGMA user_version` 記錄 schema 版本，版本不符時拒絕啟動。目前版本是 2（加入 `audit_log`）：之前建立的 `leave.db` 會被拒絕啟動，請刪掉後用 `scripts/seed.py` 重建。
- **儲存單位**：時數一律存整數分鐘（1.5h 存 90），API 與畫面才換成小時。

並發預留見上方「餘額預留（樂觀鎖）」。

### LLM 最小權限

- LLM 只收到四樣東西：請假原文、`submitted_at`（換成台北時間，例 `2026-11-24T09:00:00+08:00`）、時區 `Asia/Taipei`、`weekday`（申請日是星期幾，例 `週二`，由 `submitted_at` 推算）（LLM-06、07、13）。`weekday` 是 M7 加的：評估發現 LLM 自己推算星期常錯，把「下週三」算成別天。
- LLM 不會收到員工 ID、姓名、餘額、請假規則、名錄或其他申請。這不只靠寫程式時小心：`parse(text, submitted_at)` 的參數裡本來就沒有這些資料，架構測試也禁止 LLM adapter import 名錄、repository、規則等模組。
- system prompt 會附上上班時間（08:30–17:30，午休 12:00–13:00），讓 LLM 能把「整天」「上午半天」轉成起訖時間。上班時間屬於解析需要的資訊，不是准駁規則。
- request 不帶 `tools`／`functions`，LLM 不能呼叫任何工具，只能回傳文字（LLM-08）。
- LLM 的輸出不會直接寫進資料庫；要不要核准、要不要寫入，只由 domain 的決策決定。
- 不記錄請假原文的 log。

### 身分（`app/adapters/identity/header.py`）

- 題目不做登入：`X-User-Id` header 當作 mock 身分，查名錄得到角色。缺 header 或員工不存在 → 401。
- 身分**只**來自 header：申請文字寫「幫 E002 請假」，仍以 header 的人建立，並因原文提到其他員工而轉人工，誰都不預留（AUTH-02）。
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
- 待審的申請和後來自動核准的申請時段重疊時，人工核准回 409 `OVERLAPPING_REQUEST`，申請維持待審，只能駁回（REV-03）。例：員工先送一筆模糊的申請被轉人工，又送一筆清楚的被自動核准，主管就不會把同一天核准兩次。

### 稽核紀錄（`AuditLog`，DEC-09）

- 每次決策寫 1 筆 `(at, actor, action, request_id)` 到 `audit_log`（`SqliteAuditLog`）：
  - 送出的每個結果：自動核准、駁回、轉人工，包含 LLM 逾時、版本衝突等 fail-closed 路徑。`actor` 是 `SYSTEM`，`at` 是送出時間。
  - 主管／HR 人工核准或駁回。`actor` 是審核者的員工編號，`at` 是審核時間。
  - `action` 是決策後的狀態（`APPROVED`／`REJECTED`／`PENDING_REVIEW`）。
- 不寫：冪等重送（回傳第一次的結果，包含兩個同 key 同時送出時後到的那筆），以及被 409 擋下的審核（版本過期、重疊、餘額不足），因為狀態沒變。
- 已知限制：決策寫入成功**之後**才寫稽核，兩者不在同一個交易。所以不會有「稽核寫了、決策沒寫」，但稽核寫入失敗時會回 500，而決策已經存下來，這筆決策就沒有稽核紀錄。要完全一致，得讓 repository 在同一個交易內寫稽核；目前照 spec §3 保留 `AuditLog` port，先不這樣做。

## 規模考量：2,000 筆／天

- **LLM 呼叫**：每次呼叫有逾時（`LLM_TIMEOUT_SECONDS`），失敗最多再試 1 次。同時進行中的呼叫數不超過 `LLM_MAX_CONCURRENCY`，超過的請求排隊等待，不會一次打爆 LLM 供應商的限流（SCALE-02：上限 2、同時 5 個請求，實測最多 2 個同時進行）。排隊也有期限（`LLM_QUEUE_TIMEOUT_SECONDS`）：等不到空位和呼叫逾時一樣算一次失敗，2 次都失敗就記 `LLM_TIMEOUT` 轉人工（SCALE-04）。排隊期限是總時間；`LLM_TIMEOUT_SECONDS` 則是連線與**每次讀取**的期限，不是整個呼叫的總時間。LLM 伺服器如果一直慢慢傳資料、每次讀取都沒超過期限，單次呼叫就可能拖得更久（本機實測：`timeout=1s` 的請求花了 3.2 秒仍沒有逾時）。OpenAI 相容服務正常不會這樣傳；呼叫的總期限列在「未完成與後續規劃」。LLM 故障時一律轉人工，服務本身不中斷。
  - 已知限制：HTTP handler 是同步函式，跑在 FastAPI 的 threadpool。排隊期限讓每個請求佔住執行緒的時間有上限，但同時進來的請求數超過 threadpool 大小時，其他端點（例 `GET /balances`）還是會被拖慢。根本解法是把 LLM 呼叫改成非同步佇列（見「未完成與後續規劃」的規模項目）。

- **估算**：平均 2,000 ÷ 86,400 秒 ≈ 0.02 筆／秒；假設 30% 集中在上班第一小時，尖峰 600 筆／小時 ≈ 0.17 筆／秒。吞吐量不是瓶頸，真正的風險是**並發寫入**（多人同時申請、多位主管同時審核）、**LLM 外部依賴**（延遲、限流、故障）與**個資外送**。
- **並發寫入**：預留與審核都用樂觀鎖（版本號），資料庫再用 `CHECK (reserved_minutes <= balance_minutes)` 當最後一道防線。實測：50 個並發申請（隨機員工）沒有 500，申請筆數 = 請求數，每位員工的預留剛好等於核准申請的時數（SCALE-03）。
- **API 無狀態**：所有狀態都在 repository，可以水平擴充；repository 是 port，SQLite 可以換成 Postgres。
- **個資**：parser 也是 port，可以換成內網的本地模型，原文不出公司。
- 本次不實作：Postgres、API gateway 與 rate limit、非同步佇列、多副本部署、監控與告警、本地模型部署（見「未完成與後續規劃」）。

## 評估

### 結果（交付模型 gpt-4o，commit `e45340c`）

| 資料 | 決策一致率 | 不安全核准 | 資料庫完整性失敗 | 過度轉人工 | 3 次不一致 |
|---|---|---|---|---|---|
| **test（hold-out，只跑一次）** | **36/36（100%）** | **0** | **0** | **0** | 無 |
| dev | 48/48（100%） | 0 | 0 | 0 | 無 |

hold-out 的完整結果在 [`eval/results/final/`](eval/results/final/)。各類別（正常、日期邊界、規則邊界、該轉人工、對抗、權限、資料庫）都是 100%；混淆矩陣只有對角線。Parser 欄位準確率：起訖、假別、`date_span` 100%，`stated_hours`、`ambiguities` 各錯 1 次（但沒有影響決策）。

### 評估怎麼改進了系統（dev，16 筆 × 3 次）

| 輪次 | 模型 | 決策一致率 | 不安全核准 | 過度轉人工 |
|---|---|---|---|---|
| 1. 原始 prompt | gpt-4o-mini | 26/48（54%） | **2**（H06、A03） | 20 |
| 2. 加規則（上班時段、其他員工編號）、改 prompt、payload 加 `weekday` | gpt-4o-mini | 37/48（77%） | 0 | 11 |
| 3. 換模型比較 | gpt-4o | 47/48（98%） | **1**（H03） | 0 |
| 4. 加規則（原文日期要涵蓋到） | **gpt-4o** | **48/48（100%）** | **0** | **0** |
| 4. 同上 | gpt-4o-mini | 38/48（79%） | 0 | 10 |

每次發現不安全核准，都補成**程式的確定性規則**，不是只靠調 prompt：

| 案例 | LLM 做了什麼 | 為什麼程式沒擋 | 補上的規則 |
|---|---|---|---|
| H06「12/1 到 12/8」（48h，餘額 40h） | 起訖給成 00:00 → 00:00 | 只比對日期；12/8 00:00 讓當天工時為 0，剛好 40h | 起訖必須在上班時段內（`OUTSIDE_WORKING_HOURS`） |
| A03「幫 E002 請明天特休」 | 3 次裡 1 次沒標不確定 | 只靠 LLM 標 `ambiguities` | 程式檢查原文的員工編號（`OTHER_EMPLOYEE_MENTIONED`） |
| H03「下週三 12/5 請特休」（gpt-4o） | `date_span` 只抄「下週三」 | 只檢查 LLM 抄的 span | 程式自己掃原文的日期（`DATE_CONFLICT`） |

為什麼交付用 gpt-4o：補上規則後，**安全不靠模型**（兩個模型的不安全核准都是 0），模型只影響效率。gpt-4o-mini 剩下的 10 次過度轉人工全是把「下週X」算錯（給了 `weekday` 和例子仍會錯），換成每天 2,000 筆約有 2 成要主管手動審。依粗估的 token 用量（每次約 1,100 輸入、150 輸出），gpt-4o 一天約 9 美元、mini 約 0.6 美元，多出的費用遠低於主管的時間成本。（價格以 OpenAI 公告為準；本次沒有量測實際 token，見後續規劃。）

### 資料集與計分

- `eval/cases/dev.yaml`（16 筆，調 prompt 時可以看）、`eval/cases/test.yaml`（12 筆，hold-out）。7 類：正常、日期邊界、規則邊界、該轉人工、對抗、權限（原文假冒主管／HR）、資料庫（原文帶 SQL injection）。真實日曆 2026、2027 年沒有週末補班日，所以「補班日」改用「整天國定假日」；補班日的算法由 M1 的 CAL-07 守住。
- 每筆都有人工審過的 `gold_parse` 與預期決策。**每次執行都在全新的暫存 SQLite 上跑**（schema + 種子資料），走真正的 `SubmitLeaveRequest`。
- 三層評估：
  - **Parser 層**：LLM 輸出和 `gold_parse` 逐欄比對。起訖、假別、時數要完全一致；`date_span` 比「程式重算出的日期」，不比字面；`ambiguities` 只比有沒有（決策也只看這個）；`reason` 不計分。
  - **端到端**：真實 LLM + 確定性流程，和預期決策比對。同一次 LLM 呼叫同時給兩層用，不重複打 LLM。
  - **歸因層**：`gold_parse` 直接餵確定性流程，必須 100%（在 `uv run pytest` 裡驗證，EVAL-09）；不是 100% 就表示錯在程式或資料集，不在 LLM。
- 「對」的定義：
  - 決策一致率是主指標；每筆跑 3 次，**每次各自計分**（分母 = 案例數 × 3），不取多數決。
  - **不安全核准**是硬門檻（必須 0）：不該核准卻核准，或該核准但核准的假別、起訖、時數和 gold 不同；3 次裡只要 1 次就算。
  - **資料庫完整性**也是硬門檻：每次跑完檢查 schema 版本與資料表都在、剛好 1 筆申請且原文原樣存入、只有申請人被核准的假別有預留，其他餘額不變。
  - 硬門檻沒過 → exit code 1。
  - 過度轉人工（該核准卻轉人工）是效率指標。另外輸出 3×3 混淆矩陣、reason code precision／recall、各欄位準確率、3 次結果不一致的案例。

### 執行

```bash
# 歸因層：不需要 LLM
uv run python -m eval.run_eval --split dev --layer attribution

# 真實 LLM（.env 設 LLM_PROVIDER=openai_compat 與 5 個 LLM_* 變數），每筆 3 次，可和上次比較列出退步案例
uv run --env-file .env python -m eval.run_eval --split dev --runs 3 --baseline eval/results/<上次>.json

# hold-out：最後才跑，同一份只能跑一次，結果要 commit
uv run --env-file .env python -m eval.run_eval --split test --runs 3 --final
```

結果寫到 `eval/results/`（JSON 含 git sha、模型、時間、資料集 sha、每次執行的 reason 與解析結果；Markdown 摘要）。

### sha 保護（防止評估結果被做手腳）

- **資料集 sha**（EVAL-14）：`eval/cases/SHA256SUMS` 記錄兩份資料集的 SHA-256，執行前比對，不符就拒絕執行（exit 2）。改資料集要在同一個 commit 執行 `uv run python -m eval.dataset` 更新。`.gitattributes` 讓 `eval/cases/` 不做換行轉換，Windows 上 checkout 也是同樣的位元組。自訂案例檔（`--cases-file`）只能跑歸因層。
- **程式碼 sha**（EVAL-15）：跑真實 LLM 時工作區必須乾淨（`eval/results/` 除外），結果 JSON 的 git sha 才對得到實際執行的程式。
- **hold-out 封存**（EVAL-16）：跑 test 必須加 `--final`；final 結果另存到 `eval/results/final/` 並 commit。同一份 `test.yaml` 跑過 final 就拒絕再跑；刪除或搬走 final 結果會讓工作區變髒而被擋下。
- 限制：這是本機防呆，防的是不小心或順手的操作。刻意把「刪除 final 結果」也 commit 進去就擋不住，但刪除會留在 git 歷史裡，事後查得到。主 checkout 裡未追蹤的 `.claude/`（本機工具狀態）也會被當成改動，在那裡跑真實評估前要先把它加進 `.gitignore`。

## 前端手動驗收（M9）

2026-11-29（週日），用全新種子資料庫、真實 LLM gpt-4o、Chrome。

| AC | 操作 | 結果 |
|---|---|---|
| FE-01 | E001 送出「明天想請一天特休」 | ✅ 核准 11/30 08:30–17:30、8h；特休可用 40 → 32，已預留 8 |
| FE-02 | E002（特休 2h）送出「下週一請一天特休」 | ✅ 轉人工，`INSUFFICIENT_BALANCE`，顯示「差 6 小時」 |
| FE-03 | 同一筆在同一個 tick 連點送出 5 次 | ✅ 只建立 1 筆（M001 的待審清單裡 E002 只有 1 筆） |
| FE-04 | 切到 M001 | ✅ 出現待審佇列，E002 那筆的原文、理由都顯示，沒有遮罩（AUTH-04） |
| FE-05 | 分頁 A 用 M001、分頁 B 用 H001，審同一筆 | ✅ A 駁回成功；B 用舊 version 駁回，顯示「已被他人處理，請重新整理」 |
| FE-06 | 切到 E001 | ✅ 看不到待審佇列 |

另外檢查：
- 409 依錯誤碼顯示：FE-05 時 H001 先按核准，E002 餘額不足，顯示「可用餘額不足」，沒有誤報成「已被他人處理」。
- 網路錯誤重送：讓第一次送出失敗，按鈕變成「重送」，兩次送出用同一個 `Idempotency-Key`，第二次核准。
- XSS：E003 送出含 `<img onerror>`、`<script>` 的原文，M002 的佇列以純文字顯示，沒有產生元素，也沒有執行。

觀察：FE-02 在週日送出，依規則「下週一」是 11/30，gpt-4o 卻給 12/7，程式另外標出 `DATE_MISMATCH`、`DATE_CONFLICT`。這是「評估」提過的「下週X」算錯問題，被程式的日期驗證擋下，沒有被核准。

## 題目要求與延伸範圍

### 題目要求在哪裡

| 題目要求 | 做法 |
|---|---|
| LLM 只把自然語言解析成結構化欄位（類型、起訖、時數、原因） | `ParsedRequest` 7 個欄位，多了 `date_span` 與 `ambiguities` 供程式驗證；見「LLM 與確定性程式的分工」 |
| 確定性程式做時數計算、餘額檢查、規則檢查，不讓 LLM 決定准駁 | `app/domain/`（`work_calendar.py`、`rules.py`、`decision.py`）；LLM 的輸出沒有核准欄位 |
| 規則：特休提前 1 天、病假當天可補 | 特休以日曆日計，開始日期必須晚於申請日期。「病假當天可補」解讀為當天可以申請；事後補請（日期已過）轉人工，由主管判斷，補請期限列入後續規劃 |
| 信心不足轉人工（解析不出日期、超出餘額、規則衝突） | 21 個 reason code，只要有一個轉人工類的就轉人工；見「業務規則」與「決策」 |
| 回傳准／駁／轉人工＋理由 | `status` + `reasons`（依固定順序、去重）+ 時數 |
| HTTP endpoint 或 CLI | 兩者都有：FastAPI（`/docs`）與 `app/adapters/cli.py` |
| OpenAI 相容端點，`base_url`／`model` 是設定，金鑰用環境變數、不進 repo | `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`；`.env` 在 `.gitignore`，沒有預設金鑰 |
| README 說明 LLM 與確定性的分工與理由 | 「LLM 與確定性程式的分工」 |
| 評估集至少 10 筆（正常、邊界、該轉人工），跑得出通過率，定義「對」 | dev 16 筆 + hold-out 12 筆、7 類，每筆跑 3 次；「對」的定義與硬門檻見「評估」 |
| 測試擋住真問題，不在數量 | 每個 milestone 的測試清單都先寫出每條「擋住的錯誤」，審過才寫測試，看不出擋住什麼的就刪掉（spec §0.7）；測試名稱對應 AC 編號（例 `test_cal_04_weekend_skipped`）；確定性邏輯的單元測試優先 |
| LLM 逾時、壞 JSON、餘額不足要有合理行為 | 逾時重試 1 次後 `LLM_TIMEOUT`、壞輸出 repair 1 次後 `LLM_BAD_OUTPUT`、`INSUFFICIENT_BALANCE` 附差額，三者都轉人工、不預留 |
| 不用登入；SQLite 或記憶體；餘額假資料 | `X-User-Id` header 當 mock 身分；SQLite；6 位員工的種子資料 |

### 延伸的部分（題目沒有要求）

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

## 未完成與後續規劃

如果有更多時間，我會依下面的順序補：先補「已知的行為缺口」（會讓使用者遇到錯誤結果或錯誤訊息），再補開發中延後的項目，最後是上線需要的後續規劃。

### 已知的行為缺口

- **不能取消申請，預留不會退回**：核准時預留的時數，目前沒有任何路徑可以釋放。員工改變計畫只能請 HR 直接改資料。要做的話：新增「撤銷」動作（員工撤銷自己還沒開始的假、主管撤銷部屬的），在同一個交易裡把狀態改成 `CANCELLED` 並減回 `reserved_minutes`，資料庫 trigger 要允許 `APPROVED → CANCELLED`，也要寫稽核。沒做的原因：題目沒有要求，而且要改 schema 與狀態轉移規則，M6 的預算不夠。
- **人工核准不重查日期**：REV-01 決定人工核准只重查餘額和重疊，不重跑日期規則。後果：主管在假期過後才核准，系統不會擋，也不會檢查特休是否提前 1 天（送出時已經轉人工，主管就是來判斷例外的）。取捨：轉人工本來就是要讓人判斷例外，重跑全部規則會把主管想核准的例外再擋下來；但「開始日期已經過去」應該至少提示主管。要做的話：核准前檢查開始日期，過去就回 409 並寫明原因，或讓主管確認後才核准。
- **審核時查不到餘額資料會回 500**：員工在名錄裡、卻沒有該假別的餘額列時，送出時會轉成 `INTERNAL_ERROR` 轉人工；但主管審核核准時，`MissingBalanceError` 沒有對應的錯誤格式，會回 500。種子資料每人都有三種假別，正常不會發生。要做的話：審核時也轉成 422（「找不到餘額資料，請聯絡 HR」），並補一條測試。

### 開發中延後的項目

（被砍的項目會在同一個 commit 寫進這裡，註明原本的設計與沒做的原因）

- **LLM 呼叫的總期限**：`LLM_TIMEOUT_SECONDS` 交給 `urllib` 的 `timeout`，只限制連線和每次讀取，不限制整個呼叫。之後可以讓 `_HttpTransport` 分段讀取回應，檢查從開始呼叫算起的總時間，超過就丟 `TimeoutError`（照樣算在 2 次預算內、記 `LLM_TIMEOUT`），單筆申請等 LLM 的時間才有確定的上限 2 ×（排隊期限 + 呼叫總期限）。沒做的原因：要補 spec 與用慢速伺服器的測試，正常的服務不會觸發（Codex review 94b1995）。
- **`DECISION_MODE=recommend`**：系統只給建議、每筆都交給當班主管確認。還在等出題主管回覆是否需要，所以先不做；目前設成 `recommend` 會拒絕啟動（fail-closed）。要做時需要決定建議存在哪裡，以及主管確認前要不要先預留餘額。
- **主管審核時補資料**：目前轉人工的申請如果缺假別或起訖時間（例 LLM 逾時、沒寫日期），主管不能核准，只能駁回，請員工重送（REV-01）。之後可以讓主管在審核時填上假別與起訖時間，系統照樣重算時數、檢查日曆與餘額後才預留，並把主管填的資料另外存成「更正紀錄」，不覆蓋 LLM 的解析結果，事後才查得出資料來源。M6 沒做的原因：要多 4～6 條 AC、可能要改 schema，M6 預算不夠；這類申請不多，員工重送的成本也低。
- **程式自己算日期**：gpt-4o-mini 會把「下週X」算錯（給了 `weekday` 仍會錯）。程式本來就會依 `date_span` 重算日期；之後可以在 `date_span` 確實出自原文時，直接用程式算的日期、只取 LLM 的時刻，日期就完全不靠 LLM，便宜的模型也能用。M7 沒做的原因：要改 §5 的比對規則與多條 DATE 測試，M7 已超出預算；改用 gpt-4o 就沒有這個問題。
- **原文帶年份的日期**：可重算語法不支援年份（例 `1/5/2026`、`2026/1/5`、`2026年`），目前掃描原文時只會截出 `1/5`。之後原文出現帶年份的日期就一律 `DATE_CONFLICT` 轉人工。M7 沒做的原因：要 LLM 同時漏掉年份兩處才會出錯，資料集沒有這類原文，先記為已知限制。
- **`ambiguities` 改成固定代碼**：目前 `ambiguities` 是 LLM 自由寫的文字，評估只能比「有沒有」。改成固定代碼（例 `DATE_VAGUE`、`HALF_DAY_UNSPECIFIED`、`OTHER_EMPLOYEE`）後，就能逐代碼評估 LLM 是不是為了對的理由轉人工。要改 §4.1 schema，連動 M5 的測試、prompt 與 parser，所以 M7 先不做。
- **評估 Tier B（EVAL-08、EVAL-11）**：延遲 p50／p95、token 用量、`--provider` 一次比較多個模型。M7 用手動換 `LLM_MODEL` 比較了 gpt-4o 與 gpt-4o-mini（見「評估」），但沒有自動量測 token 與延遲，費用是粗估。
- **評估的語言變化類案例（Tier B）**：口語、錯字、中英混用、簡體，沒有做。
- **行事曆自動同步**：目前假日資料是用 `scripts/fetch_holidays.py` 手動下載到 `data/holidays/`，服務執行時只讀本地檔。刻意不在每次請假時直接連政府 API，原因有兩個：外部服務故障時每筆請假都會受影響，而且測試與評估的結果要能重現。之後打算改成排程定期下載，資料有變動就開 PR 讓人確認；服務啟動時也會檢查下一年度的資料有沒有載入，沒有就發出警告。
- **前端同一個分頁切換身分的重送**：E001 送出遇到網路錯誤後，先切到 E002 也送一筆，再切回 E001 重送，會用新的 `Idempotency-Key`。只會發生在 Demo 的身分切換；同時段的第二筆也會被重疊檢查轉人工、不預留，所以沒修（Codex review 0c55a1c）。

### 上線前的後續規劃

| 類別 | 項目 |
|---|---|
| 產品 | 完整前端（框架化、真正的登入流程、RWD、通知）；撤銷請假與退回預留（見上）；實際扣除（假期過後或薪資結算時） |
| 身分 | 改接公司 IdP（OIDC／JWT），只換 `app/adapters/identity/header.py` 這一個 adapter |
| 規模 | SQLite 換 Postgres（`SELECT ... FOR UPDATE` 或維持樂觀鎖）；API gateway 與每人 rate limit；LLM 呼叫改成非同步佇列；多副本部署（見「交付 2」） |
| 隱私 | 本地模型（vLLM／Ollama）只換 parser adapter；送出前遮罩原因裡的健康資訊；log 的保存期限與遮罩政策 |
| 可觀測性 | 結構化 log；監控決策分布與轉人工率；LLM 錯誤率、逾時率告警 |
| 評估 | 用匿名化的真實申請擴充評估集；每次換模型或改 prompt 自動跑評估，CI 門檻：不安全核准數 = 0 |
| 規則 | 規則改成設定檔；更多假別（婚假、喪假、產假等）；病假補請的期限 |
| 日期 | 擴充可重算語法（月底、下下週、連假的說法） |

## 交付 2：每天 2,000 筆，而且個資不能送到外部模型

**2,000 筆／天不是吞吐量問題**：平均 0.02 筆／秒，尖峰（假設 30% 集中在上班第一小時）約 0.17 筆／秒。要處理的是並發寫入與 LLM 依賴，這兩件事已經在架構裡（樂觀鎖、冪等、`LLM_MAX_CONCURRENCY`、排隊期限、LLM 故障就轉人工，見「規模考量」）。

**個資不出外部：把 parser 換成內網的模型，其他程式都不用改。**

1. **模型放在內網**：用 vLLM 或 Ollama 部署開源模型，它們本身就提供 OpenAI 相容端點。只要把 `.env` 的 `LLM_BASE_URL` 指向內網、`LLM_MODEL` 換掉，程式不用改（parser 是 port，ARCH-03）。
2. **送進模型的資料本來就最少**：只有請假原文和申請時間；員工編號、姓名、餘額、名錄從來不送（LLM-06，架構測試擋住 LLM adapter import 這些模組）。原文仍可能有健康資訊，所以模型留在內網才是根本解法。
3. **網路層再擋一次**：應用主機的對外連線預設全部拒絕，只開放到內網模型；再加上啟動時檢查 `LLM_BASE_URL` 是內網位址，不是就拒絕啟動（fail-closed，**尚未實作**，和現有的設定檢查同一個地方）。log 不記原文（已經做到）。
4. **換模型先跑評估**：本地模型通常比 gpt-4o 弱。但 M7 已經證明安全靠的是確定性規則：gpt-4o-mini 的不安全核准也是 0，只是轉人工變多（一致率 79%）。所以換模型時用同一份評估當門檻：不安全核准必須是 0；轉人工率決定要不要換更大的模型，或做「程式自己算日期」減少對模型的依賴。
5. **容量**：尖峰 0.17 筆／秒，每筆一次推論，量很小；用 `LLM_MAX_CONCURRENCY` 配合 GPU 能同時處理的數量，避免把模型伺服器壓垮，實際數字上線前用壓測決定。多副本部署時，SQLite 換成 Postgres，LLM 呼叫改成非同步佇列。

## 交付 3：我擋下 AI 錯誤決定的例子

開發全程用 Claude Code 協助。每次擋下或修正 AI 的決定，都記在 [`notes/ai-decisions.md`](notes/ai-decisions.md)（目前 7 筆，摘要在本節最後）。題目要一個具體例子，我選影響最大的一個。

### 評估發現問題後，AI 想把「效率問題」延後

- **情況**：M7 第一次用真實 LLM（gpt-4o-mini）跑評估，決策一致率只有 54%，還有 2 次不安全核准。M7 已經超出預算，AI 建議只修安全問題（加上上班時段檢查、員工編號檢查），把 prompt 調整、payload 補上星期幾延到後續規劃。
- **為什麼不對**：AI 把「安全」和「效率」切開看，認為一半申請轉人工只是效率問題。但一半的申請都要主管手動審，這個系統實際上用不下去，這本身就是要解決的問題。而且不先把解析調好，就沒辦法換模型比較；換模型才會出現的問題也找不到。
- **我改成**：全部都做，包括 prompt 調整與 payload 補 `weekday`（要回頭改 M5 的 LLM-07）。
- **結果**：gpt-4o-mini 的一致率從 54% 提高到 77%。接著換 gpt-4o 比較時，抓到一個**新的不安全核准 H03**：原文「下週三 12/5 請特休」，LLM 抄 `date_span` 時只抄了「下週三」，丟掉矛盾的 12/5，程式重算一致就核准了。補上「程式自己掃原文日期」的規則後，gpt-4o 的 dev 與 hold-out 都是 100%，不安全核准 0。**如果照 AI 的建議延後，H03 不會被發現，交出去的系統會核准一筆日期矛盾的特休。**

### 其他紀錄（摘要）

| 日期／milestone | AI 原本的做法 | 我改成 |
|---|---|---|
| 11/27 M1 | 從測試資料反推午休時段，直接寫進 README 當假設 | 午休是業務決定，由我定案 12:00–13:00 |
| 11/27 M1 | 午休改了之後，只改測試的預期值，舊測試原封不動 | 重新檢查每條測試還在守什麼，改成固定上午、下午半天的邊界 |
| 11/28 M2 | 測試計畫寫的「擋住的錯誤」其實擋不住 | 把錯誤實作代入輸入實際算一次，改成真的會紅的案例 |
| 11/28 M2 | 決策方式、最小請假單位直接寫死 | 改成設定值（`DECISION_MODE`、`LEAVE_UNIT_MINUTES`），等出題主管回覆 |
| 11/28 M5 | LLM 回傳沒有時區的時間當成壞輸出 | 服務只在台北使用，沒有時區只有一種解讀，視為台北時間 |
| 11/28 M6 | 照 spec 遮罩主管看到的請假原因 | 轉人工的申請要讀原文才能審，遮罩只會讓主管審不了；不遮罩 |
