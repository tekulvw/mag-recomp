"""The update window's real worker/cancellation state, without a desktop window."""
import threading
import time
import unittest

from mag_installer.update_window import UpdateProgress


class UpdateWindowTests(unittest.TestCase):
    def wait(self, model):
        deadline = time.monotonic() + 3
        while model.busy and time.monotonic() < deadline:
            model.poll()
            time.sleep(.005)
        model.poll()
        self.assertFalse(model.busy)

    def test_cancel_keeps_window_owned_until_worker_stops_then_allows_retry(self):
        entered = threading.Event()
        def run(token, events):
            events({'event': 'stage-start', 'message': 'Building the update'})
            entered.set()
            while True:
                token.check()
                time.sleep(.005)
        model = UpdateProgress(run)
        model.start()
        self.assertTrue(entered.wait(2))
        model.cancel()
        with self.assertRaises(RuntimeError): model.start()
        self.wait(model)
        self.assertEqual(model.state, 'cancelled')
        self.assertIn('cancel', model.message.lower())
        model.runner = lambda token, events: events({'event': 'update-relaunched', 'message': 'MAG restarted'})
        model.start()
        self.wait(model)
        self.assertEqual(model.state, 'complete')

    def test_failure_is_visible_and_progress_is_bounded(self):
        def run(token, events):
            for i in range(200): events({'event': 'progress', 'message': str(i)})
            raise ValueError('Synthetic build failure; previous MAG is unchanged')
        model = UpdateProgress(run)
        model.start()
        self.wait(model)
        self.assertEqual(model.state, 'failed')
        self.assertIn('previous MAG is unchanged', model.message)
        self.assertLessEqual(len(model.details), 100)
