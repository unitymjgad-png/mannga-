import threading
from queue import Queue
from typing import Callable


class SerialJobQueue:
    def __init__(self):
        self.queue = Queue()
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def submit(self, callback: Callable) -> None:
        self.queue.put(callback)

    def _worker(self) -> None:
        while True:
            callback = self.queue.get()
            try:
                callback()
            finally:
                self.queue.task_done()
