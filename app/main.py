from fastapi import FastAPI

from app.api.auth import AUTH_EXCEPTION_HANDLERS, router as auth_router
from app.api.auth_dependencies import authentication_lifespan
from app.api.customer_booking import router as customer_router
from app.api.guest_booking import router as guest_router
from app.api.owner_appointments import router as owner_router
from app.api.owner_setup import router as owner_setup_router
from app.api.staff_calendar import router as staff_router
from app.core.local_security import LoopbackSecurityMiddleware
from app.api.web import install_web
from app.api.tenant_context import router as tenant_router


app = FastAPI(
    title="Barbershop CRM",
    version="0.1.0",
    lifespan=authentication_lifespan,
    exception_handlers=AUTH_EXCEPTION_HANDLERS,
    redirect_slashes=False,
    docs_url=None, redoc_url=None, openapi_url=None,
)
app.add_middleware(LoopbackSecurityMiddleware)
app.include_router(auth_router)
app.include_router(tenant_router)
app.include_router(customer_router)
app.include_router(guest_router)
app.include_router(owner_router)
app.include_router(owner_setup_router)
from app.api.staff_invites import router as staff_invites_router
app.include_router(staff_invites_router)
app.include_router(staff_router)


@app.get("/health")
def health_check():
    return {"status": "ok"}


install_web(app)
