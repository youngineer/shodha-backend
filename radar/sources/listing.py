"""What an adapter's fetch() returns."""


class Listing(tuple):
    """(jobs, complete), plus what the site said about itself.

    reported: the total the site states, or None when it states none.
    recent_only: only the newest postings were read, so a job missing from the list says nothing.
    partial: the reading was cut short. The jobs are real, but the check does not count as a successful one.
    done: called with the ids that still need a description, once the jobs are saved.
    """

    def __new__(cls, jobs, complete, reported=None, recent_only=False, note="", partial=False, done=None):
        self = super().__new__(cls, (jobs, complete))
        self.reported, self.recent_only, self.note, self.partial, self.done = reported, recent_only, note, partial, done
        return self


def too_few(got, reported):
    """Whether a list is short by more than the few jobs that can close while it is being read."""
    return bool(reported) and reported - got > max(2, reported // 100)
