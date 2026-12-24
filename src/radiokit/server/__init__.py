"""Browser interface (``radio ui``), installed with the optional ``ui`` extra.

::

    acquisition thread ──IqBlock──▶ BlockWorker("spectrum") ──rows──▶ Hub ──▶ one ClientChannel
      (Engine: owns the source,       (bounded queue,                          per browser
       applies commands between        own thread)                             (bounded, acked)
       blocks)

* :mod:`~radiokit.server.engine` is the only consumer of the source. It never waits for a
  worker or a browser.
* :mod:`~radiokit.server.workers` runs DSP off the acquisition thread and the event loop.
* :mod:`~radiokit.server.recorder` writes recordings in their own thread;
  :mod:`~radiokit.server.recordings` finds them again.
* :mod:`~radiokit.server.hub` hands results to the asyncio side; slow browsers lose old rows.
* :mod:`~radiokit.server.protocol` defines the WebSocket messages.
* :mod:`~radiokit.server.app` / :mod:`~radiokit.server.security` are the web server.

Only :mod:`~radiokit.server.app` and :mod:`~radiokit.server.runner` need FastAPI/uvicorn.
"""
