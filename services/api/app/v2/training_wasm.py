"""Compile only inside YoWASP's virtual filesystem. Run only in a fresh fuel-limited store."""
import functools
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import wasmtime as wt

from .contracts import DomainError

COMPILER = Path(__file__).resolve().parents[2] / "training-compiler" / "compile.mjs"
_cfg = wt.Config()
_cfg.consume_fuel = True
_engine = wt.Engine(_cfg)
_slots = threading.BoundedSemaphore(2)


@functools.lru_cache(maxsize=20)
def compile_cpp(source, language="C++17"):
    if not isinstance(source, str) or not 1 <= len(source.encode()) <= 32768:
        raise DomainError("TRAINING_SYNTAX", 422)
    with _slots:
        try:
            proc = subprocess.run(["node", "--max-old-space-size=512", str(COMPILER), language],
                input=source.encode(), capture_output=True, cwd=COMPILER.parent, timeout=45,
                env={k:v for k,v in os.environ.items() if k.upper() in
                     {"PATH","SYSTEMROOT","TEMP","TMP","TMPDIR","WINDIR"}})
        except (OSError, subprocess.TimeoutExpired):
            raise DomainError("CPP_COMPILER_UNAVAILABLE", 503) from None
    if proc.returncode or not proc.stdout.startswith(b"\0asm"):
        if b"ERR_MODULE_NOT_FOUND" in proc.stderr:
            raise DomainError("CPP_COMPILER_UNAVAILABLE", 503)
        raise DomainError("CPP_COMPILE_ERROR", 422,
                          diagnostic=proc.stderr.decode("utf8", "replace")[:1800])
    if len(proc.stdout) > 5000000:
        raise DomainError("CPP_BINARY_LIMIT", 422)
    return wt.Module(_engine, proc.stdout)


def run(module, data, budget=30000000):
    output = bytearray()
    def write(chunk):
        if len(output) + len(chunk) > 16384:
            output.extend(b"!" * max(0, 16385-len(output)))
            return -1
        output.extend(chunk)
        return len(chunk)

    with tempfile.TemporaryDirectory(prefix="training-",dir=os.environ["TEMP"]) as tmp:
        stdin = Path(tmp) / "input"
        stdin.write_bytes((data.strip()+"\n").encode())
        with wt.Store(_engine) as store, wt.Linker(_engine) as linker:
            wasi = wt.WasiConfig()
            wasi.stdin_file = str(stdin)
            wasi.stdout_custom = write
            store.set_wasi(wasi)
            store.set_limits(memory_size=67108864, table_elements=10000, instances=2)
            store.set_fuel(budget)
            linker.define_wasi()
            status = "ok"
            start = time.perf_counter_ns()
            try:
                instance = linker.instantiate(store,module)
                instance.exports(store)["_start"](store)
            except wt.ExitTrap as e:
                if e.code:
                    status = "error"
            except (wt.Trap, wt.WasmtimeError):
                status = "limit" if store.get_fuel() == 0 else "error"
            elapsed = (time.perf_counter_ns()-start)//1000
            if len(output)>16384:
                status = "error"
            return dict(output=output[:16384].decode("utf8","replace").strip(),
                        steps=budget-store.get_fuel(), us=elapsed, status=status)
