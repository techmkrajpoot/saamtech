import asyncio
import os
import sys

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select

from modules.auth.jwt import hash_password
from modules.common.database import AsyncSessionLocal, Base, engine
from modules.common.models import User


def get_admin_details() -> tuple[str, str, str]:
    email = os.getenv("ADMIN_EMAIL", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "")
    full_name = os.getenv("ADMIN_FULL_NAME", "Super Admin").strip()

    if not email:
        raise ValueError("ADMIN_EMAIL must be set.")
    try:
        email = str(TypeAdapter(EmailStr).validate_python(email))
    except ValidationError as exc:
        raise ValueError("ADMIN_EMAIL must be a valid email address.") from exc

    if len(password) < 12:
        raise ValueError("ADMIN_PASSWORD must be at least 12 characters.")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("ADMIN_PASSWORD must be no more than 72 bytes.")
    if not full_name:
        raise ValueError("ADMIN_FULL_NAME cannot be empty.")

    return email, password, full_name


async def seed_super_admin() -> None:
    email, password, full_name = get_admin_details()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        existing_admin = await session.execute(
            select(User.id).where(User.role == "super_admin").limit(1)
        )
        if existing_admin.scalar_one_or_none():
            print("A super admin already exists; no changes made.")
            return

        existing_email = await session.execute(
            select(User.id).where(User.email == email).limit(1)
        )
        if existing_email.scalar_one_or_none():
            raise RuntimeError(
                f"{email} is already registered to a non-super-admin account."
            )

        session.add(
            User(
                email=email,
                password_hash=hash_password(password),
                full_name=full_name,
                role="super_admin",
                is_active=True,
                email_verified=True,
            )
        )
        await session.commit()

    print(f"Created the initial super admin: {email}")


async def main() -> None:
    try:
        await seed_super_admin()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValueError as exc:
        print(f"Seed setup error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
