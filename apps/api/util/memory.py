"""Heavy work (running code, reading files, listening) shares one machine with
the database and the website. It may take only what is free, and when memory
runs out all the same, the system ends it first and not them."""

import asyncio
import os
import signal

MB = 1024 * 1024
# Left for everything else on the machine.
_KEPT = 120 * MB


def spare(most: int) -> int:
    """How many bytes a heavy job may use now, at most this many."""
    try:
        with open("/proc/meminfo") as f:
            facts = {line.split(":")[0]: int(line.split()[1]) * 1024 for line in f}
        # What lies on disk is slow, so only half of it counts.
        free = facts["MemAvailable"] + facts.get("SwapFree", 0) // 2
    except (OSError, KeyError, ValueError, IndexError):
        return most
    return max(0, min(most, free - _KEPT))


def end_me_first() -> None:
    """Called in the heavy process itself."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def used(pids: list[int]) -> int:
    """What these processes really take. Pages they share are counted once."""
    page, total = os.sysconf("SC_PAGE_SIZE"), 0
    for pid in pids:
        try:
            with open(f"/proc/{pid}/statm") as f:
                facts = f.read().split()
            total += (int(facts[1]) - int(facts[2])) * page
        except (OSError, IndexError, ValueError):
            continue
    return total


async def watch(pid: int, most: int) -> None:
    """Ends a process that takes more than it may."""
    while True:
        await asyncio.sleep(0.3)
        if used([pid]) > most:
            os.kill(pid, signal.SIGKILL)
            return
