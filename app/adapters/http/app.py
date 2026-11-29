"""HTTP inbound adapter（spec §8 M6）。只做格式轉換與錯誤對應，權限與規則都在 use case／policy。

身分只來自 X-User-Id header（§6.1）。handler 都是同步函式，由 FastAPI 的 threadpool 並行執行。
"""

from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.http.schemas import (
    BalancesOut,
    ErrorOut,
    LeaveRequestOut,
    MeOut,
    ReviewBody,
    SubmitBody,
)
from app.application.errors import Conflict, Forbidden, IdempotencyMismatch, NotFound, Unprocessable
from app.application.queries import LeaveQueries
from app.application.review import ReviewLeaveRequest
from app.application.submit import SubmitLeaveRequest
from app.domain.models import Principal
from app.ports.audit import AuditLog
from app.ports.clock import Clock
from app.ports.directory import Directory
from app.ports.holidays import HolidayCalendar
from app.ports.identity import IdentityProvider
from app.ports.parser import LeaveParser
from app.ports.repositories import Repositories

FRONTEND_DIR = Path(__file__).resolve().parents[3] / "frontend"

_ERRORS = {
    404: {"model": ErrorOut, "description": "不存在，或無權查看（不洩漏資源存在）"},
    403: {"model": ErrorOut, "description": "看得到但無權執行"},
}


def create_app(
    *,
    identity: IdentityProvider,
    directory: Directory,
    parser: LeaveParser,
    calendar: HolidayCalendar,
    clock: Clock,
    repos: Repositories,
    audit: AuditLog,
) -> FastAPI:
    submit = SubmitLeaveRequest(
        parser=parser,
        calendar=calendar,
        directory=directory,
        balances=repos.balances,
        requests=repos.requests,
        clock=clock,
        audit=audit,
    )
    review = ReviewLeaveRequest(
        directory=directory,
        balances=repos.balances,
        requests=repos.requests,
        clock=clock,
        audit=audit,
    )
    queries = LeaveQueries(
        directory=directory, requests=repos.read_requests, balances=repos.read_balances
    )

    app = FastAPI(title="請假申請服務", version="0.1.0")
    _register_error_handlers(app)

    def current_user(
        request: Request,
        x_user_id: Annotated[str | None, Header(description="mock 身分（§6.1）")] = None,
    ) -> Principal:
        principal = identity.identify(request.headers)
        if principal is None:
            raise HTTPException(status_code=401, detail="缺少 X-User-Id 或使用者不存在")
        return principal

    User = Annotated[Principal, Depends(current_user)]

    @app.get("/me")
    def me(user: User) -> MeOut:
        return MeOut(employee_id=user.employee_id, role=user.role)

    @app.post("/leave-requests", status_code=201, responses={422: {"model": ErrorOut}})
    def submit_request(
        body: SubmitBody,
        user: User,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> LeaveRequestOut:
        if not idempotency_key:
            raise HTTPException(status_code=400, detail="缺少 Idempotency-Key header")
        # 申請人一律是 header 的身分，不看 body 或原文（AUTH-02）
        return LeaveRequestOut.of(submit.execute(user.employee_id, body.text, idempotency_key))

    @app.get("/leave-requests", responses={403: _ERRORS[403]})
    def list_requests(user: User, status: Literal["PENDING_REVIEW"]) -> list[LeaveRequestOut]:
        return [LeaveRequestOut.of(r) for r in queries.list_pending(user)]

    @app.get("/leave-requests/{request_id}", responses={404: _ERRORS[404]})
    def get_request(request_id: str, user: User) -> LeaveRequestOut:
        return LeaveRequestOut.of(queries.get_request(user, request_id))

    @app.post(
        "/leave-requests/{request_id}/review",
        responses={**_ERRORS, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
    )
    def review_request(request_id: str, body: ReviewBody, user: User) -> LeaveRequestOut:
        return LeaveRequestOut.of(review.execute(user, request_id, body.action, body.version))

    @app.get("/balances/{employee_id}", responses={404: _ERRORS[404]})
    def get_balances(employee_id: str, user: User) -> BalancesOut:
        return BalancesOut.of(employee_id, queries.get_balances(user, employee_id))

    # 必須最後掛：掛在 "/" 會吃掉所有路徑，放在 API 路由之前會把它們蓋掉（M9）
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


def _register_error_handlers(app: FastAPI) -> None:
    def error(status: int, code: str, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=status, content={"error": code, "message": str(exc)})

    @app.exception_handler(NotFound)
    def not_found(_: Request, exc: NotFound) -> JSONResponse:
        # 訊息固定，不帶 id：「無權查看」與「不存在」的回應必須一模一樣
        return JSONResponse(status_code=404, content={"error": "NOT_FOUND", "message": "找不到"})

    @app.exception_handler(Forbidden)
    def forbidden(_: Request, exc: Forbidden) -> JSONResponse:
        return error(403, "FORBIDDEN", exc)

    @app.exception_handler(Conflict)
    def conflict(_: Request, exc: Conflict) -> JSONResponse:
        return error(409, exc.reason.value if exc.reason else "CONFLICT", exc)

    @app.exception_handler(Unprocessable)
    def unprocessable(_: Request, exc: Unprocessable) -> JSONResponse:
        return error(422, "UNPROCESSABLE", exc)

    @app.exception_handler(IdempotencyMismatch)
    def idempotency_mismatch(_: Request, exc: IdempotencyMismatch) -> JSONResponse:
        return error(422, "IDEMPOTENCY_KEY_REUSED", exc)
