"""The data classes of the adapter: what a load reports about a design."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


class AdapterError(Exception):
    """Raised when a design cannot be loaded or a query cannot be answered."""


class NotAnalysed(AdapterError):
    """Raised for a question on the drivers below a body that the driver analysis did not look at."""


class ParseLimitError(AdapterError):
    """Raised when a text is nested past the limit of the parser of pyslang, which throws instead of a diagnostic."""


@dataclass(frozen=True)
class Diag:
    severity: str
    code: str
    message: str
    path: Path | None
    line: int | None
    offset: int | None
    in_macro: bool = False
    module: str | None = None  # the module the diagnostic is located in (set for dangling / unused entries)
    # the name of the signal the entry is about, slang's first argument (set for dangling / unused entries);
    # not part of equality
    symbol: str | None = field(default=None, compare=False, repr=False)
    # UndrivenPort entries: the port's external name and whether its module reads it; None / False when
    # the symbol could not be resolved (not part of equality)
    port: str | None = field(default=None, compare=False, repr=False)
    read: bool = field(default=False, compare=False, repr=False)


@dataclass(frozen=True)
class PortInfo:
    name: str
    direction: str
    start: int
    end: int
    type_text: str = ""  # ANSI: the data type as `logic ...` with packed dimensions ("" if unknown)
    unpacked: bool = False  # ANSI: the port has unpacked dimensions
    attr_start: int = -1  # offset of the `(*` before the port; -1 when it has no attribute


@dataclass(frozen=True)
class ParamInfo:
    name: str
    default: str | None
    start: int
    end: int
    type_text: str = ""  # the declared data type as written ("" when implicit)
    decl_start: int = -1  # the whole declaration (`parameter int X = 1`), which may hold several names
    decl_end: int = -1
    decl_count: int = 1  # names the declaration declares


@dataclass(frozen=True)
class ConnInfo:
    port: str | None
    expr: str
    start: int
    end: int
    open: int | None = None  # offset of the "(" of a `.name(...)` connection
    at: int = -1  # offset of the expression; -1 when there is none to edit (`.name`, `.*`, empty)


@dataclass(frozen=True)
class ParamOverride:
    name: str | None
    value: str
    start: int
    end: int
    open: int | None = None  # offset of the "(" of a `.name(...)` override


@dataclass(frozen=True)
class DeclInfo:
    """A module-level net or variable declaration."""

    name: str
    kind: str  # "net" | "var"
    type_text: str  # data type (with the net type for a net) and unpacked dimensions
    start: int
    end: int
    stmt_start: int = -1  # the whole declaration statement; -1 when it cannot be edited as text
    stmt_end: int = -1
    stmt_count: int = 1  # names the statement declares
    directive: str | None = None  # a conditional directive inside the statement


@dataclass(frozen=True)
class AssignInfo:
    """One continuous assignment `left = right`."""

    left: str
    right: str
    start: int
    end: int
    stmt_start: int = -1  # the whole `assign ...;` statement; -1 when it cannot be edited as text
    stmt_end: int = -1
    stmt_count: int = 1  # assignments the statement holds
    directive: str | None = None  # a conditional directive inside the statement, up to its semicolon


@dataclass(frozen=True)
class InstanceInfo:
    name: str
    module: str
    path: Path
    from_macro: bool
    stmt_start: int
    stmt_end: int
    module_start: int
    module_end: int
    start: int
    end: int
    params_close: int | None
    ports_close: int
    connections: list[ConnInfo]
    param_overrides: list[ParamOverride]
    ports_open: int = -1
    params_open: int | None = None
    in_generate: bool = False  # inside a generate block, loop or conditional
    is_array: bool = False  # an instance array `u [3:0] (...)`
    conn_directive: str | None = None  # a conditional directive inside the connection list
    override_directive: str | None = None  # ... inside the parameter value list
    attr_start: int = -1  # offset of the `(*` before the instantiation; -1 when it has none or a macro is in it

    block: tuple[str, ...] | None = ()  # the generate blocks around it, outer first; None: a name is not known
    numbered: bool = False  # one of them has no name in the source, so its name is a number

    @property
    def dotted(self) -> str | None:
        """The name by its generate blocks (`g.u`, `genblk1.u`); the plain name outside one; None: not known."""
        return None if self.block is None else ".".join((*self.block, self.name))

    @property
    def reach(self) -> str:
        """The one key of this instance: `ModuleInfo.matches` gives it alone for this text.

        A block of no known name gives `\\0name`, which no script writes; show a key without the `\\0`.
        """
        if self.in_generate:
            return self.dotted or f"\0{self.name}"
        return f"\\{self.name} " if "." in self.name else self.name  # escaped: not a dotted name

    def connection(self, port: str) -> ConnInfo:
        for c in self.connections:
            if c.port == port:
                return c
        raise AdapterError(f"instance {self.name!r} has no connection for port {port!r}")

    def param_override(self, name: str) -> ParamOverride:
        for p in self.param_overrides:
            if p.name == name:
                return p
        raise AdapterError(f"instance {self.name!r} has no override of parameter {name!r}")


@dataclass(frozen=True)
class ModuleInfo:
    name: str
    path: Path
    start: int
    end: int
    ports_close: int | None
    body_end: int
    ports: list[PortInfo]
    params: list[ParamInfo]
    instances: list[InstanceInfo]
    has_macros: bool
    name_end: int = 0
    ports_open: int | None = None
    params_open: int | None = None
    params_close: int | None = None
    port_list_kind: str = "none"  # "ansi" | "nonansi" | "none"
    header_end: int = 0
    body_indent: str = "  "
    decls: list[DeclInfo] = field(default_factory=list)
    assigns: list[AssignInfo] = field(default_factory=list)
    header_has_macros: bool = False
    param_kinds: dict[str, str] = field(default_factory=dict)  # "value" | "local" | "type"
    other_names: frozenset[str] = frozenset()  # typedefs, subroutines, genvars, named blocks
    imports_end: int | None = None  # end of the last package import in the header
    ports_directive: str | None = None  # a conditional directive inside the port list
    params_directive: str | None = None  # ... inside the parameter port list
    disabled_names: dict[str, str] = field(default_factory=dict)  # identifier in directive-disabled text -> directive
    disabled_macro: str | None = None  # the directive of the first disabled text that holds a macro usage or an include
    generate_decls: frozenset[str] = frozenset()  # nets and variables declared inside generate constructs
    generate_assigned: frozenset[str] = frozenset()  # base names assigned inside generate constructs
    generate_text: str = ""  # the generate constructs themselves, without comments

    def resolved(self) -> frozenset[str]:
        """The names that this module resolves to a net, a variable, a port or a parameter."""
        return frozenset([*(p.name for p in self.ports), *(d.name for d in self.decls), *self.param_kinds])

    def port(self, name: str) -> PortInfo:
        for p in self.ports:
            if p.name == name:
                return p
        raise AdapterError(f"module {self.name!r} has no port {name!r}")

    def param(self, name: str) -> ParamInfo:
        for p in self.params:
            if p.name == name:
                return p
        raise AdapterError(f"module {self.name!r} has no parameter {name!r}")

    def matches(self, name: str) -> list[InstanceInfo]:
        """The instance statements that `name` means.

        A dotted name means a generate instance first; an escaped name (`\\a.b `) means only the text in it.
        """
        text = name[1:].rstrip() if name.startswith("\\") else name
        return (
            [i for i in self.instances if i.in_generate and i.reach == name]
            or [i for i in self.instances if not i.in_generate and i.name == text]
            or [i for i in self.instances if i.name == text]
        )

    def renumbered(self, before: ModuleInfo, name: str) -> str | None:
        """How the numbered blocks of the generate instances `name` differ from those in `before`; None: not.

        A number is a place among the constructs of the scope, so only equal names mean the same statement.
        """
        old, new = ([i for i in m.instances if i.in_generate and i.name == name] for m in (before, self))
        if not any(i.numbered for i in (*old, *new)) or [i.dotted for i in old] == [i.dotted for i in new]:
            return None
        was, now = (", ".join(str(i.dotted) for i in found) or "none" for found in (old, new))
        return (
            f"the numbers of the generate blocks that hold {name!r} changed in this run: "
            f"{was} in the input design, {now} now"
        )

    def instance(self, name: str) -> InstanceInfo:
        found = self.matches(name)
        if not found:
            raise AdapterError(f"module {self.name!r} has no instance {name!r}")
        if len(found) > 1:
            raise AdapterError(f"module {self.name!r} has {len(found)} instances named {name!r}")
        return found[0]


@dataclass(frozen=True)
class InstanceSnap:
    module: str
    params: dict[str, str]
    ports: dict[str, tuple[str, int]]
    connections: dict[str, str]
    port_types: dict[str, str] = field(default_factory=dict)
    port_resolved: dict[str, str] = field(default_factory=dict)  # the type behind any alias
    delay: str = ""  # a gate's written delay, e.g. "#2"; "" for none and for a module instance
    strength: str = ""  # a gate's written drive strength, e.g. "(strong1, strong0)"
    modports: dict[str, str] = field(default_factory=dict)  # interface port -> modport of its connection, "" for none
    attrs: dict[str, str] = field(
        default_factory=dict
    )  # "instance:N", "module:N", "port.P:N", "decl.D:N" -> value text
    decls: dict[str, str] = field(default_factory=dict)  # net and variable of the body -> "variable T" | "net N T"
    port_deep: dict[str, str] = field(default_factory=dict)  # port -> the type at every level (`_deep`)
    decl_deep: dict[str, str] = field(default_factory=dict)  # the same names -> the type at every level (`_deep`)


@dataclass(frozen=True)
class Driver:
    is_input_port: bool
    instance: str | None = None  # the instance whose output port connection drives it, else None


@dataclass(frozen=True)
class DriverDetail:
    """One driver of a signal: what drives it and which bits (inclusive range)."""

    kind: str  # "assign" | "process" | "instance" | "input" | "initializer" | "other"
    low: int
    high: int


@dataclass(frozen=True)
class HierRef:
    """A hierarchical name written in an instance: where it is written and what slang resolved it to."""

    host: str  # path of the instance whose module (or one of its port connections) holds the name
    module: str  # that module
    target: str  # the resolved path of the signal, task or function
    signal: bool = True  # False: it names a parameter, or a function in the value of one (LF3)


@dataclass(frozen=True)
class BindRef:
    """A `bind` directive: what it targets (a module or an instance, as written), where it is written, its text."""

    target: str
    instances: list[str]  # the names after the colon of `bind m : i1, i2 ...`
    host: str | None  # the module (or interface, program) that holds it; None at file level
    text: str


@dataclass(frozen=True)
class InstanceSite:
    instance_name: str
    module_name: str
    path: Path
    start: int
    end: int
    from_macro: bool


@dataclass(frozen=True)
class PinConn:
    """How one elaborated instance connects one pin.

    `parent` is the module that holds the instance, `instance` the path of the instance inside it (with the
    names of generate blocks, without indexes). `kind` is "zero" (a literal with the value 0), "port" (the
    name of an input port of the parent: `port`) or "other". `text` is the connection as written.
    """

    parent: str
    instance: str
    text: str
    kind: str
    port: str = ""


@dataclass(frozen=True)
class BusTap:
    """`assign <left> = <net>[<index>]...;` beside the instance `path` (`u_<bus>`) that drives `net` from its port
    `m_<signal>` or `m_<signal>_o`."""

    bus: str
    path: str
    left: str
    signal: str
    index: int | None  # None: the written index is not a position among the slaves
