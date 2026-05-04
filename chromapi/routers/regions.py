from typing import Union, List, Literal
from fastapi import APIRouter, HTTPException, Query

from utils.parsing import normalize_region_params
from services.region import query_region_contacts

router = APIRouter()

@router.get("/region")
def region_query(
    chrom: str,
    start: Union[int, float, str],
    end: Union[int, float, str],
    samples: Union[str, List[str]] = Query(...),
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "10kbp",
    format: Literal["long", "wide"] = "long",
):
    try:
        # --- normalize everything here ---
        params = normalize_region_params(start, end, samples)

        result = query_region_contacts(
            chrom=chrom,
            start=params["start"],
            end=params["end"],
            samples=params["samples"],
            resolution=resolution,
            format=format,
        )

        if result.is_empty():
            raise HTTPException(
                status_code=404,
                detail="No data found for the given query."
            )

        return result.to_dicts()

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Internal error: {str(e)}"
        )
