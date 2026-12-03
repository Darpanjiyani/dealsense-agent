"""Shared helpers."""
import datetime as dt
import pathlib
from zoneinfo import ZoneInfo

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent


def today_local() -> dt.date:
    """Today's date in the owner's timezone (settings.yaml), not the server's UTC clock."""
    tz = yaml.safe_load((ROOT / "config/settings.yaml").read_text()).get("timezone", "America/Los_Angeles")
    return dt.datetime.now(ZoneInfo(tz)).date()
