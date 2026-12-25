import logging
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
            except Exception:
                # 1ジョブの失敗でワーカースレッドを殺さない。
                # 失敗の記録はジョブ側（update_job）が行う前提。
                logging.getLogger(__name__).exception("job callback failed")
            finally:
                self.queue.task_done()
