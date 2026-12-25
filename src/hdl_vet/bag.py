"""A read-only helper for scripts: hdl-bag names to names and indices of the generated design.

It reads the design that the session was started on and queues nothing. It does not import hdl-bag.
"""

from __future__ import annotations

import re

from hdl_vet.ops import Vet
from hdl_vet.ops.common import VetError


class BagError(VetError):
    """A bus or a slave that cannot be told from the design."""


_PROTOCOL = r"_(?:ahb|apb[34]?|axil?)"


def _readings(bus: str, left: str, signal: str) -> set[str]:
    """Every slave that the name `left` can be read as: `<slave>_<protocol>_<signal>`, or
    `<bus>_[<adapter>_]2_<slave>[_<protocol>]_<signal>` for a bridge and for a slave behind adapters. Nothing else
    stands between the parts, so that `timer` does not take the signals of a slave `timer_hi`."""
    if not left.endswith(f"_{signal}"):
        return set()
    rest = left.removesuffix(f"_{signal}")
    found = set()
    if match := re.fullmatch(rf"(.+){_PROTOCOL}", rest):
        found.add(match[1])
    for head in (rf"{re.escape(bus)}_2_", rf"{re.escape(bus)}_[a-z0-9]+_2_"):
        if match := re.fullmatch(rf"{head}(.+)", rest):
            found.add(match[1])
            if shorter := re.fullmatch(rf"(.+){_PROTOCOL}", match[1]):
                found.add(shorter[1])
    return found


class Bag:
    def __init__(self, vet: Vet) -> None:
        self._taps, unreadable = vet.session.baseline.bus_taps()
        # A name in a form that is not known hides its slave, and another name of the bus could be read as that slave.
        self._unreadable = unreadable | {
            t.bus for t in self._taps if not t.left.startswith("unused_") and not _readings(t.bus, t.left, t.signal)
        }

    def buses(self) -> list[str]:
        """The names of the buses that can be read, sorted."""
        return sorted({t.bus for t in self._taps} - self._unreadable)

    def bus_path(self, bus: str) -> str:
        """The hierarchical path of the instance of `bus`."""
        paths = sorted({t.path for t in self._taps if t.bus == bus})
        if not paths:
            raise BagError(f"bag: no bus {bus!r}")
        if len(paths) > 1:
            raise BagError(f"bag: the bus {bus!r} has more than one instance: {', '.join(paths)}")
        return paths[0]

    def slave_index(self, slave: str, bus: str | None = None) -> int:
        """The index of the slave port of `bus` that `slave` is connected to."""
        if bus is not None and bus not in {t.bus for t in self._taps} | self._unreadable:
            raise BagError(f"bag: no bus {bus!r} (looked for the slave {slave!r})")
        # Without a bus, the slave could also be on one that cannot be read.
        unreadable = sorted(self._unreadable if bus is None else self._unreadable & {bus})
        if unreadable:
            raise BagError(
                f"bag: the index of the slave {slave!r} cannot be told: a use of the bus {unreadable[0]!r} gives no"
                " position" + ("; give bus=" if bus is None else "")
            )
        found: dict[str, set[int | None]] = {}
        for t in self._taps:
            if bus not in (None, t.bus):
                continue
            names = _readings(t.bus, t.left, t.signal)
            if slave not in names:
                continue
            if len(names) > 1:
                raise BagError(
                    f"bag: the index of the slave {slave!r} cannot be told: the name {t.left!r} on the bus {t.bus!r}"
                    f" can be read as any of the slaves {', '.join(sorted(names))}"
                )
            found.setdefault(t.bus, set()).add(t.index)
        if not found:
            raise BagError(f"bag: no slave {slave!r}" + ("" if bus is None else f" on the bus {bus!r}"))
        if len(found) > 1:
            raise BagError(f"bag: the slave {slave!r} is on more than one bus ({', '.join(sorted(found))}); give bus=")
        ((name, indices),) = found.items()
        positions = {i for i in indices if i is not None}
        if None in indices:
            raise BagError(
                f"bag: the index of the slave {slave!r} cannot be told: a use of the bus {name!r} gives no position"
            )
        if len(positions) > 1:
            raise BagError(f"bag: the slave {slave!r} has more than one index on the bus {name!r}: {sorted(positions)}")
        return positions.pop()
