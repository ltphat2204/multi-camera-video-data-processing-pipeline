import math

import cv2
import numpy as np

from src.decoder import decode_frames, timestamp_s

# Pixels; every thumbnail is scaled to fit this box, whatever the video's shape
WIDTH, HEIGHT, LABEL_HEIGHT = 320, 180, 28


class ContactSheet:
    """Collect one labelled thumbnail per second of presentation time."""

    def __init__(self):
        self.cells = []
        self.start_pts = None
        self.next_second = 0

    def add(self, index, frame):
        """Keep a thumbnail of the frame if it is the first to reach the next second."""
        if frame.pts is None:
            if index == 0:
                self.cells.append(draw_cell(frame, f"frame {index}  no PTS"))
            return
        if self.start_pts is None:
            self.start_pts = frame.pts
        elapsed = (frame.pts - self.start_pts) * frame.time_base
        if elapsed >= self.next_second:
            label = f"frame {index}  {timestamp_s(frame):.3f} s"
            self.cells.append(draw_cell(frame, label))
            self.next_second = math.floor(elapsed) + 1

    def encode(self, columns=None):
        """Return the sheet as JPEG bytes, or None if there was no frame."""
        if not self.cells:
            return None
        # Square, because a JPEG side is limited to 65,535 pixels
        columns = columns or math.ceil(math.sqrt(len(self.cells)))
        blank = np.zeros_like(self.cells[0])
        cells = self.cells + [blank] * (-len(self.cells) % columns)
        rows = [np.hstack(cells[i : i + columns]) for i in range(0, len(cells), columns)]
        return cv2.imencode(".jpg", np.vstack(rows))[1].tobytes()


def finding_cells(uri, times, findings):
    """Return cells of the first, middle and last frame of each finding, in order.

    times holds the presentation time of every frame of the video, None if unknown.
    A finding of one or two frames repeats them, so that each finding keeps three cells.
    """
    wanted = {}  # frame index: the (position on the sheet, label) pairs that show it
    for number, found in enumerate(findings):
        start, end = found["start_s"], found["end_s"]
        inside = [
            index
            for index, time in enumerate(times)
            if time is not None and start <= float(time) < end
        ]
        for place, index in enumerate((inside[0], inside[len(inside) // 2], inside[-1])):
            label = f"{found['camera_id']}  {found['type']}  {float(times[index]):.3f} s"
            wanted.setdefault(index, []).append((3 * number + place, label))

    cells = [None] * (3 * len(findings))
    if wanted:
        last = max(wanted)
        for index, frame in enumerate(decode_frames(uri)):
            for place, label in wanted.get(index, []):
                cells[place] = draw_cell(frame, label)
            if index == last:
                break
    return cells


def draw_cell(frame, label):
    scale = min(WIDTH / frame.width, HEIGHT / frame.height)
    width = max(1, round(frame.width * scale))
    height = max(1, round(frame.height * scale))
    cell = np.zeros((HEIGHT + LABEL_HEIGHT, WIDTH, 3), np.uint8)
    left = (WIDTH - width) // 2
    cell[:height, left : left + width] = frame.reformat(
        width, height, "bgr24"
    ).to_ndarray()
    white = (255, 255, 255)
    position = (6, HEIGHT + 20)
    cv2.putText(cell, label, position, cv2.FONT_HERSHEY_SIMPLEX, 0.6, white, 1, cv2.LINE_AA)
    return cell
