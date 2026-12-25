"""A proof that runs the Yosys runtime out of memory says so (#236).

Measured on 2026-12-25: the self-compare of `axi_dw_upsizer` in demo_ss-flat stopped `equiv_simple` with a Wasm trap
("thrown Wasm exception") after the memory of the Yosys runtime reached its 4 GiB limit. The result was "error", which
is right, but the detail named only the trap. The owner chose on 2026-12-25 to keep "error" and name the cause.

OM1 When a run of Yosys stops with an exception and the linear memory of the Yosys runtime is within 512 MiB of its
    4 GiB limit, the detail of the "error" starts with "Yosys most likely ran out of memory: it stopped with <n> MiB
    of the 4 GiB that the Yosys runtime has". The text of the exception follows. Measured on the case of #236: the
    run stopped at 3991 MiB, because the allocation that failed was larger than what was left. A normal run of the
    corpus uses about 650 MiB.
OM2 Any other crash keeps the detail it had: "Yosys crashed: <type>: <text>". When the size of the memory cannot be
    read, the detail is that one too.
OM3 The status is "error" in every case.
OM4 `equiv._yosys_memory()` gives the size in bytes of the linear memory of the last Yosys run in this process, or
    None when it cannot be read. `equiv._crash_detail(exc, memory)` gives the detail.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv

GIB = 1 << 30


@pytest.mark.parametrize("memory", [4 * GIB, 4185849856, 4 * GIB - (511 << 20)])
def test_a_crash_at_the_limit_names_the_memory(memory):
    """OM1."""
    detail = equiv._crash_detail(RuntimeError("thrown Wasm exception"), memory)
    mib = memory >> 20
    assert detail.startswith(
        f"Yosys most likely ran out of memory: it stopped with {mib} MiB of the 4 GiB that the Yosys runtime has"
    ), detail
    assert "thrown Wasm exception" in detail, detail


@pytest.mark.parametrize("memory", [None, 0, 650 << 20, 4 * GIB - (513 << 20)])
def test_any_other_crash_keeps_its_detail(memory):
    """OM2."""
    detail = equiv._crash_detail(RuntimeError("thrown Wasm exception"), memory)
    assert detail == "Yosys crashed: RuntimeError: thrown Wasm exception", detail


@pytest.mark.skipif(not equiv.available(), reason="needs yowasp-yosys")
def test_the_memory_of_a_run_can_be_read(tmp_path, monkeypatch):
    """OM4: after a small run the size is known and below the limit."""
    monkeypatch.chdir(tmp_path)
    code, _ = equiv._run_yosys(
        "read_verilog -sv <<EOT\nmodule m (input a, output b); assign b = a; endmodule\nEOT\n", "m"
    )
    assert code == 0
    size = equiv._yosys_memory()
    assert size is not None and 0 < size < 4 * GIB, size
