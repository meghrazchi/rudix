"""Evaluation run engine v2 (1.8.0, R18-02), behind the flag ``evaluation_run_engine_v2``.

One run is a plan, a number of batched work deliveries, and a finalize step:

- ``selection``: which engine a run uses (recorded on the run, so a run in flight never
  changes engine when the flag flips).
- ``plan``: pins the dataset version, creates the run items (idempotent).
- ``item``: executes one item with retries; the question code itself is unchanged.
- ``work``: claims pending items atomically in batches, stops on cancel, budget, error rate or
  the time budget; the evaluation index of a target is cleaned up whatever happens.
- ``finalize``: aggregates and moves the run to its terminal status exactly once.
- ``recovery``: the periodic stuck-run task.
- ``entry``: what the Celery task ``evaluations.run`` calls.

Collaborators (session factory, repositories) are read through the ``evaluation_tasks``
facade at call time, like the rest of the evaluation worker.
"""
