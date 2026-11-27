# ShopSphere

Production-oriented full-stack e-commerce platform built with **React**, **TypeScript**, **Tailwind CSS**, **Motion**, **GSAP**, **Three.js / React Three Fiber**, **Django REST Framework**, and **PostgreSQL**.

## Repository Structure

```text
CodeAlpha_ShopSphere/
├── .github/workflows/       # CI/CD workflows (lint, typecheck, test, build)
├── backend/
│   ├── apps/                # Domain Django apps (Phase 1+)
│   ├── config/              # Django settings & URL routing (Phase 1+)
│   └── requirements/        # Python dependency manifests (base.txt, dev.txt)
├── docs/                    # Architecture & API notes
├── frontend/
│   └── src/                 # React + TypeScript SPA (Phase 2+)
├── .env.example             # Environment variable template (never commit .env)
└── .gitignore
```

## Prerequisites (Verified Local Baseline)

- **Node.js:** `26.13.1` (`npm 11.20.0`)
- **Python:** `3.15.2` (use `py -3.15` on Windows)
- **PostgreSQL:** `19.0`
- **Git & GitHub CLI:** `git 2.56.1`, `gh 2.106.0`

## Initial Environment Setup (Phase 0)

1. Copy the environment template and fill in your local PostgreSQL credentials and secrets:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Create and activate the Python virtual environment (if not already present):
   ```powershell
   py -3.15 -m venv backend\.venv
   .\backend\.venv\Scripts\Activate.ps1
   pip install -r backend\requirements\dev.txt
   ```
3. Verify PostgreSQL connectivity against the `shopsphere` database using your dedicated application user:
   ```powershell
   psql -h 127.0.0.1 -U <DB_USER> -d shopsphere -c "SELECT current_database(), current_user, version();"
   ```
