"""The two API processes. They share code but run separately, on separate origins:

    uvicorn qq.apps:showroom_app   # showroom app: accounts + business data
    uvicorn qq.apps:admin_app      # Platform Admin app
"""
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request

from qq.input_guard import CleanInput
from qq.admin import auth as admin_auth
from qq.errors import install_error_handlers, ok
from qq.process import check_configuration, check_database_role
from qq.settings import get_settings
from qq.showroom import auth as showroom_auth

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
    "Cache-Control": "no-store",
}


def _base(title: str, process: str) -> FastAPI:
    check_configuration(process)  # refuses unsafe or missing settings
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await check_database_role(process)
        yield

    app = FastAPI(title=title, docs_url=None if settings.is_production else "/docs", redoc_url=None,
                  openapi_url=None if settings.is_production else "/openapi.json",
                  lifespan=lifespan)
    install_error_handlers(app)
    app.add_middleware(CleanInput)  # inside CORS, so its refusals carry CORS headers
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                           allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                           allow_headers=["Authorization", "Content-Type", "If-Match", "X-CSRF-Token"],
                           expose_headers=["ETag", "Content-Disposition", "Retry-After"])

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.get("/health")
    async def health():
        return ok({"status": "ok"})

    return app


def create_showroom_app() -> FastAPI:
    app = _base("QuickQuotation API", "api")
    from qq.showroom import password_reset, team

    app.include_router(showroom_auth.router, prefix="/api/v1/showroom")
    app.include_router(password_reset.router, prefix="/api/v1/showroom")
    app.include_router(team.router, prefix="/api/v1/showroom")
    from qq.showroom import branding, customer_reminders, legal, plans

    app.include_router(legal.router, prefix="/api/v1/showroom")
    app.include_router(plans.router, prefix="/api/v1/showroom")
    app.include_router(branding.router, prefix="/api/v1/showroom")
    app.include_router(customer_reminders.router, prefix="/api/v1/showroom")
    app.include_router(customer_reminders.public_router, prefix="/api/v1")
    from qq.showroom import messaging_routes

    from qq.showroom import payments

    app.include_router(payments.router, prefix="/api/v1/showroom")
    app.include_router(messaging_routes.usage_router, prefix="/api/v1/showroom")
    app.include_router(messaging_routes.router, prefix="/api/v1")
    from qq.showroom import (catalogue_routes, customers, follow_ups, insights, leads, notifications, quotations,
                             reports, test_rides)

    for module in (catalogue_routes, customers, quotations, leads, follow_ups, test_rides, notifications, reports,
                   insights):
        app.include_router(module.router, prefix="/api/v1")
    from qq.showroom import insights_sales, stock_import

    app.include_router(stock_import.router, prefix="/api/v1")
    app.include_router(insights_sales.router, prefix="/api/v1")
    return app


def create_admin_app() -> FastAPI:
    app = _base("QuickQuotation Platform Admin API", "admin-api")
    router = APIRouter(prefix="/api/v1/admin")
    from qq.admin import showrooms

    router.include_router(admin_auth.router)
    router.include_router(showrooms.router)
    from qq.admin import legal as admin_legal

    router.include_router(admin_legal.router)
    from qq.admin import billing as admin_billing

    router.include_router(admin_billing.router)
    from qq.admin import closing as admin_closing

    router.include_router(admin_closing.router)
    from qq.admin import plan_requests as admin_plan_requests

    router.include_router(admin_plan_requests.router)
    from qq.admin import credits as admin_credits

    router.include_router(admin_credits.router)

    @router.get("/me")
    async def me(ctx: admin_auth.AdminContext = Depends(admin_auth.current_admin)):
        return ok({"id": str(ctx.admin_id), "email": ctx.email, "mfa_enabled": True})

    app.include_router(router)
    return app


def __getattr__(name: str):  # lazy, so importing this module doesn't need configuration
    if name == "showroom_app":
        return create_showroom_app()
    if name == "admin_app":
        return create_admin_app()
    raise AttributeError(name)
