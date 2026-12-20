from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, func
from modules.common.database import get_db
from modules.common.models import Customer, Organization
from modules.auth.jwt import get_current_user
from modules.auth.dependencies import require_permission
from modules.common.masking import MaskingConfig, apply_masking_to_dict
from pydantic import BaseModel
from uuid import UUID
from typing import List, Optional
from datetime import datetime
from modules.customers.services.customer_service import CustomerService
from modules.common.logger import get_logger

import pandas as pd


router = APIRouter(prefix="/api/customers", tags=["Customers"])
logger = get_logger(__name__)

class CustomerCreate(BaseModel):
    phone_number: str
    name: Optional[str] = None
    email: Optional[str] = None
    notes: Optional[str] = None

class CustomerUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    notes: Optional[str] = None

# ---------- Custom permission ----------
async def require_customer_permission(current_user = Depends(get_current_user)):
    permissions = current_user.get("permissions", [])
    if "manage_customers" in permissions or current_user.get("role") in ("org_admin", "super_admin"):
        return current_user
    raise HTTPException(status_code=403, detail="Insufficient permissions for customer operations")

# ---------- List Customers ----------
@router.get("")
async def list_customers(
    page: int = 1,
    limit: int = 50,
    search: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(require_customer_permission)
):
    org_id = current_user["org_id"]

    query = select(Customer).where(
        Customer.organization_id == org_id,
        Customer.deleted_at.is_(None)
    )

    if search:
        query = query.where(
            Customer.phone_number.contains(search) |
            Customer.name.contains(search)
        )

    total = await db.scalar(select(func.count()).select_from(query.subquery()))

    result = await db.execute(
        query.order_by(Customer.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )

    customers = result.scalars().all()
    
    # Get organization settings for masking
    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    masking_config = MaskingConfig.from_dict(org.settings or {}) if org else MaskingConfig()
    
    # Apply masking based on role
    user_role = current_user.get("role", "viewer")
    masked_customers = [
        apply_masking_to_dict(
            {**c.__dict__, "_sa_instance_state": None},
            user_role,
            masking_config,
            phone_fields=["phone_number"],
            email_fields=["email"]
        ) for c in customers
    ]
    # Remove SQLAlchemy internal attributes
    masked_customers = [
        {k: v for k, v in c.items() if not k.startswith("_")} 
        for c in masked_customers
    ]

    return {
        "data": masked_customers,
        "total": total,
        "page": page
    }

# ---------- Create Customer ----------
@router.post("")
async def create_customer(
    cust: CustomerCreate,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(require_customer_permission)
):
    if current_user.get("role") != "org_admin" and current_user.get("role") != "super_admin":
        raise HTTPException(403, "Only organization admins can create customers")

    org_id = current_user["org_id"]
    user_id = current_user.get("user_id")
    logger.info("Creating customer for organization %s by user %s", org_id, user_id)

    new_cust = Customer(
        organization_id=org_id,
        phone_number=cust.phone_number,
        name=cust.name,
        email=cust.email,
        notes=cust.notes
    )
    db.add(new_cust)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Failed to create customer for organization %s", org_id)
        raise

    await db.refresh(new_cust)
    logger.info("Created customer %s for organization %s", new_cust.id, org_id)
    return new_cust

# ---------- Update Customer ----------
@router.put("/{customer_id}")
async def update_customer(
    customer_id: UUID,
    update_data: CustomerUpdate,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(require_customer_permission)
):
    if current_user.get("role") != "org_admin" and current_user.get("role") != "super_admin":
        raise HTTPException(403, "Only organization admin can delete customers")

    stmt = update(Customer).where(
        Customer.id == customer_id,
        Customer.organization_id == current_user["org_id"],
        Customer.deleted_at.is_(None)
    ).values(**update_data.dict(exclude_unset=True))
    await db.execute(stmt)
    await db.commit()
    return {"status": "updated"}

# ---------- Toggle Status ----------
@router.put("/{customer_id}/status")
async def toggle_customer_status(
    customer_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(require_customer_permission)
):
    stmt = update(Customer).where(Customer.id == customer_id).values(
        is_active=~Customer.is_active
    )
    await db.execute(stmt)
    await db.commit()
    return {"status": "updated"}

# ---------- Customer Excel Template ----------
@router.get("/template")
async def download_customer_template(
    current_user = Depends(require_customer_permission)
):
    from io import BytesIO
    from fastapi.responses import StreamingResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Customers"

    headers = ["PHONE", "NAME", "EMAIL", "PROFESSION"]
    ws.append(headers)

    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2563EB")

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = "A1:D1"

    for col, width in {"A": 18, "B": 25, "C": 32, "D": 25}.items():
        ws.column_dimensions[col].width = width

    instructions = wb.create_sheet("Instructions")
    instructions.append(["Field", "Requirement"])
    instructions.append(["PHONE", "Mandatory; unique phone number"])
    instructions.append(["NAME", "Mandatory"])
    instructions.append(["EMAIL", "Optional; must be valid if supplied"])
    instructions.append(["PROFESSION", "Optional"])
    instructions.append(["Duplicates", "Existing or repeated phone numbers are skipped"])
    instructions.append(["Format", "Upload .xlsx or .csv files"])

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=customer_upload_template.xlsx"}
    )


