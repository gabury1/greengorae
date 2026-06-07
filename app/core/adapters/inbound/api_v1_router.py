from fastapi import APIRouter

from app.core.adapters.inbound.auth_router import auth_router
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.inbound.device_router import device_router
from app.core.adapters.inbound.mobile_router import mobile_router

api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(auth_router)
api_v1_router.include_router(mobile_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(device_router)
