# ADR 002: PostgreSQL as the only stateful dependency

## Context
The system needs a job queue, rate-limit counters and idempotency records besides its relational data.

## Decision
All of them live in PostgreSQL. Jobs are claimed with `FOR UPDATE SKIP LOCKED` and leased; rate limits
are fixed-window counters updated with `INSERT ... ON CONFLICT`. Uploaded files and run snapshots live in
a blob store behind a small interface.

## Alternatives
- Redis + Celery/RQ: mature, but a second stateful service to operate and secure, and job creation could
  not share a transaction with the row that requests it.
- A managed queue (SQS): not available locally, and the same transaction problem.

## Consequences
Enqueuing a job commits atomically with the upload or run that needs it, so there are no orphans in either
direction. Throughput is bounded by PostgreSQL, which is far above this product's needs (tens of jobs per
minute). If job volume grows by orders of magnitude, the queue interface (`jobs/queue.py`) is the only
place to change.
