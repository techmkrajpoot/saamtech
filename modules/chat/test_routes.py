
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from uuid import UUID

from modules.auth.jwt import get_current_super_admin
from modules.ai.agent import get_agent_for_user_compat
from modules.common.database import get_db
from modules.common.models import Organization
from modules.common.logger import get_logger

router = APIRouter(
    prefix="/api/admin/ai-test",
    tags=["Admin AI Test"]
)

logger = get_logger(__name__)


class AITestRequest(BaseModel):
    organization_id: UUID
    message: str


class AITestResponse(BaseModel):
    reply: str


@router.post("/chat", response_model=AITestResponse)
async def test_ai_chat(
    req: AITestRequest,
    current_user=Depends(get_current_super_admin),
    db: AsyncSession = Depends(get_db)
):
    # Validate message
    if not req.message or not req.message.strip():
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty"
        )

    # Verify selected organization exists
    result = await db.execute(
        select(Organization).where(
            Organization.id == req.organization_id
        )
    )

    organization = result.scalar_one_or_none()

    if not organization:
        raise HTTPException(
            status_code=404,
            detail="Organization not found"
        )

    try:
        # Use the existing AI agent for the selected organization
        user_id = str(current_user["sub"])
        org_id = str(req.organization_id)

        agent = get_agent_for_user_compat(user_id, org_id)

        reply = agent.predict(req.message.strip())

        return AITestResponse(reply=reply)

    except Exception as e:
        logger.exception("Admin AI Test failed")

        raise HTTPException(
            status_code=500,
            detail="AI test failed. Please check backend logs."
        )
