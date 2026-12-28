"""Optional internal C endpoints for B's REQ_ROUTERS loader."""
from fastapi import APIRouter, Depends

from backend.main import internal
from .integration import extract_with_gateway
from .server import register

router = APIRouter(dependencies=[Depends(internal)])
register(router, prefix="/requirements/", extractor=extract_with_gateway)
