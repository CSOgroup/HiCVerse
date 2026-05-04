from typing import Union, List, Literal
from fastapi import APIRouter, HTTPException, Query

from utils.parsing import normalize_region_params
from services.service_region import query_region_contacts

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

# @router.get("/region")
# def region_query(
#     chrom: str,
#     start: int,
#     end: int,
#     samples: str,
#     resolution: Literal["10kbp", "50kbp", "100kbp"] = "10kbp",
#     format: Literal["long", "wide"] = "long",
# ):
#     try:
#         # Call the service function with the parsed parameters
#         result = query_region_contacts(
#             chrom=chrom,
#             start=start,
#             end=end,
#             samples=samples,
#             resolution=resolution,
#             format=format,
#         )

#         # Check if the result is empty
#         if result.is_empty():
#             raise HTTPException(status_code=404, detail="No data found for the given query.")

#         # Return the result as a list of dictionaries (JSON format)
#         return result.to_dicts()

#     except Exception as e:
#         # Catch any errors and return a useful error message
#         raise HTTPException(status_code=500, detail=f"An error occurred: {str(e)}")
