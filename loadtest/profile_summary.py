import sys
from collections import Counter
from pathlib import Path

TOP = 25
EVENT_LOOP = "Runner.run (asyncio/runners.py"


def frame_name(frame: str) -> str:
    name, _, location = frame.partition(" (")
    return f"{name} ({location.split(':')[0]})" if location else name


def main() -> None:
    stacks = []
    for line in Path(sys.argv[1]).read_text().splitlines():
        stack, _, count = line.rpartition(" ")
        if stack and count.isdigit():
            stacks.append((stack.split(";"), int(count)))
    total = sum(count for _, count in stacks)
    loop = [(frames, count) for frames, count in stacks if any(frame.startswith(EVENT_LOOP) for frame in frames)]
    loop_total = sum(count for _, count in loop)
    waiting = sum(count for frames, count in loop if frames[-1].startswith(EVENT_LOOP))
    busy = [(frames, count) for frames, count in loop if not frames[-1].startswith(EVENT_LOOP)]
    busy_total = sum(count for _, count in busy)
    print(f"py-spy samples, all threads: {total} (100 Hz, --idle). Other threads (Hazelcast client and executor threads) are parked in waits and are excluded below.\n")
    print(f"**Event-loop thread:** {loop_total} samples. Waiting in the loop (leaf `Runner.run`, uvloop native): {waiting} ({100 * waiting / loop_total:.1f} %). Running Python: {busy_total} ({100 * busy_total / loop_total:.1f} %).\n")
    self_time, inclusive = Counter(), Counter()
    for frames, count in busy:
        names = [frame_name(frame) for frame in frames]
        self_time[names[-1]] += count
        for name in set(names):
            inclusive[name] += count
    print("Self time while the event-loop thread runs Python (percent of the busy samples):\n")
    print("| self % | samples | function (file) |")
    print("|---|---|---|")
    for name, count in self_time.most_common(TOP):
        print(f"| {100 * count / busy_total:.1f} | {count} | `{name}` |")
    print("\nInclusive time while busy (percent of the busy samples; frames above the request handler omitted):\n")
    print("| inclusive % | function (file) |")
    print("|---|---|")
    shown = 0
    for name, count in inclusive.most_common():
        if count / busy_total > 0.97:
            continue
        print(f"| {100 * count / busy_total:.1f} | `{name}` |")
        shown += 1
        if shown == TOP:
            break


main()
