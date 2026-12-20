# Shaadi Seating Solver

**Neuro-Symbolic Winter Wedding Optimizer** powered by **AWS Strands Agents SDK**, **Google OR-Tools CP-SAT**, and **FastAPI**.

---

## The Problem

A 400-guest Indian winter wedding is a real-time constraint satisfaction nightmare:
- **Hard constraints:** Exact table capacities (8 per table across 52 tables), wheelchair-accessible tables for mobility-impaired guests, and strict separation of conflicting relatives.
- **Winter comfort:** 60+ seniors and warmth-priority guests must be seated in `warm_indoor` zones near heaters—not in `chilly_door` breeze tables.
- **Last-minute chaos:** When a family of 5 RSVPs late (with a grandparent and a wheelchair) or a new family feud surfaces hours before the reception, **naive LLM prompts hallucinate seat counts, violate capacity, or reshuffle the entire hall**.

---

## Architecture (Neuro-Symbolic)

```text
Messy Natural Language ("Gupta family of 5, 1 senior, 1 wheelchair")
        │
        ▼
AWS Strands Agents SDK (@tool orchestration, Bedrock + offline fallback)
  ├── add_late_rsvp_family(...)
  ├── add_guest_conflict(...)
  └── get_seating_metrics()
        │
        ▼
Google OR-Tools CP-SAT Solver (app/solver.py)
  ├── Hard constraints: 1 table/guest, capacity, wheelchair access, conflicts
  ├── Soft objectives: warmth priority (+50/+15/-40), family togetherness
  └── Minimal-disruption re-solving: +120 stability reward vs previous plan
        │
        ▼
FastAPI + Single-File Tailwind/JS Dashboard (static/index.html)
  └── Optional AWS DynamoDB / LocalStack snapshot persistence (boto3)
```

- **Neural layer (`app/agent.py`):** Parses messy wedding updates and invokes strongly-typed Strands `@tool` functions. Uses AWS Bedrock when credentials are configured, with a zero-error local regex/keyword fallback for offline demos.
- **Symbolic layer (`app/solver.py`):** Guarantees **0 hard violations** mathematically via OR-Tools CP-SAT and solves 400+ guests in ~2–3 seconds while keeping existing guest moves near zero.
- **Persistence:** Optional `boto3` DynamoDB snapshotting when `DYNAMODB_ENDPOINT` or `AWS_DYNAMODB_TABLE` is set; gracefully runs in local in-memory mode otherwise.

---

## Quickstart

```bash
uv sync
uv run uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** to launch the interactive **Shaadi Seating Solver** dashboard.

### Environment Variables (Optional)

Copy `.env.example` to `.env` if you want to enable AWS Bedrock or DynamoDB / LocalStack:

```bash
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
# DYNAMODB_ENDPOINT=http://localhost:4566
# AWS_DYNAMODB_TABLE=shaadi_seating_snapshots
```
