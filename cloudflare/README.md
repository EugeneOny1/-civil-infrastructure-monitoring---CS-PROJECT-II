# InfraVision — Independent Cloudflare Containers Deployment

This directory packages a **second, completely independent** InfraVision runtime on **Cloudflare Containers** (`standard-3`: **2 vCPU / 8 GiB RAM / 16 GB disk**) while leaving the existing **Azure Container Apps** deployment 100% untouched.

## Isolation Guarantees (Azure Preserved)

- **Zero Azure files modified**: `.github/workflows/deploy-azure.yml`, `deploy_azure.ps1`, `Dockerfile`, `backend/`, and `frontend/` remain unchanged.
- **Manual-only CI workflow**: `.github/workflows/deploy-cloudflare.yml` triggers only via `workflow_dispatch` and has its own concurrency group (`cloudflare-containers-deploy`).
- **Automatic reuse of existing secrets**: Reuses existing GitHub Secrets (`MONGO_URI`, `SECRET_KEY`, `JWT_SECRET_KEY`, `SMTP_PASSWORD`), GitHub Variables (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_SENDER`, `GOOGLE_CLIENT_ID`), and resolves the existing `defect-images` Azure Blob Storage connection string read-only via Azure OIDC (masked, never printed).

## Only 2 New GitHub Secrets Required

Add these in **GitHub Repository → Settings → Secrets and variables → Actions**:

1. `CLOUDFLARE_API_TOKEN` — Scoped API token with **Workers Scripts: Edit** and **Containers: Edit** permissions.
2. `CLOUDFLARE_ACCOUNT_ID` — Your Cloudflare Account ID (auto-retrieved via `npx wrangler whoami`).
