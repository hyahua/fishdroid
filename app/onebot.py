"""OneBotHub：协议端反向 WebSocket 服务端 + HTTP 兜底 action 客户端。"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Awaitable, Callable

from aiohttp import WSMsgType, web

from .logutil import logger


class _Connection:
    def __init__(self, ws: web.WebSocketResponse, self_id: str):
        self.ws = ws
        self.self_id = self_id
        self.pending: dict[str, asyncio.Future] = {}
        self.connected_at = time.time()
        # 读循环只入队，业务在 worker 里串行跑；OCR 再慢也不会堵住心跳/ACK。
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)
        self.worker: asyncio.Task | None = None


class OneBotHub:
    def __init__(
        self,
        *,
        uin: str,
        host: str,
        port: int,
        path: str,
        token: str = "",
        http_url: str = "",
        http_token: str = "",
    ):
        self.uin = str(uin or "")
        self.host = host
        self.port = int(port)
        self.path = path if path.startswith("/") else "/" + path
        self.token = token
        self.http_url = http_url.rstrip("/")
        self.http_token = http_token
        self.on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self._connections: dict[str, _Connection] = {}
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._http_session = None

    # ------------------------------------------------------------------ server
    async def start(self) -> None:
        app = web.Application()
        app.router.add_get(self.path, self._handle_ws)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        try:
            await self._site.start()
        except OSError as exc:
            # 自重启时旧进程端口可能还没释放；清理半成品 runner，交给调用方重试
            try:
                await self._runner.cleanup()
            except Exception:  # noqa: BLE001
                pass
            self._runner = None
            self._site = None
            raise RuntimeError(
                f"无法监听 {self.host}:{self.port}{self.path} —— 端口被占用？"
                f"（另一个实例是否还在运行）: {exc}"
            ) from exc
        logger.info(
            f"[onebot] 等待协议端连接 ws://{self.host}:{self.port}{self.path}（uin={self.uin}）"
        )

    async def disconnect_clients(self) -> int:
        """只断开当前协议端连接，保留本账号的 WS 监听端口。

        协议切换时用：旧协议端先释放连接，新协议端再连进同一个 hub。
        """
        count = 0
        for conn in list(self._connections.values()):
            count += 1
            try:
                await conn.ws.close()
            except Exception:  # noqa: BLE001
                pass
            for fut in conn.pending.values():
                if not fut.done():
                    fut.cancel()
        self._connections.clear()
        if count:
            logger.info(f"[onebot] 已主动断开 {self.uin} 的 {count} 个连接（保留监听）")
        return count

    async def stop(self) -> None:
        await self.disconnect_clients()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def _authorized(self, request: web.Request) -> bool:
        if not self.token:
            return True
        if request.headers.get("Authorization", "") == f"Bearer {self.token}":
            return True
        return request.query.get("access_token") == self.token

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        if not self._authorized(request):
            logger.warning("[onebot] 拒绝未授权连接")
            return web.Response(status=403, text="invalid access token")

        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        self_id = str(request.headers.get("X-Self-ID") or self.uin or "")
        conn = _Connection(ws, self_id)
        prev = self._connections.get(self_id)
        self._connections[self_id] = conn
        if prev is not None and prev is not conn:
            # 协议端重连时旧连接可能还没收到 close 事件。先关掉旧的，并让
            # 旧连接的 finally 只清理自己，不能把刚建立的新连接从字典里删掉。
            logger.info(f"[onebot] replacing stale connection self_id={self_id}")
            try:
                await prev.ws.close()
            except Exception:  # noqa: BLE001
                pass
        logger.info(f"[onebot] 协议端 connected self_id={self_id}")
        conn.worker = asyncio.create_task(self._event_worker(conn))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await self._on_text(conn, msg.data)
                elif msg.type == WSMsgType.ERROR:
                    logger.warning(f"[onebot] ws error: {ws.exception()}")
                    break
        finally:
            # 同一个 self_id 可能先后建立多条连接；旧连接退出时不能误删
            # 仍在工作的新连接（否则 hub 显示离线、发送全部返回 None）。
            if self._connections.get(self_id) is conn:
                self._connections.pop(self_id, None)
            if conn.worker is not None:
                conn.worker.cancel()
                try:
                    await conn.worker
                except (asyncio.CancelledError, Exception):
                    pass
            for fut in conn.pending.values():
                if not fut.done():
                    fut.cancel()
            logger.info(f"[onebot] disconnected self_id={self_id}")
        return ws

    async def _event_worker(self, conn: _Connection) -> None:
        """按顺序消费消息事件；与 WS 读循环解耦，OCR 慢不阻塞心跳。"""
        while True:
            payload = await conn.queue.get()
            try:
                if self.on_event is not None:
                    await self.on_event(payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error(f"[onebot] 事件处理异常: {type(exc).__name__}: {exc}")
            finally:
                conn.queue.task_done()

    async def _on_text(self, conn: _Connection, text: str) -> None:
        try:
            payload = json.loads(text)
        except Exception:  # noqa: BLE001
            logger.debug(f"[onebot] 非 JSON 帧: {text[:120]}")
            return
        if not isinstance(payload, dict):
            return

        echo = payload.get("echo")
        if echo is not None and ("status" in payload or "retcode" in payload):
            fut = conn.pending.pop(str(echo), None)
            if fut is not None and not fut.done():
                fut.set_result(payload)
            return

        post_type = payload.get("post_type")
        if post_type == "meta_event":
            meta_type = payload.get("meta_event_type")
            if meta_type == "lifecycle":
                logger.info(
                    f"[onebot] lifecycle {payload.get('sub_type')} "
                    f"self_id={payload.get('self_id')}"
                )
            return
        if post_type in ("message", "message_sent"):
            if self.on_event is not None:
                try:
                    conn.queue.put_nowait(payload)
                except asyncio.QueueFull:
                    # 读循环不能停：丢掉最旧一条，为当前事件腾位置。
                    try:
                        conn.queue.get_nowait()
                        conn.queue.task_done()
                    except Exception:  # noqa: BLE001
                        pass
                    logger.warning(
                        f"[onebot] evt=onebot.queue_full self_id={conn.self_id} "
                        f"size={conn.queue.maxsize}，丢弃最旧事件"
                    )
                    try:
                        conn.queue.put_nowait(payload)
                    except asyncio.QueueFull:
                        pass
            return
        logger.debug(f"[onebot] 忽略事件 post_type={post_type}")

    # ------------------------------------------------------------------ actions
    def _pick(self, self_id: str | None) -> _Connection | None:
        if self_id and self_id in self._connections:
            return self._connections[self_id]
        if self.uin and self.uin in self._connections:
            return self._connections[self.uin]
        return next(iter(self._connections.values()), None)

    async def send_action(
        self,
        action: str,
        params: dict[str, Any],
        *,
        self_id: str | None = None,
        timeout: float = 15.0,
        wait_ack: bool = True,
    ) -> dict[str, Any] | None:
        conn = self._pick(self_id)
        if conn is None:
            return await self._http_action(action, params)

        echo = uuid.uuid4().hex
        try:
            await conn.ws.send_json({"action": action, "params": params, "echo": echo})
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[onebot] action {action} 发送失败: {type(exc).__name__}: {exc}")
            return None
        if not wait_ack:
            # fire-and-forget：本地连接发出即视为成功，不等 ACK
            #（协议端对收竿/查询类动作回执很慢，等待只会白卡 15 秒）
            return {"status": "ok", "async": True}
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        conn.pending[echo] = fut
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning(f"[onebot] action {action} 超时（{timeout:.0f}s）")
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[onebot] action {action} 失败: {type(exc).__name__}: {exc}")
            return None
        finally:
            conn.pending.pop(echo, None)

    async def _http_action(
        self, action: str, params: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not self.http_url:
            return None
        try:
            import aiohttp

            if self._http_session is None or self._http_session.closed:
                self._http_session = aiohttp.ClientSession()
            headers = {}
            if self.http_token:
                headers["Authorization"] = f"Bearer {self.http_token}"
            async with self._http_session.post(
                f"{self.http_url}/{action}", json=params, headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                return await resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[onebot] HTTP action {action} 失败: {type(exc).__name__}: {exc}")
            return None

    async def call_action(
        self, action: str, params: dict[str, Any],
        self_id: str | None = None, timeout: float = 10.0,
    ) -> dict[str, Any] | None:
        """通用动作调用（等回执）；如 get_group_member_list。"""
        return await self.send_action(
            action, params, self_id=self_id, timeout=timeout, wait_ack=True
        )

    async def send_group_msg(
        self, group_id: Any, message: list[dict[str, Any]], self_id: str | None = None,
        wait_ack: bool = False,
    ) -> bool:
        gid: Any = int(group_id) if str(group_id).isdigit() else str(group_id)
        # 普通指令 fire-and-forget；献祭上供需要确认引用是否真的成立，单独等回执
        res = await self.send_action(
            "send_group_msg", {"group_id": gid, "message": message},
            self_id=self_id, wait_ack=wait_ack,
        )
        ok = bool(res and res.get("status") == "ok")
        if not ok:
            logger.warning(f"[onebot] 发送失败 group={group_id}: {res}")
        return ok

    async def send_private_msg(
        self, user_id: Any, message: list[dict[str, Any]], self_id: str | None = None
    ) -> bool:
        if self_id and ((self.uin and self.uin != self_id)
                        or (self._connections and self_id not in self._connections)):
            return False
        uid: Any = int(user_id) if str(user_id).isdigit() else str(user_id)
        if any(segment.get("type") == "image" for segment in message):
            # 每张图独占一条记录，标题与图片合并为一次私聊。给聊天记录卡片留出回执时间。
            nodes = [
                {"type": "node", "data": {"uin": str(self_id or self.uin),
                 "name": "钓鱼助手", "content": [segment]}}
                for segment in message
            ]
            res = await self.send_action(
                "send_private_forward_msg", {"user_id": uid, "messages": nodes},
                self_id=self_id, wait_ack=True, timeout=60,
            )
        else:
            res = await self.send_action(
                "send_private_msg", {"user_id": uid, "message": message},
                self_id=self_id, wait_ack=True,
            )
        ok = bool(res and res.get("status") == "ok")
        if not ok:
            logger.warning(f"[onebot] 发送失败 private={user_id}: {res}")
        return ok

    # ------------------------------------------------------------------ status
    def status(self) -> dict[str, Any]:
        conn = self._pick(None)
        return {
            "uin": self.uin,
            "endpoint": f"{self.host}:{self.port}{self.path}",
            "connected": conn is not None,
            "self_id": conn.self_id if conn else "",
            "since": conn.connected_at if conn else 0,
        }
