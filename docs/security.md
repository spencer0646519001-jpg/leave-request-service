# 安全設計與規模考量

> 從 [README](../README.md) 拆出來的完整說明。

### 安全設計

#### 資料庫層防護（SQLite，`app/adapters/sqlite/`）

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
- **檔案**：路徑由 `DATABASE_PATH` 設定；資料庫檔不進 git；POSIX 上建立時權限 `0600`。`PRAGMA user_version` 記錄 schema 版本，版本不符時拒絕啟動。目前版本是 3（M10 加入 `leave_requests.reason_messages_json`，有 `json_valid` 約束）：之前建立的 `leave.db` 會被拒絕啟動，請刪掉後用 `scripts/seed.py` 重建。
- **儲存單位**：時數一律存整數分鐘（1.5h 存 90），API 與畫面才換成小時。

並發預留見上方「餘額預留（樂觀鎖）」。

#### LLM 最小權限

- LLM 只收到四樣東西：請假原文、`submitted_at`（換成台北時間，例 `2026-11-24T09:00:00+08:00`）、時區 `Asia/Taipei`、`weekday`（申請日是星期幾，例 `週二`，由 `submitted_at` 推算）（LLM-06、07、13）。`weekday` 是 M7 加的：評估發現 LLM 自己推算星期常錯，把「下週三」算成別天。
- LLM 不會收到員工 ID、姓名、餘額、請假規則、名錄或其他申請。這不只靠寫程式時小心：`parse(text, submitted_at)` 的參數裡本來就沒有這些資料，架構測試也禁止 LLM adapter import 名錄、repository、規則等模組。
- system prompt 會附上上班時間（08:30–17:30，午休 12:00–13:00），讓 LLM 能把「整天」「上午半天」轉成起訖時間。上班時間屬於解析需要的資訊，不是准駁規則。
- request 不帶 `tools`／`functions`，LLM 不能呼叫任何工具，只能回傳文字（LLM-08）。
- LLM 的輸出不會直接寫進資料庫；要不要核准、要不要寫入，只由 domain 的決策決定。
- 不記錄請假原文的 log。

#### 身分（`app/adapters/identity/header.py`）

- 題目不做登入：`X-User-Id` header 當作 mock 身分，查名錄得到角色。缺 header 或員工不存在 → 401。
- 身分**只**來自 header：申請文字寫「幫 E002 請假」，仍以 header 的人建立，並因原文提到其他員工而轉人工，誰都不預留（AUTH-02）。
- 正式環境以公司 IdP（OIDC／JWT）的 adapter 取代這一個檔案，domain、policy、use case 都不用改。

#### 權限（`app/domain/policy.py`）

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

#### 冪等

- `POST /leave-requests` 必須帶 `Idempotency-Key`，沒帶 → 400。
- 同一人、同一 key 重送 → 回傳第一次的結果（201），不再呼叫 LLM、不重複預留；同 key 但內容不同 → 422。不同人用同一個 key 互不影響。
- 兩個同 key 的請求**同時**送出：資料庫的 `UNIQUE(employee_id, idempotency_key)` 擋下後到的那筆（連同它的預留一起回滾），程式再查出先寫入的那筆回傳，不會出現 500（IDEM-05）。

#### 審核

- 審核必須帶 `version`；版本不是目前的、或申請已不是待審 → 409。兩人同時審同一筆，只有一個成功（CONC-02）。
- 人工核准和自動核准走同一個「預留 + 寫入申請」交易。人工核准只重查餘額、不重跑其他規則；餘額已不足 → 409 `INSUFFICIENT_BALANCE`，申請維持待審。
- 申請沒有假別或時數（例 LLM 逾時、沒寫日期）時無法預留，核准回 422，只能駁回請員工重送。
- 待審的申請和後來自動核准的申請時段重疊時，人工核准回 409 `OVERLAPPING_REQUEST`，申請維持待審，只能駁回（REV-03）。例：員工先送一筆模糊的申請被轉人工，又送一筆清楚的被自動核准，主管就不會把同一天核准兩次。

