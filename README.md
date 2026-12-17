# Distributed Todo List API — CockroachDB v23.1

**Course:** Distributed Database Systems (Fall 2026) — Faculty of Computers and Data Sciences, Alexandria University  
**Instructor:** Dr. Hatem | **TAs:** Eng. Zeina Sherif, Aly Sewelam

## Architecture Overview
- **Database Cluster:** 3-node CockroachDB v23.1 cluster (`crdb-node1`, `crdb-node2`, `crdb-node3`) using Raft consensus for automatic replication and fault tolerance.
- **Load Balancer & Connection Failover:** HAProxy (`port 26260`) health-checks all CockroachDB nodes (`GET /health?ready=1`) and automatically routes traffic away from failed nodes.
- **Application Layer:** FastAPI + `psycopg3` connection pool implementing:
  - Explicit retry loop with exponential backoff + jitter on `SerializationFailure` (`SQLSTATE 40001`).
  - Automatic reconnection on transient node/network failures (`OperationalError`).
  - Header-based idempotency (`Idempotency-Key`) backed by a transactional `idempotency_keys` table.

## Quick Start
1. **Start the 3-node CockroachDB cluster + HAProxy:**
   ```bash
   docker compose up -d
   ```
2. **Initialize the cluster & load schema:**
   ```bash
   docker exec -it crdb-node1 ./cockroach init --insecure --host=crdb-node1:26257
   docker exec -i crdb-node1 ./cockroach sql --insecure --host=crdb-node1:26257 < schema.sql
   ```
3. **Run the REST API:**
   ```bash
   pip install -r requirements.txt
   uvicorn main:app --host 0.0.0.0 --port 8000
   ```
4. **Run Concurrent Insertion & Load Tests:**
   ```bash
   python stress_test.py
   ```
5. **Simulate Node Failover (while `stress_test.py` is running):**
   ```bash
   docker stop crdb-node2
   ```
   Observe HAProxy stats at `http://localhost:8404/stats` and CockroachDB DB Console at `http://localhost:8080`.
   
Hate Niggers

