import asyncio
import datetime
import threading
from concurrent.futures import TimeoutError as FutureTimeout
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.database import SessionLocal
from app import models, docker_runner
from app.security import hash_token

router = APIRouter()

async def _authed_user(ws: WebSocket, db):
    raw = ws.cookies.get("lofi_session")
    if not raw:
        return None
    sess = db.query(models.Session).filter_by(token_hash=hash_token(raw), revoked=False).first()
    if not sess or sess.expires_at < datetime.datetime.utcnow():
        return None
    return db.query(models.User).get(sess.user_id)

@router.websocket("/ws/projects/{project_id}/logs")
async def ws_logs(ws: WebSocket, project_id: int):
    await ws.accept()
    db = SessionLocal()
    try:
        user = await _authed_user(ws, db)
        if not user:
            await ws.send_text("[auth] not signed in")
            await ws.close()
            return
        p = db.query(models.Project).filter_by(id=project_id).first()
        if not p or (p.owner_id != user.id and not user.is_admin):
            await ws.send_text("[error] project not found")
            await ws.close()
            return
        if not p.container_id:
            await ws.send_text("[info] not deployed yet")
            await ws.close()
            return

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        stop_event = threading.Event()

        def enqueue_from_thread(message: str):
            while not stop_event.is_set():
                future = asyncio.run_coroutine_threadsafe(queue.put(message), loop)
                try:
                    future.result(timeout=1)
                    return
                except FutureTimeout:
                    future.cancel()
                except RuntimeError:
                    return

        def pump():
            try:
                for line in docker_runner.stream_logs(p.container_id, stop_event):
                    if stop_event.is_set():
                        break
                    enqueue_from_thread(line)
            except Exception as exc:
                if not stop_event.is_set():
                    enqueue_from_thread(f"[stream ended: {type(exc).__name__}]")

        worker = asyncio.create_task(asyncio.to_thread(pump))
        try:
            while True:
                try:
                    line = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    if worker.done():
                        break
                    continue
                await asyncio.sleep(0.25)
                parts = [line]
                while not queue.empty():
                    parts.append(queue.get_nowait())
                await ws.send_text("".join(parts)[-20000:])
        finally:
            stop_event.set()
            try:
                await asyncio.wait_for(asyncio.shield(worker), timeout=2.0)
            except (asyncio.TimeoutError, Exception):
                # Docker's configured 60s request timeout bounds any remaining worker read.
                pass
    except WebSocketDisconnect:
        pass
    finally:
        db.close()
