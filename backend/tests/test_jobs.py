import threading

from backend.app.jobs import SerialJobQueue


def test_failed_job_does_not_kill_worker():
    queue = SerialJobQueue()
    done = threading.Event()

    def boom():
        raise RuntimeError("boom")

    queue.submit(boom)
    queue.submit(done.set)
    assert done.wait(timeout=5)


def test_jobs_run_in_order():
    queue = SerialJobQueue()
    order = []
    done = threading.Event()

    def make(n):
        def run():
            order.append(n)
            if n == 3:
                done.set()
        return run

    for n in (1, 2, 3):
        queue.submit(make(n))
    assert done.wait(timeout=5)
    assert order == [1, 2, 3]
