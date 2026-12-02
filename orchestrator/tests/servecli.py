from factory.cli import ServerContext
from factory.process_registry import ReapResult
from factory.settings import GlobalSettings
from test_server_repos import make_ctx


def make_server(tmp_path, names=("a",), skipped=None, later=None, **settings) -> ServerContext:
    """A `serve` context over repos under `<tmp>/home` that records what it would serve instead of listening.

    `later` (a tuple of names, possibly empty) gives it a `rescan_repos` that finds those repos once they are not in
    the `skip` it is given and a skip reason `rescan_skipped`; each call's `skip` is kept in `rescan_calls`."""
    home = tmp_path / "home"
    contexts = {name: make_ctx(home, name) for name in names}
    for context in contexts.values():
        context.reap = lambda records: ReapResult([], [])
    server = ServerContext(GlobalSettings(home=home, **settings), load_repos=lambda: (dict(contexts), dict(skipped or {})))
    server.contexts = contexts
    server.served = []
    server.serve = lambda app, host, port: server.served.append((app, host, port))
    if later is not None:
        late = {name: make_ctx(home, name) for name in later}
        for context in late.values():
            context.reaped = []
            context.reap = lambda records, context=context: context.reaped.append(records) or ReapResult([], [])
        server.late, server.rescan_calls, server.rescan_skipped = late, [], {}

        def rescan_repos(skip):
            server.rescan_calls.append(skip)
            return {name: context for name, context in late.items() if name not in skip}, dict(server.rescan_skipped)

        server.rescan_repos = rescan_repos
    return server
