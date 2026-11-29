# 快速開始與設定

> 從 [README](../README.md) 拆出來的完整說明。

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