#### 稽核紀錄（`AuditLog`，DEC-09）

- 每次決策寫 1 筆 `(at, actor, action, request_id)` 到 `audit_log`（`SqliteAuditLog`）：
  - 送出的每個結果：自動核准、駁回、轉人工，包含 LLM 逾時、版本衝突等 fail-closed 路徑。`actor` 是 `SYSTEM`，`at` 是送出時間。
  - 主管／HR 人工核准或駁回。`actor` 是審核者的員工編號，`at` 是審核時間。
  - `action` 是決策後的狀態（`APPROVED`／`REJECTED`／`PENDING_REVIEW`）。
- 不寫：冪等重送（回傳第一次的結果，包含兩個同 key 同時送出時後到的那筆），以及被 409 擋下的審核（版本過期、重疊、餘額不足），因為狀態沒變。
- 已知限制：決策寫入成功**之後**才寫稽核，兩者不在同一個交易。所以不會有「稽核寫了、決策沒寫」，但稽核寫入失敗時會回 500，而決策已經存下來，這筆決策就沒有稽核紀錄。要完全一致，得讓 repository 在同一個交易內寫稽核；目前照 spec §3 保留 `AuditLog` port，先不這樣做。

### 規模考量：2,000 筆／天

- **LLM 呼叫**：每次呼叫有逾時（`LLM_TIMEOUT_SECONDS`），失敗最多再試 1 次。同時進行中的呼叫數不超過 `LLM_MAX_CONCURRENCY`，超過的請求排隊等待，不會一次打爆 LLM 供應商的限流（SCALE-02：上限 2、同時 5 個請求，實測最多 2 個同時進行）。排隊也有期限（`LLM_QUEUE_TIMEOUT_SECONDS`）：等不到空位和呼叫逾時一樣算一次失敗，2 次都失敗就記 `LLM_TIMEOUT` 轉人工（SCALE-04）。排隊期限是總時間；`LLM_TIMEOUT_SECONDS` 則是連線與**每次讀取**的期限，不是整個呼叫的總時間。LLM 伺服器如果一直慢慢傳資料、每次讀取都沒超過期限，單次呼叫就可能拖得更久（本機實測：`timeout=1s` 的請求花了 3.2 秒仍沒有逾時）。OpenAI 相容服務正常不會這樣傳；呼叫的總期限列在「未完成與後續規劃」。LLM 故障時一律轉人工，服務本身不中斷。
  - 已知限制：HTTP handler 是同步函式，跑在 FastAPI 的 threadpool。排隊期限讓每個請求佔住執行緒的時間有上限，但同時進來的請求數超過 threadpool 大小時，其他端點（例 `GET /balances`）還是會被拖慢。根本解法是把 LLM 呼叫改成非同步佇列（見「未完成與後續規劃」的規模項目）。

- **估算**：平均 2,000 ÷ 86,400 秒 ≈ 0.02 筆／秒；假設 30% 集中在上班第一小時，尖峰 600 筆／小時 ≈ 0.17 筆／秒。吞吐量不是瓶頸，真正的風險是**並發寫入**（多人同時申請、多位主管同時審核）、**LLM 外部依賴**（延遲、限流、故障）與**個資外送**。
- **並發寫入**：預留與審核都用樂觀鎖（版本號），資料庫再用 `CHECK (reserved_minutes <= balance_minutes)` 當最後一道防線。實測：50 個並發申請（隨機員工）沒有 500，申請筆數 = 請求數，每位員工的預留剛好等於核准申請的時數（SCALE-03）。
- **API 無狀態**：所有狀態都在 repository，可以水平擴充；repository 是 port，SQLite 可以換成 Postgres。
- **個資**：parser 也是 port，可以換成內網的本地模型，原文不出公司。
- 本次不實作：Postgres、API gateway 與 rate limit、非同步佇列、多副本部署、監控與告警、本地模型部署（見「未完成與後續規劃」）。
