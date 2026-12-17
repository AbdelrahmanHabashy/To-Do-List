import asyncio
import time
import uuid
import httpx

BASE_URL = "http://localhost:8000"


async def run_stress_and_load_test(total_requests: int = 200, concurrency: int = 25):
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        # 1. Create test user
        user_resp = await client.post(
            "/users",
            json={"email": f"loadtest_{uuid.uuid4().hex[:8]}@alexu.edu.eg", "full_name": "Load Tester"},
        )
        user_resp.raise_for_status()
        user_id = user_resp.json()["user_id"]
        print(f"[1] Created test user: {user_id}")

        # 2. Verify Idempotency
        idem_key = f"idem-{uuid.uuid4()}"
        payload = {"user_id": user_id, "title": "Idempotent Task", "priority": "high"}
        r1 = await client.post("/todos", json=payload, headers={"Idempotency-Key": idem_key})
        r2 = await client.post("/todos", json=payload, headers={"Idempotency-Key": idem_key})
        assert r1.json()["todo_id"] == r2.json()["todo_id"], "Idempotency check failed!"
        print(f"[2] Idempotency verified: same todo_id={r1.json()['todo_id']} returned on duplicate send.")

        # 3. Concurrent insertions & load distribution across nodes
        sem = asyncio.Semaphore(concurrency)
        latencies = []
        nodes_hit = {}
        failures = 0

        async def worker(idx: int):
            nonlocal failures
            async with sem:
                t0 = time.perf_counter()
                try:
                    h = await client.get("/health")
                    if h.status_code == 200:
                        nid = h.json()["served_by_crdb_node"]
                        nodes_hit[nid] = nodes_hit.get(nid, 0) + 1

                    res = await client.post(
                        "/todos",
                        json={
                            "user_id": user_id,
                            "title": f"Concurrent Todo #{idx}",
                            "priority": "medium",
                        },
                        headers={"Idempotency-Key": f"stress-{user_id}-{idx}"},
                    )
                    if res.status_code != 201:
                        failures += 1
                except Exception as exc:
                    failures += 1
                    print(f"Request {idx} error: {exc}")
                finally:
                    latencies.append((time.perf_counter() - t0) * 1000)

        t_start = time.perf_counter()
        await asyncio.gather(*(worker(i) for i in range(total_requests)))
        duration = time.perf_counter() - t_start

        avg_ms = sum(latencies) / len(latencies)
        p95_ms = sorted(latencies)[int(0.95 * len(latencies)) - 1]
        print(f"\n[3] Concurrent Load Test Completed ({total_requests} requests, concurrency={concurrency}):")
        print(f"    Total Time      : {duration:.2f} s ({total_requests / duration:.1f} req/s)")
        print(f"    Failures        : {failures}")
        print(f"    Avg Latency     : {avg_ms:.2f} ms | P95 Latency: {p95_ms:.2f} ms")
        print(f"    Nodes Utilized  : {nodes_hit}")


if __name__ == "__main__":
    asyncio.run(run_stress_and_load_test())
