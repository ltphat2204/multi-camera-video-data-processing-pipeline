import av


def decode_frames(video, threaded=True):
    """Yield the frames of the first video stream one by one, in presentation order."""
    with av.open(video) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_type = "AUTO" if threaded else "NONE"
        yield from container.decode(stream)


def timestamp_s(frame):
    """Return the presentation time of a frame in seconds, or None without a PTS."""
    return None if frame.pts is None else float(frame.pts * frame.time_base)
