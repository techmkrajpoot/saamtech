from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from modules.common.database import get_db
from modules.common.models import Message, Organization
from modules.auth.jwt import get_current_super_admin

router = APIRouter(
    prefix="/api/analytics",
    tags=["Global Analytics"]
)


@router.get("/global")
async def get_global_analytics(
    period: str = Query(
        "daily",
        pattern="^(daily|weekly|monthly|yearly)$"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_super_admin)
):
    now = datetime.utcnow()

    if period == "daily":
        start = now - timedelta(days=30)
        message_group = func.date(Message.created_at)
        org_group = func.date(Organization.created_at)

    elif period == "weekly":
        start = now - timedelta(weeks=12)
        message_group = func.date_trunc("week", Message.created_at)
        org_group = func.date_trunc("week", Organization.created_at)

    elif period == "monthly":
        start = now - timedelta(days=365)
        message_group = func.date_trunc("month", Message.created_at)
        org_group = func.date_trunc("month", Organization.created_at)

    else:
        start = now - timedelta(days=365 * 5)
        message_group = func.date_trunc("year", Message.created_at)
        org_group = func.date_trunc("year", Organization.created_at)

    message_query = (
        select(
            message_group.label("date"),
            func.count(Message.id).label("count")
        )
        .where(Message.created_at >= start)
        .group_by(message_group)
        .order_by(message_group)
    )

    organization_query = (
        select(
            org_group.label("date"),
            func.count(Organization.id).label("count")
        )
        .where(Organization.created_at >= start)
        .group_by(org_group)
        .order_by(org_group)
    )

    message_result = await db.execute(message_query)
    organization_result = await db.execute(organization_query)

    messages = [
        {"date": str(row.date), "count": row.count}
        for row in message_result
    ]

    organizations = [
        {"date": str(row.date), "count": row.count}
        for row in organization_result
    ]

    return {
        "messages": messages,
        "organizations": organizations
    }
