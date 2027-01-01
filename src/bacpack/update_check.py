"""Asks GitHub once a day whether a newer BACpack release exists.

Runs in the web process only.  The answer lives in memory: a restart asks
again.  A failed request keeps the last good answer and says nothing, since
a site with no outbound route would otherwise log the same failure daily.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Optional

import httpx
from packaging.version import InvalidVersion, Version

from . import bacpack_version, held_tasks, timeutil
from .models import ServerSettings

logger = logging.getLogger(__name__)

LATEST_RELEASE_URL = "https://api.github.com/repos/dmpatters/BACpack/releases/latest"
# A release link is shown to the user and followed from the nav, so only a
# link into this repo is accepted from the response.
RELEASE_LINK_PREFIX = "https://github.com/dmpatters/BACpack/releases/"
FIRST_CHECK_DELAY_SECONDS = 30.0
CHECK_INTERVAL_SECONDS = 24 * 60 * 60.0
REQUEST_TIMEOUT_SECONDS = 10.0


def _parse(tag) -> Optional[Version]:
    if not isinstance(tag, str):
        return None
    try:
        return Version(tag.strip().lstrip("vV"))
    except InvalidVersion:
        return None


class UpdateChecker:
    def __init__(
        self,
        session_factory,
        *,
        installed: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        first_delay: float = FIRST_CHECK_DELAY_SECONDS,
        interval: float = CHECK_INTERVAL_SECONDS,
    ):
        self._session_factory = session_factory
        self._installed = installed if installed is not None else bacpack_version()
        self._transport = transport
        self._first_delay = first_delay
        self._interval = interval
        self._task: Optional[asyncio.Future] = None
        self._wake = asyncio.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._announced: set[str] = set()
        self.enabled = True
        self.latest_version: Optional[str] = None
        self.release_url: Optional[str] = None
        self.checked_at: Optional[dt.datetime] = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._loop = asyncio.get_running_loop()
            # Read before serving, so the first page shows the stored switch;
            # only the check itself waits.
            self.enabled = self._read_switch()
            self._task = held_tasks.start(self._check_daily())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def poke(self) -> None:
        """The switch was saved: act on it now rather than at the next wake.
        Called from a route's worker thread, so it hands the event to the loop."""
        if self._loop is None:
            self._wake.set()
        else:
            self._loop.call_soon_threadsafe(self._wake.set)

    def set_enabled(self, enabled: bool) -> None:
        """What a request sees at once; the loop then checks or clears."""
        self.enabled = enabled
        if not enabled:
            self._clear()
        self.poke()

    def _read_switch(self) -> bool:
        with self._session_factory() as session:
            settings = session.get(ServerSettings, 1)
            return True if settings is None else bool(settings.update_check_enabled)

    async def apply_switch(self) -> None:
        self.enabled = await asyncio.to_thread(self._read_switch)
        if self.enabled:
            await self.check_once()
        else:
            self._clear()

    def _clear(self) -> None:
        self.latest_version = None
        self.release_url = None
        self.checked_at = None

    async def _check_daily(self) -> None:
        delay = self._first_delay
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            try:
                await self.apply_switch()
            except Exception:  # a bad wake must not end the daily loop
                pass
            delay = self._interval

    async def check_once(self) -> None:
        try:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=REQUEST_TIMEOUT_SECONDS,
                headers={"User-Agent": f"BACpack/{self._installed}", "Accept": "application/vnd.github+json"},
            ) as client:
                response = await client.get(LATEST_RELEASE_URL)
            response.raise_for_status()
            data = response.json()
            tag = data["tag_name"]
            link = data["html_url"]
        except Exception:  # every failure is the same: keep the last answer
            return
        latest = _parse(tag)
        installed = _parse(self._installed)
        if latest is None or installed is None or latest.is_prerelease:
            return
        if not isinstance(link, str) or not link.startswith(RELEASE_LINK_PREFIX):
            return
        # The switch can go off while the request is out.
        if not self.enabled:
            return

        self.checked_at = timeutil.utc_now()
        if latest <= installed:
            self.latest_version = None
            self.release_url = None
            return
        self.latest_version = str(latest)
        self.release_url = link
        if self.latest_version not in self._announced:
            self._announced.add(self.latest_version)
            logger.info("BACpack %s is out (installed %s): %s", self.latest_version, self._installed, link)
