"""Smooth dispatch without moving the whole schedule after a late wake-up."""


class Pacer:
    """Track planned starts. Actual 60-second quotas are enforced separately."""

    def __init__(self):
        self.last = None
        self.rpm = None
        self.due = None

    def record(self, started, rpm):
        interval = 60 / rpm
        # Only compensate for short delays. A quiet queue cannot bank minutes
        # of credit, and a rate change starts a new schedule.
        if self.last is None or self.rpm != rpm or started - self.last > interval + 2:
            planned = started
        else:
            planned = min(started, max(self.due, started - min(1.0, 8 * interval)))
        self.last = started
        self.rpm = rpm
        self.due = planned + interval

    def ready_at(self, last, rpm):
        interval = 60 / rpm
        if self.rpm != rpm or self.last != last:
            # A restored window has real timestamps but no prior schedule.
            return last + interval
        # Even a very late event loop may catch up at most at double speed.
        return max(self.due, last + interval / 2)