# ---------- Upload Customers ----------
@router.post("/upload")
async def upload_customers(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(require_customer_permission)
):
    import re
    from io import BytesIO

    filename = (file.filename or "").lower()

    try:
        content = await file.read()

        if filename.endswith(".csv"):
            from io import StringIO
            df = pd.read_csv(StringIO(content.decode("utf-8-sig")), dtype=str)
        elif filename.endswith(".xlsx"):
            df = pd.read_excel(BytesIO(content), dtype=str)
        else:
            raise HTTPException(status_code=400, detail="Only .xlsx and .csv files are supported")

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Customer import file could not be read")
        raise HTTPException(status_code=400, detail="Unable to read file. Please check the file format.")

    if df.empty:
        raise HTTPException(status_code=400, detail="The uploaded file contains no records")

    # Normalize column names and support common phone header variations.
    aliases = {
        "phone": "phone",
        "phone_number": "phone",
        "mobile": "phone",
        "mobile_number": "phone",
        "name": "name",
        "email": "email",
        "profession": "profession",
    }

    normalized_columns = {}
    for column in df.columns:
        key = str(column).strip().lower().replace(" ", "_")
        if key in aliases:
            normalized_columns[column] = aliases[key]

    df = df.rename(columns=normalized_columns)

    if "phone" not in df.columns or "name" not in df.columns:
        raise HTTPException(
            status_code=400,
            detail="Required columns missing. Please include PHONE and NAME."
        )

    org_id = current_user["org_id"]

    # Check all records, including soft-deleted rows, due to the unique index.
    existing_result = await db.execute(
        select(Customer.phone_number).where(Customer.organization_id == org_id)
    )

    def clean_phone(value):
        value = str(value).strip()
        if value.endswith(".0"):
            value = value[:-2]
        return re.sub(r"[^0-9]", "", value)

    def phone_key(value):
        digits = clean_phone(value)
        return digits[2:] if len(digits) == 12 and digits.startswith("91") else digits

    existing_phones = {
        phone_key(value) for value in existing_result.scalars().all()
    }

    seen_phones = set()
    customers = []
    duplicates = []
    invalid = []

    for index, row in df.iterrows():
        row_number = index + 2

        phone_value = row.get("phone")
        name_value = row.get("name")

        phone = "" if pd.isna(phone_value) else clean_phone(phone_value)
        name = "" if pd.isna(name_value) else str(name_value).strip()

        if not phone or not name:
            invalid.append({
                "row": row_number,
                "reason": "PHONE and NAME are mandatory"
            })
            continue

        country_code = "+91"
        if len(phone) == 12 and phone.startswith("91"):
            phone = phone[2:]

        key = phone_key(phone)

        if key in existing_phones or key in seen_phones:
            duplicates.append({
                "row": row_number,
                "phone": phone,
                "reason": "Duplicate phone number"
            })
            continue

        email_value = row.get("email")
        email = "" if email_value is None or pd.isna(email_value) else str(email_value).strip()

        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            invalid.append({
                "row": row_number,
                "reason": "Invalid email address"
            })
            continue

        profession_value = row.get("profession")
        profession = (
            None if profession_value is None or pd.isna(profession_value)
            else str(profession_value).strip() or None
        )

        customers.append(Customer(
            organization_id=org_id,
            phone_number=phone,
            name=name,
            email=email or None,
            profession=profession,
            country_code=country_code,
        ))

        seen_phones.add(key)

    try:
        if customers:
            db.add_all(customers)
            await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Customer import database operation failed")
        raise HTTPException(
            status_code=409,
            detail="Import could not be completed because of a database conflict. Please retry."
        )

    return {
        "message": "Customer import completed",
        "imported": len(customers),
        "duplicates": len(duplicates),
        "invalid": len(invalid),
        "duplicate_rows": duplicates,
        "invalid_rows": invalid,
    }


# ---------- Dependency for CustomerService ----------
def get_customer_service() -> CustomerService:
    return CustomerService()  # adjust if dependency injection is used

# ---------- DELETE Customer (Cascading Soft‑Delete) ----------
@router.delete("/{customer_id}")
async def delete_customer(
    customer_id: UUID,
    current_user = Depends(require_customer_permission),
    db: AsyncSession = Depends(get_db),
    service: CustomerService = Depends(get_customer_service)
):
    user_id = current_user.get("user_id")
    if not user_id:
        raise HTTPException(403, "Authentication required")
    try:
        await service.soft_delete_customer(db, customer_id, UUID(user_id))
        return {"message": "Customer and all related records soft‑deleted"}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        logger.error(f"Error deleting customer {customer_id}: {e}")
        raise HTTPException(500, "Internal server error")