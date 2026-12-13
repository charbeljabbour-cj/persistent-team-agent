"""Worker with independent loops for interactive replies, background goals and the scheduler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from persistent_team_agent.bootstrap import Container
from persistent_team_agent.domain.models import DeliveryStatus, GoalStatus, WorkItem
from persistent_team_agent.queue.protocol import BACKGROUND_QUEUE, INTERACTIVE_QUEUE, Lease

logger = logging.getLogger("persistent_team_agent.worker")


class Worker:
    def __init__(self, container: Container, *, retry_delay_seconds: float = 5) -> None:
        self._c = container
        self._retry_delay = retry_delay_seconds

    # Single steps (used by tests, the demo and the async loops) -----------------------------
    def process_interactive_once(self) -> bool:
        lease = self._c.queue.receive(INTERACTIVE_QUEUE)
        if lease is None:
            return False
        try:
            item = WorkItem.model_validate_json(lease.body)
            key = f"reply:{item.source_key}"
            if self._c.repo.delivery_status(key) is not DeliveryStatus.SENT:
                outcome = self._c.agent.respond(item)
                self._c.delivery.deliver(item.reference, outcome.reply, idempotency_key=key)
        except Exception:
            self._fail(lease)
            return True
        self._c.queue.ack(lease)
        return True

    def process_background_once(self) -> bool:
        lease = self._c.queue.receive(BACKGROUND_QUEUE)
        if lease is None:
            return False
        try:
            item = WorkItem.model_validate_json(lease.body)
            goal = self._c.repo.get_goal(item.goal_id or "")
            if goal is not None and goal.status in (GoalStatus.QUEUED, GoalStatus.RUNNING):
                self._c.repo.set_goal_status(goal.id, GoalStatus.RUNNING)
                outcome = self._c.agent.run_goal(goal)
                current = self._c.repo.get_goal(goal.id)
                if current is not None and current.status is not GoalStatus.CANCELLED:
                    self._c.delivery.deliver(
                        goal.reference, outcome.reply, idempotency_key=f"goal:{goal.id}"
                    )
                    self._c.repo.set_goal_status(goal.id, GoalStatus.DONE, outcome.reply)
        except Exception:
            self._fail(lease)
            return True
        self._c.queue.ack(lease)
        return True

    def run_scheduler_once(self) -> int:
        return len(self._c.scheduler.tick())

    def drain(self, max_steps: int = 100) -> int:
        """Process until all queues are idle. Returns the number of steps taken."""
        steps = 0
        while steps < max_steps:
            progressed = self.process_interactive_once()
            progressed = self.process_background_once() or progressed
            progressed = self.run_scheduler_once() > 0 or progressed
            if not progressed:
                break
            steps += 1
        return steps

    def _fail(self, lease: Lease) -> None:
        logger.exception("work item %s failed on attempt %d", lease.message_id, lease.attempts)
        self._c.queue.release(lease, delay_seconds=self._retry_delay * lease.attempts)

    # Long-running service ---------------------------------------------------------------------
    async def run(self, stop: asyncio.Event) -> None:
        interval = self._c.settings.poll_interval_seconds
        await asyncio.gather(
            self._loop(stop, self.process_interactive_once, interval),
            self._loop(stop, self.process_background_once, interval),
            self._loop(stop, lambda: self.run_scheduler_once() > 0, interval),
        )

    @staticmethod
    async def _loop(stop: asyncio.Event, step: Callable[[], bool], interval: float) -> None:
        while not stop.is_set():
            try:
                busy = bool(await asyncio.to_thread(step))
            except Exception:
                logger.exception("worker loop step failed")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=interval)
