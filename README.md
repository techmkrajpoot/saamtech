# wabot-backend

## Initial super-admin setup

Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` in your environment (or local `.env` file) and optionally set `ADMIN_FULL_NAME`. The password must be at least 12 characters and no more than 72 UTF-8 bytes. Ensure `DATABASE_URL` points to the database you intend to initialize, then run:

```powershell
python seed.py
```

The script creates the application tables if needed, then creates the first super admin. It does not overwrite existing accounts and safely makes no user changes if a super admin already exists. Organization admins, partners, agents, and viewers are created later through the application.

See [WORKFLOW.md](./WORKFLOW.md) for the application onboarding and operations flows.
