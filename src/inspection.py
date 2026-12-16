from src.smoke import probe_video

ENTRIES = (
    "stream=index,codec_name,profile,pix_fmt,width,height,avg_frame_rate,"
    "r_frame_rate,time_base,start_pts,duration,nb_frames,has_b_frames"
    ":format=format_name,duration"
)


def inspect_video(video):
    """Describe the first video stream; None marks what the container does not declare."""
    stream, container = probe_video(video, ENTRIES)
    # Some containers, such as Matroska, declare a duration only for the whole file
    duration = stream.get("duration", container.get("duration"))
    frames = stream.get("nb_frames")
    return {
        "stream_id": stream["index"],
        "container": container["format_name"],
        "codec": stream.get("codec_name"),
        "profile": stream.get("profile"),
        "pixel_format": stream.get("pix_fmt"),
        "width": stream["width"],
        "height": stream["height"],
        "avg_frame_rate": stream["avg_frame_rate"],
        "r_frame_rate": stream["r_frame_rate"],
        "time_base": stream["time_base"],
        "start_pts": stream.get("start_pts"),
        "duration_s": None if duration is None else float(duration),
        "declared_frames": None if frames is None else int(frames),
        # FFprobe gives the reorder depth, which is 0 without B-frames
        "has_b_frames": stream["has_b_frames"] > 0,
    }
