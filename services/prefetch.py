
"""Cache temporário com um download por vez e prioridade da fila."""

import asyncio
from tempfile import TemporaryDirectory


class PrefetchCache:

    def __init__(self, downloader):

        self.downloader = downloader
        self.wanted = {}
        self.ready = {}
        self.failed = {}

        self.active = None
        self.download = None

        self.wake = asyncio.Event()
        self.changed = asyncio.Event()

        self.worker = asyncio.create_task(self._run())

    def update(self, tracks):

        # Identifica os objetos, não apenas os títulos.
        self.wanted = {
            id(track): track for track in tracks
        }

        for key in list(self.ready):

            if key not in self.wanted:

                directory, _ = self.ready.pop(key)
                directory.cleanup()

        for key in list(self.failed):

            if key not in self.wanted:
                del self.failed[key]

        if (
            self.active not in self.wanted
            and self.download is not None
        ):

            if (
                not self.download.done()
                and not self.download.cancelling()
            ):
                self.download.cancel()

        self.wake.set()
        self.changed.set()

    async def get(self, track):

        key = id(track)

        while True:

            if key not in self.wanted:
                raise RuntimeError(
                    'Faixa removida do cache.'
                )

            if key in self.ready:
                return self.ready[key][1]

            if key in self.failed:
                raise RuntimeError(self.failed[key])

            self.changed.clear()
            await self.changed.wait()

    async def _run(self):

        while True:

            key = next(
                (
                    key for key in self.wanted
                    if key not in self.ready
                    and key not in self.failed
                ),
                None
            )

            if key is None:

                self.wake.clear()
                await self.wake.wait()

                continue

            track = self.wanted[key]
            directory = None

            self.active = key

            try:

                directory = TemporaryDirectory(
                    prefix='music_bot_',
                    ignore_cleanup_errors=True
                )

                self.download = asyncio.create_task(
                    self.downloader(
                        track,
                        directory.name
                    )
                )

                path = await asyncio.shield(
                    self.download
                )

                if key in self.wanted:

                    self.ready[key] = (
                        directory,
                        path
                    )

                    directory = None

            except asyncio.CancelledError:

                # Cancelar uma faixa não encerra
                # necessariamente o worker inteiro.

                if asyncio.current_task().cancelling():

                    if self.download is not None:

                        if (
                            not self.download.done()
                            and not self.download.cancelling()
                        ):
                            self.download.cancel()

                        await asyncio.gather(
                            self.download,
                            return_exceptions=True
                        )

                    raise

            except Exception as error:

                if key in self.wanted:

                    self.failed[key] = (
                        f'{type(error).__name__}: {error}'
                    )

            finally:

                if directory is not None:
                    directory.cleanup()

                self.active = None
                self.download = None

                self.changed.set()

    async def close(self):

        self.worker.cancel()

        try:

            await asyncio.gather(
                self.worker,
                return_exceptions=True
            )

        finally:

            for directory, _ in self.ready.values():
                directory.cleanup()

            self.ready.clear()
            self.failed.clear()
            self.wanted.clear()
