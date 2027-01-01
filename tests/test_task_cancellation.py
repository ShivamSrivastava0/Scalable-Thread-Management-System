import threading
import unittest
from concurrent.futures import CancelledError

import thread_pool


class TaskCancellationTests(unittest.TestCase):
    def setUp(self):
        self.pool = thread_pool.ScalableThreadPool(num_workers=1)
        self.started = threading.Event()
        self.release = threading.Event()
        self.addCleanup(self.pool.shutdown)
        self.addCleanup(self.release.set)

    def block_worker(self):
        self.started.set()
        if not self.release.wait(timeout=5):
            raise TimeoutError("test did not release worker")
        return "finished"

    def queue_behind_blocked_worker(self, fn):
        running_id = self.pool.submit(self.block_worker)
        self.assertTrue(self.started.wait(timeout=2))
        return running_id, self.pool.submit(fn)

    def test_cancelled_queued_task_never_executes(self):
        executed = threading.Event()
        running_id, queued_id = self.queue_behind_blocked_worker(executed.set)
        self.assertTrue(self.pool.cancel_task(queued_id))
        with self.assertRaises(CancelledError):
            self.pool.get_task_result(queued_id, timeout=0.1)
        self.release.set()
        self.assertEqual(self.pool.get_task_result(running_id, timeout=2), "finished")
        # A later task acts as a barrier: the queue has processed the cancelled item.
        self.assertEqual(self.pool.get_task_result(self.pool.submit(lambda: 42), timeout=2), 42)
        self.assertFalse(executed.is_set())
        stats = self.pool.get_pool_stats()
        self.assertEqual(stats["tasks"]["cancelled"], 1)
        self.assertEqual(stats["metrics"]["total_failed"], 0)

    def test_cancel_running_task_is_rejected(self):
        task_id = self.pool.submit(self.block_worker)
        self.assertTrue(self.started.wait(timeout=2))
        self.assertFalse(self.pool.cancel_task(task_id))
        self.release.set()
        self.assertEqual(self.pool.get_task_result(task_id, timeout=2), "finished")
        self.assertFalse(self.pool.cancel_task(task_id))

    def test_shutdown_drain_skips_cancelled_task_and_executes_other_queued_work(self):
        executed = threading.Event()
        running_id, cancelled_id = self.queue_behind_blocked_worker(executed.set)
        survivor_id = self.pool.submit(lambda: "drained")
        self.assertTrue(self.pool.cancel_task(cancelled_id))
        self.pool.shutdown(wait=False)
        self.release.set()
        self.pool.shutdown(wait=True, timeout=2)
        self.assertEqual(self.pool.get_task_result(running_id, timeout=0), "finished")
        self.assertEqual(self.pool.get_task_result(survivor_id, timeout=0), "drained")
        with self.assertRaises(CancelledError):
            self.pool.get_task_result(cancelled_id, timeout=0)
        self.assertFalse(executed.is_set())
        self.assertEqual(self.pool.get_pool_stats()["tasks"]["cancelled"], 1)


def tearDownModule():
    # Importing the dashboard currently starts its own pool.
    if hasattr(thread_pool, "pool"):
        thread_pool.pool.shutdown()


if __name__ == "__main__":
    unittest.main()
