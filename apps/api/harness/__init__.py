"""The Fiberarticle agent: one chat that decides its own steps.

    router  ->  runner  ->  engine  ->  model
                              |
                              +->  tools (search, read, research, write, ...)

store.py    what is kept in the database, and in what order
engine.py   the loop: ask the model, run its tools, repeat until it answers
context.py  what the model gets to see, and shortening it when it grows long
runner.py   keeps turns alive after the browser is gone or the API restarts
tools/      what it can do. Each tool says what it changes
skills/     how to do one kind of work well, loaded only when needed

Every step is saved before the next one begins, so a turn can always be picked
up from the database. Nothing important lives only in memory.
"""
