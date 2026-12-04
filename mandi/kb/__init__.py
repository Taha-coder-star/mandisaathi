"""Crop knowledge base (onion Q&A agent, D-088)."""
import os


def crop_qa() -> bool:
    """The CROP_QA flag (.env, default 0), read at call time: anything but exactly "1" is off (demo_reset greps '^CROP_QA=1')."""
    return os.environ.get("CROP_QA", "").strip() == "1"
