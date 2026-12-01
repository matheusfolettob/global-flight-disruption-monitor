"""The jobs the worker runs, each on its own clock (decisions B19-B21):

    listing   every 30 min   FR24: the airline's flights first seen since the last listing
    snapshot  every 15 min   Wingbits: one look at the network, clues -> watch list
    watch     every 2 min    Wingbits: the watched flights only; detection and confirmation
    closure   once a day     the previous UTC day, settled by chaining each aircraft's flights

Each job is a function ``run(ctx, session, run, now, errors) -> stats`` that reads and writes
through ``app.storage.repo`` and calls the sources through ``ctx.sources``.
"""
