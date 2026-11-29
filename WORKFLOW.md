# Sahai Backend Application Workflow

This describes the backend behavior implemented in the current repository. It focuses on API and operational flows, not a frontend screen-by-screen journey.

## 1. First-time setup

```mermaid
flowchart TD
    A[Configure DATABASE_URL and admin seed variables] --> B[Run python seed.py]
    B --> C[Create application tables if needed]
    C --> D[Create first super admin]
    D --> E[Start the API]
    E --> F[Startup also calls Base.metadata.create_all]
    F --> G[Check GET /health]
    G --> H[POST /api/auth/login]
    H --> I[Receive bearer access token]
```

The seed script requires `ADMIN_EMAIL` and `ADMIN_PASSWORD`; it creates no sample organizations, partners, or team members. Existing super admins are not overwritten. The API startup creates missing tables, but does not apply Alembic migration revisions.

## 2. Organization onboarding

There are multiple onboarding paths in the API:

```mermaid
flowchart TD
    A{How is the organization onboarded?}

    A -->|Self-signup| B[POST /api/auth/signup]
    B --> C[Create pending organization and unverified org admin]
    C --> D[Admin follows email verification link]
    D --> E[GET /api/auth/verify-email]
    E --> F[Super admin activates organization]
    F --> G[PATCH /api/admin/organizations/{org_id}/status]
    G --> H[Org admin logs in]

    A -->|Provisioned by super admin| I[POST /api/admin/organizations]
    I --> J[Create active organization and org admin]
    J --> K[Super admin marks org admin email verified]
    K --> L[PATCH /api/admin/users/{user_id}/verify-email]
    L --> H

    A -->|Through a partner| M[Partner signs up or is created by super admin]
    M --> N[Partner creates organization]
    N --> O[POST /api/partners/{partner_id}/organizations]
    O --> P[Create active organization and verified org admin]
    P --> H
```

After login, the API returns a JWT access token. Protected API calls use it as a bearer token. Login requires an active account and verified email; organization admins, agents, and viewers also require their organization to be active.

## 3. Team management

```mermaid
flowchart LR
    A[Org admin logs in] --> B[POST /api/team/{org_id}/invite]
    B --> C[Create agent or viewer account]
    C --> D[Account is marked email-verified]
    D --> E[Member uses temporary password to log in]
    E --> F[Member accesses organization conversations]
```

The invite handler currently generates a temporary password, but the email send is disabled and the password is not included in the API response. The reset link is printed by the server. An operator must account for this before relying on invitations.

## 4. WhatsApp conversations and AI

```mermaid
flowchart TD
    A[Super admin configures organization WhatsApp channel] --> B[Set organization WhatsApp phone number and credentials]
    B --> C[WhatsApp verifies GET /webhook using VERIFY_TOKEN]
    C --> D[POST /webhook receives customer message]
    D --> E[Match WhatsApp business number to organization]
    E --> F[Find or create conversation]
    F --> G[Save inbound message and create or link lead]
    G --> H{Conversation reply mode}
    H -->|rule| I[Try a configured rule reply]
    I -->|Rule matched| R[Send rule reply]
    R --> N
    I -->|No rule matches| J[Schedule AI processing]
    H -->|ai| J
    H -->|human| K[Skip automated reply for agent handling]
    J --> L[AI generates reply and sends it through WhatsApp]
    G --> M[Schedule lead scoring and enrichment]
    K --> N[Org team manages conversation through conversation APIs]
    L --> N
```

The webhook matches the incoming WhatsApp business display number against `Organization.whatsapp_phone_number`. The organization also needs the channel credentials required by the WhatsApp sender. Agents and organization admins can then use the conversation APIs to review messages and handle conversations.

## 5. Main roles

| Role | Main responsibilities |
| --- | --- |
| `super_admin` | Create/manage organizations and partners; verify organization-user email; configure channels and AI settings. |
| `partner` | Create and manage organizations associated with that partner. |
| `org_admin` | Manage organization profile and team; work with organization conversations and leads. |
| `agent` | Handle assigned organization conversations. |
| `viewer` | Organization account with restricted operational access. |
| Customer | Starts a conversation by messaging the organization on WhatsApp. |

## Implementation notes

- Organizations created through public signup start as `pending`; a super admin must activate them before organization users can log in.
- `POST /api/admin/organizations` creates an active organization, but its org-admin user is initially unverified. A super admin must verify that user using the endpoint above.
- The partner organization-creation path creates an active organization and a verified org admin.
- Team invitations currently do not send the invitation email; see the team-management note above.
