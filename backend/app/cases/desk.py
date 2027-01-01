"""Runs one task for each open case. A crash in one case never stops another."""

import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.cases.letters import Topic
from app.cases.release import ReleaseWork
from app.cases.theft import TheftWork
from app.cases.work import CaseWork, Tools
from app.city import CityRejected, CityUnavailable
from app.models import Case, CaseKind, CaseStatus, Run

log = logging.getLogger(__name__)

MIN_PAUSE, MAX_PAUSE = 0.2, 3.0  # seconds between two looks at a case; most looks only read our database


class RefusalWork(CaseWork):
    """Nothing to investigate: explain the refusal and close."""

    async def work(self) -> bool:
        opened = next(step for step in await self.store.steps(self.case) if step.key == "opened")
        warnings = opened.details["warnings"]
        report = "\n".join([f"{self.case.city_case_id}: {opened.text} {opened.details['summary']}", *warnings])
        if self.case.kind == CaseKind.DUPLICATE:
            return await self.close("DUPLICATE", Topic.DUPLICATE, report, [], [])
        report += "\nNothing was shared, and no account was touched."
        return await self.close("REJECTED", Topic.PRIVACY, report, [], [])


WORK: dict[str, type[CaseWork]] = {
    CaseKind.THEFT: TheftWork,
    CaseKind.FROZEN_MONEY: ReleaseWork,
    CaseKind.REFUSED: RefusalWork,
    CaseKind.DUPLICATE: RefusalWork,
}


class Desk:
    def __init__(self, tools: Tools, retry_base: float, retry_max: float) -> None:
        self._tools = tools
        self._retry_base = retry_base
        self._retry_max = retry_max
        self._tasks: dict[int, asyncio.Task[None]] = {}

    def start(self, run: Run, case: Case) -> None:
        """Work on the case until it is closed. Does nothing if somebody already does."""
        if case.id not in self._tasks and case.status == CaseStatus.OPEN:
            pause = min(max((run.seconds_per_minute or 9) / 6, MIN_PAUSE), MAX_PAUSE)
            task = asyncio.create_task(self._work_on(WORK[case.kind](self._tools, case.id), case, pause))
            self._tasks[case.id] = task
            task.add_done_callback(lambda _: self._tasks.pop(case.id, None))

    async def resume(self, run_pk: int) -> None:
        """After a restart: every case that is still open."""
        run = await self._tools.store.run(run_pk)
        for case in await self._tools.store.cases(run_pk):
            self.start(run, case)

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _work_on(self, work: CaseWork, case: Case, pause: float) -> None:
        try:
            await self._look_until_closed(work, case, pause)
        finally:
            work.stop()

    async def _look_until_closed(self, work: CaseWork, case: Case, pause: float) -> None:
        failures = 0
        while True:
            try:
                if await work.tick():
                    return
                failures = 0
                await asyncio.sleep(pause)
                continue
            except CityRejected as error:
                # RUN_FINISHED is normal at the end: the next look sees that the run is over.
                log.warning("%s: the city refused: %s", case.city_case_id, error)
            except (CityUnavailable, SQLAlchemyError, OSError) as error:
                log.warning("%s: %s, trying again", case.city_case_id, type(error).__name__)
            except Exception as error:
                # Only the type and the place: the text can contain customer data.
                place = error.__traceback__
                while place and place.tb_next:
                    place = place.tb_next
                where = f"{place.tb_frame.f_code.co_name}:{place.tb_lineno}" if place else "?"
                log.error("%s crashed: %s in %s", case.city_case_id, type(error).__name__, where)
            failures += 1
            await asyncio.sleep(min(self._retry_base * 2 ** (failures - 1), self._retry_max))
