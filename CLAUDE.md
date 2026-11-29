## Goal
Build a Timesheet Exception Resolution Agent inside Tally: email or webhook trigger, SQS queue, workflow state machine, self-written agent harness (tool calling, structured output, guardrails), human approval with shadow mode, per-organization prompt and policy, PostgreSQL row level security, mock ticket API, evals, trace page, deployment with systemd.

## Stack
Python, FastAPI, PostgreSQL, Alembic, Docker Compose.

## Phases
1 workflow skeleton without LLM, 2 trigger and queue, 3 harness and tools, 4 approval and shadow mode, 5 multi-tenancy and per-customer config, 6 mock ticket integration, 7 evals and trace, 8 deployment.

## Working style
Write the correct code. Guide me step by step, one small step at a time, and explain why. For core parts (state machine, idempotency, row level security, harness loop, guardrails), explain the design decision before writing the code. In code, use meaningful variable names and no comments.

## Collaboration workflow
1. For any change that involves a design decision, first explain the problem, propose one or two approaches with trade-offs, and recommend one. Do not write or edit code until I reply "approved".
2. For bug fixes, write a failing test first, run it to show it fails, then fix the code.
3. After making changes, run the full test suite with `uv run pytest -v` and show me the result.
4. Keep each change small and focused on one thing.
5. If you notice a problem outside the current task, mention it at the end instead of fixing it.

## Follow-ups
- Login timing leaks which emails have accounts: `/auth/login` skips `verify_password` when the email is unknown, so it answers faster than for a wrong password. Fix by verifying against a dummy hash when no user matches.
- Kiosk phase: clock-in source must be decided by the server based on how the request is authenticated, not by the client. The mobile endpoint should always record source=mobile. Update test_clock_in_records_requested_source accordingly.
