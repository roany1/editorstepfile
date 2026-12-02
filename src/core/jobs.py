"""Background job runner (process based, cancellable) with a Qt adapter.

``JobRunner.submit(fn, *args)`` runs a function from
:mod:`tcad.core.worker_tasks` in a ``spawn`` process pool and returns a
:class:`concurrent.futures.Future`. ``cancel_all()`` terminates the worker
processes, so even a long OCCT call can be interrupted; the model is not
touched until the result is applied on the GUI thread inside a history
transaction.
"""

from __future__ import annotations

import concurrent.futures as cf
import multiprocessing as mp
import shutil

from tcad.core import worker_tasks

import tcad_bootstrap


class JobRunner:
    def __init__(self, max_workers: int | None = None) -> None:
        self.max_workers = max_workers or max(1, min(4, (mp.cpu_count() or 2) - 1))
        self._pool: cf.ProcessPoolExecutor | None = None
        self._workdirs: list[str] = []

    def _ensure_pool(self) -> cf.ProcessPoolExecutor:
        if self._pool is None:
            self._pool = cf.ProcessPoolExecutor(max_workers=self.max_workers, mp_context=mp.get_context("spawn"),
                                                initializer=tcad_bootstrap.worker_init)
        return self._pool

    def workdir(self) -> str:
        d = worker_tasks.new_workdir()
        self._workdirs.append(d)
        return d

    def submit(self, fn, *args, **kwargs) -> cf.Future:
        return self._ensure_pool().submit(fn, *args, **kwargs)

    def cancel_all(self) -> None:
        pool = self._pool
        self._pool = None
        if pool is None:
            return
        procs = list(getattr(pool, "_processes", {}).values())
        pool.shutdown(wait=False, cancel_futures=True)
        for p in procs:
            if p.is_alive():
                p.terminate()

    def shutdown(self) -> None:
        self.cancel_all()
        for d in self._workdirs:
            shutil.rmtree(d, ignore_errors=True)
        self._workdirs.clear()
