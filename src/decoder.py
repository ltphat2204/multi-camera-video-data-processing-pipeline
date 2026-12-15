import av


def decode_frames(video):
    """Yield the frames of the first video stream one by one, in presentation order."""
    with av.open(video) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_type = "AUTO"
        yield from container.decode(stream)
