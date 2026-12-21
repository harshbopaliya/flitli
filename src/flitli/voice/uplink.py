"""One microphone turn. Only an explicit finish commits audio to the talker."""

import asyncio
import queue
import threading
from concurrent.futures import Future

from .audio import RATE
from .stt import STTError


class Uplink:
    """A bounded bridge from the microphone callback to the session loop.

    No network waits on the sound thread. Cancellation discards queued audio
    and cannot be mistaken for a normal end of speech.
    """

    def __init__(self, receive):
        self._queue = queue.Queue(maxsize=650)  # 32.5 seconds at 50 ms/block
        self._cancelled = threading.Event()
        self._result = Future()
        self._closed = False
        self.sent = 0

        def run():
            try:
                self._result.set_result(receive(self))
            except Exception as exc:
                self._result.set_exception(exc)

        threading.Thread(target=run, daemon=True, name="flitli-audio-uplink").start()

    def push(self, pcm):
        if not self._closed and pcm and not self._result.done():
            try:
                self._queue.put_nowait(pcm)
            except queue.Full:
                self.cancel()

    def cancel(self):
        self._cancelled.set()
        self._close()

    def _close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            self._cancelled.set()

    def finish(self):
        self._close()
        return self._result.result(timeout=65)

    async def __aiter__(self):
        while True:
            try:
                chunk = self._queue.get_nowait()
            except queue.Empty:
                try:
                    chunk = await asyncio.to_thread(self._queue.get, True, 8)
                except queue.Empty:
                    raise STTError("Microphone stream stalled") from None
            if self._cancelled.is_set():
                raise STTError("Microphone stream cancelled")
            if chunk is None:
                return
            self.sent += len(chunk)
            if self.sent > 32 * RATE * 2:
                raise STTError("Microphone turn too long")
            yield chunk
