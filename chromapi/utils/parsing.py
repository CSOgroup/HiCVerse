"""
Helper functions for parsing and normalizing query parameters.
"""
from typing import Union, List

def parse_int(value: Union[int, float, str]) -> int:
    """
    Accepts:
    - 9000000
    - "9000000"
    - "9e+06"
    - 9e6
    """
    return int(float(value))


def parse_samples(value: Union[str, List[str]]) -> str:
    """
    Accepts:
    - "SCA1,SCA2,SCA3"
    - ["SCA1", "SCA2", "SCA3"]
    - "SCA1"
    Returns:
    - "SCA1,SCA2,SCA3"
    """
    if value is None:
        return ""

    if isinstance(value, list):
        return ",".join(value)

    # already string
    return value.strip()


def normalize_region_params(
    start: Union[int, float, str],
    end: Union[int, float, str],
    samples: Union[str, List[str]],
):
    """
    One-stop normalization for region queries.
    """
    return {
        "start": parse_int(start),
        "end": parse_int(end),
        "samples": parse_samples(samples),
    }
