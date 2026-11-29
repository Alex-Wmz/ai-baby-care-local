from dataclasses import dataclass
import io
import math
import threading
import time

import av
from PIL import Image, ImageDraw


FRESH_SECONDS = 4.0


@dataclass(frozen=True)
class Frame:
    number: int
    arrived: float
    jpeg: bytes


def make_preview(image):
    image.thumbnail((960, 540))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=82)
    return buffer.getvalue()


def demo_image(seconds):
    """Draw an abstract nursery from primitives, with no actual child or camera."""
    image = Image.new("RGB", (960, 540), "#f4e9dc")
    art = ImageDraw.Draw(image)
    art.rectangle((0, 385, 960, 540), fill="#dbbea7")
    art.rounded_rectangle((75, 70, 295, 280), 22, fill="#fff9ee")
    art.rounded_rectangle((94, 89, 276, 261), 14, fill="#c5d6d2")
    art.line((185, 89, 185, 261), fill="#fff9ee", width=9)
    art.line((94, 175, 276, 175), fill="#fff9ee", width=9)
    art.ellipse((108, 101, 162, 155), fill="#f5ce87")
    art.rounded_rectangle((395, 110, 784, 428), 56, fill="#977762")
    art.rounded_rectangle((414, 129, 765, 409), 46, fill="#e2c7ad")
    art.rounded_rectangle((436, 148, 743, 388), 37, fill="#fcf7ec")
    art.rounded_rectangle((459, 165, 719, 369), 32, fill="#bad1bd")
    for y in range(185, 367, 25):
        art.line((475, y, 704, y), fill="#dae8d6", width=3)
    for x, y, offset in ((558, 206, 0), (615, 187, 1), (653, 211, 2)):
        delta = round(math.sin(seconds + offset) * 5)
        art.line((x, 151, x + delta, y), fill="#988372", width=2)
        art.ellipse((x + delta - 10, y - 10, x + delta + 10, y + 10), fill="#e9af73")
    art.ellipse((160, 319, 203, 389), fill="#8b9e7d")
    art.polygon(((146, 382), (216, 382), (204, 430), (159, 430)), fill="#b17d5b")
    return image


class Camera:
    def __init__(self, url):
        self.url = url
        self.last = None
        self.number = 0
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        # FFmpeg diagnostics can include the source URL. Keep only application status.
        av.logging.set_level(av.logging.PANIC)
        self.thread = threading.Thread(target=self.run, name="carewatch-camera", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=8)

    def publish(self, image, arrived):
        self.number += 1
        self.last = Frame(self.number, arrived, make_preview(image))

    def fresh(self):
        frame = self.last
        if frame is not None and time.monotonic() - frame.arrived <= FRESH_SECONDS:
            return frame
        return None

    def run(self):
        if not self.url:
            while not self.stop.is_set():
                now = time.monotonic()
                self.publish(demo_image(now), now)
                self.stop.wait(0.25)
            return
        while not self.stop.is_set():
            try:
                self.read_rtsp()
            except (av.error.FFmpegError, OSError, ValueError, IndexError):
                pass
            finally:
                self.last = None
            self.stop.wait(2.0)

    def read_rtsp(self):
        with av.open(self.url, format="rtsp", options={"rtsp_transport": "tcp"},
                     timeout=(4.0, 4.0)) as source:
            if not source.streams.video:
                return
            next_frame = 0.0
            for frame in source.decode(video=0):
                if self.stop.is_set():
                    return
                now = time.monotonic()
                if now >= next_frame:
                    if frame.width * frame.height > 12_000_000:
                        return
                    self.publish(frame.to_image(), now)
                    next_frame = now + 0.22
