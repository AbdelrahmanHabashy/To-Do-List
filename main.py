import hashlib
import json
from typing import Optional
from uuid import UUID
from fastapi import FastAPI, Header, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
import psycopg

from db import run_in_transaction

app = FastAPI(title="Distributed Todo List API (CockroachDB v23.1)")


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=120)


class TodoCreate(BaseModel):
    user_id: UUID
    title: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")


class TodoUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    priority: Optional[str] = Field(default=None, pattern="^(low|medium|high)$")
    is_completed: Optional[bool] = None


def _hash_payload(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@app.get("/health")
def health():
    def _check(conn: psycopg.Connection):
        row = conn.execute("SELECT crdb_internal.node_id() AS node_id").fetchone()
        return row["node_id"]

    node_id = run_in_transaction(_check)
    return {"status": "ok", "served_by_crdb_node": node_id}


@app.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate):
    def _tx(conn: psycopg.Connection):
        row = conn.execute(
            """
            INSERT INTO users (email, full_name)
            VALUES (%s, %s)
            ON CONFLICT (email) DO UPDATE SET full_name = EXCLUDED.full_name
            RETURNING user_id::text, email, full_name, created_at::text
            """,
            (payload.email, payload.full_name),
        ).fetchone()
        return row

    return run_in_transaction(_tx)


@app.post("/todos", status_code=status.HTTP_201_CREATED)
def create_todo(
    payload: TodoCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required for safe distributed retries.",
        )

    req_hash = _hash_payload(payload.model_dump())

    def _tx(conn: psycopg.Connection):
        existing = conn.execute(
            """
            SELECT request_hash, response_status, response_body
            FROM idempotency_keys
            WHERE idempotency_key = %s
            """,
            (idempotency_key,),
        ).fetchone()

        if existing:
            if existing["request_hash"] != req_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key already used with a different request payload.",
                )
            return existing["response_status"], existing["response_body"], True

        user_exists = conn.execute(
            "SELECT 1 FROM users WHERE user_id = %s", (str(payload.user_id),)
        ).fetchone()
        if not user_exists:
            raise HTTPException(status_code=404, detail="User not found")

        created = conn.execute(
            """
            INSERT INTO todos (user_id, title, description, priority)
            VALUES (%s, %s, %s, %s)
            RETURNING todo_id::text, user_id::text, title, description, priority, is_completed, created_at::text, updated_at::text
            """,
            (str(payload.user_id), payload.title, payload.description, payload.priority),
        ).fetchone()

        conn.execute(
            """
            INSERT INTO idempotency_keys (idempotency_key, endpoint, request_hash, response_status, response_body)
            VALUES (%s, %s, %s, %s, %s::jsonb)
            """,
            (idempotency_key, "POST /todos", req_hash, 201, json.dumps(created)),
        )
        return 201, created, False

    status_code, body, replayed = run_in_transaction(_tx)
    headers = {"X-Idempotent-Replay": "true"} if replayed else {}
    return JSONResponse(status_code=status_code, content=body, headers=headers)


@app.get("/todos")
def list_todos(user_id: Optional[UUID] = None, is_completed: Optional[bool] = None):
    def _tx(conn: psycopg.Connection):
        clauses = []
        params = []
        if user_id is not None:
            clauses.append("user_id = %s")
            params.append(str(user_id))
        if is_completed is not None:
            clauses.append("is_completed = %s")
            params.append(is_completed)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT todo_id::text, user_id::text, title, description, priority, is_completed, created_at::text, updated_at::text
            FROM todos
            {where_sql}
            ORDER BY created_at DESC
            LIMIT 200
        """
        return conn.execute(query, params).fetchall()

    return run_in_transaction(_tx)


@app.patch("/todos/{todo_id}")
def update_todo(todo_id: UUID, payload: TodoUpdate):
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields provided to update")

    def _tx(conn: psycopg.Connection):
        set_parts = [f"{k} = %s" for k in updates.keys()]
        set_parts.append("updated_at = now()")
        params = list(updates.values()) + [str(todo_id)]

        row = conn.execute(
            f"""
            UPDATE todos
            SET {', '.join(set_parts)}
            WHERE todo_id = %s
            RETURNING todo_id::text, user_id::text, title, description, priority, is_completed, created_at::text, updated_at::text
            """,
            params,
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Todo not found")
        return row

    return run_in_transaction(_tx)


@app.delete("/todos/{todo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_todo(todo_id: UUID):
    def _tx(conn: psycopg.Connection):
        row = conn.execute(
            "DELETE FROM todos WHERE todo_id = %s RETURNING todo_id", (str(todo_id),)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Todo not found")

    run_in_transaction(_tx)
    return None
