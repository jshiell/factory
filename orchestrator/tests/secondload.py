class FailsOnSecondLoad:
    """The first load (the route's own) works; the next, inside service.approve, raises `error`; saves are recorded."""

    def __init__(self, store, error):
        self._store, self._error, self.loads, self.saved = store, error, 0, []

    def load(self, task_id):
        self.loads += 1
        if self.loads > 1:
            raise self._error
        return self._store.load(task_id)

    def save(self, task):
        self.saved.append(task)
        self._store.save(task)

    def update(self, task_id, change):  # plan 77: the actions call update; same load and save path as before
        updated = change(self.load(task_id))
        self.save(updated)
        return updated
