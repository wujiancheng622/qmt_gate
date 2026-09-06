"""事件扇出中枢：把 QMT 回调线程产生的事件送到每一个 WebSocket 订阅者。

替代原来那个「全局一个 `queue.Queue`，WebSocket 端轮询 `get_nowait()`」的做法。
那个做法有三个问题：

1. **多客户端会瓜分事件。** 一个事件被谁 `get` 到就归谁，第二个客户端根本看不到。
   单客户端时看不出来，接上第二个消费者（监控面板、另一个策略）就开始随机丢成交
   回报 —— 而且丢得毫无征兆。
2. **队列无界。** 回调无条件 `put`，没有客户端连接时事件永久堆积；等有人连上来，
   又会被一次性灌进一整天的历史事件。
3. **忙轮询。** 每 10ms 醒一次，空跑也在烧 CPU。

现在的做法：每个订阅者一条**有界** `asyncio.Queue`，发布时逐个投递。没有订阅者
就什么都不做（不再堆积）；某个客户端消费不过来时，只丢它自己那条队列里最老的
事件，不影响别人。

线程模型：`publish()` 从 QMT/桥的回调线程调用，投递经
`loop.call_soon_threadsafe()` 回到各订阅者自己的事件循环，所以订阅者拿到的
`asyncio.Queue` 始终只在它自己的 loop 线程里被碰。
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

# 每个订阅者最多缓冲多少事件。够覆盖一次短暂的消费停顿，又不会让一个卡住的
# 客户端把内存吃光。
DEFAULT_MAX_BUFFERED_EVENTS = 1000


class Subscriber:
    """一个 WebSocket 连接的事件缓冲。"""

    def __init__(self, loop: asyncio.AbstractEventLoop, maxsize: int):
        self._loop = loop
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self.dropped = 0  # 因为消费不过来而被丢弃的事件数

    def offer(self, event: Dict[str, Any]) -> None:
        """从任意线程投递一个事件。"""

        try:
            self._loop.call_soon_threadsafe(self._put, event)
        except RuntimeError:
            # loop 已经关闭 —— 客户端正在断开，事件没有去处，丢掉即可。
            pass

    def _put(self, event: Dict[str, Any]) -> None:
        """在订阅者自己的 loop 线程里入队。"""

        try:
            self._queue.put_nowait(event)
            return
        except asyncio.QueueFull:
            pass

        # 满了就丢最老的那条。行情/回报这类事件里，新的比旧的有价值；
        # 而且宁可这个客户端丢几条，也不能让它把服务端拖垮。
        try:
            self._queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            pass

        self.dropped += 1
        if self.dropped == 1 or self.dropped % 100 == 0:
            logger.warning(
                "websocket subscriber is falling behind; dropped %d event(s)",
                self.dropped,
            )

    async def get(self) -> Dict[str, Any]:
        """取下一个事件，没有就挂起等待（不轮询）。"""

        return await self._queue.get()


class EventHub:
    """订阅者注册表 + 发布入口。"""

    def __init__(self, maxsize: int = DEFAULT_MAX_BUFFERED_EVENTS):
        self._lock = threading.Lock()
        self._subscribers: List[Subscriber] = []
        self._maxsize = maxsize

    def subscribe(self) -> Subscriber:
        """登记一个订阅者，绑定到调用方当前的事件循环。"""

        sub = Subscriber(asyncio.get_running_loop(), self._maxsize)
        with self._lock:
            self._subscribers.append(sub)
            count = len(self._subscribers)
        logger.info("websocket subscriber attached (total=%d)", count)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        with self._lock:
            if sub in self._subscribers:
                self._subscribers.remove(sub)
            count = len(self._subscribers)
        logger.info(
            "websocket subscriber detached (total=%d, dropped=%d)", count, sub.dropped
        )

    def publish(self, event: Dict[str, Any]) -> None:
        """把事件送给当前所有订阅者。从 QMT 回调线程调用。

        没有订阅者时这是一个空操作 —— 事件不再无人消费地堆积。
        """

        with self._lock:
            subscribers = list(self._subscribers)
        for sub in subscribers:
            sub.offer(event)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)
