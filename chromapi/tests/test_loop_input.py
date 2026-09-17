"""read_and_validate_bedpe: the two shapes a loop list arrives in.

A BEDPE file has no header — that is the format. The reader used to require the header
the UI documents (chrom1 … end2, loopID optional) and rejected a plain BEDPE with
"Missing required BEDPE columns". Both shapes now read to the same seven columns, and
loopID is always Utf8 so exports concatenate cleanly.
"""
import pytest
from fastapi import HTTPException

from services.loop_input import read_and_validate_bedpe

HEADED = "chrom1\tstart1\tend1\tchrom2\tstart2\tend2\tloopID\n" \
         "chr22\t20000000\t20010000\tchr22\t20500000\t20510000\tL1\n" \
         "chr22\t21000000\t21010000\tchr22\t21300000\t21310000\tL2\n"
HEADED_NO_ID = "chrom1\tstart1\tend1\tchrom2\tstart2\tend2\n" \
               "chr22\t20000000\t20010000\tchr22\t20500000\t20510000\n"
BEDPE_6 = "chr22\t20000000\t20010000\tchr22\t20500000\t20510000\n" \
          "chr22\t21000000\t21010000\tchr22\t21300000\t21310000\n"
BEDPE_NAMED = "# a browser comment line\n" \
              "chr22\t20000000\t20010000\tchr22\t20500000\t20510000\tloopA\t.\t+\t-\n" \
              "chr22\t21000000\t21010000\tchr22\t21300000\t21310000\tloopB\t.\t+\t-\n"
COLS = ["loopID", "chrom1", "start1", "end1", "chrom2", "start2", "end2"]


def _write(tmp_path, text):
    p = tmp_path / "loops.bedpe"
    p.write_text(text)
    return p


def test_headed_tsv_with_loopid(tmp_path):
    df = read_and_validate_bedpe(_write(tmp_path, HEADED), chrom="chr22")
    assert df.columns == COLS
    assert df["loopID"].to_list() == ["L1", "L2"]
    assert df["loopID"].dtype.is_(df.schema["chrom1"])  # both Utf8


def test_headed_tsv_without_loopid_gets_a_row_index(tmp_path):
    df = read_and_validate_bedpe(_write(tmp_path, HEADED_NO_ID), chrom="chr22")
    assert df["loopID"].to_list() == ["0"]


def test_headerless_bedpe_six_columns(tmp_path):
    df = read_and_validate_bedpe(_write(tmp_path, BEDPE_6), chrom="chr22")
    assert df.columns == COLS
    assert df["start2"].to_list() == [20500000, 21300000]
    assert df["loopID"].to_list() == ["0", "1"]


def test_headerless_bedpe_name_column_becomes_loopid_and_comments_are_skipped(tmp_path):
    df = read_and_validate_bedpe(_write(tmp_path, BEDPE_NAMED), chrom="chr22")
    assert df["loopID"].to_list() == ["loopA", "loopB"]
    assert df.height == 2


def test_wrong_chromosome_is_a_400(tmp_path):
    with pytest.raises(HTTPException) as exc:
        read_and_validate_bedpe(_write(tmp_path, BEDPE_6), chrom="chr1")
    assert exc.value.status_code == 400


def test_headed_file_missing_an_anchor_column_names_it(tmp_path):
    with pytest.raises(HTTPException) as exc:
        read_and_validate_bedpe(_write(tmp_path, "chrom1\tstart1\tend1\nchr22\t1\t2\n"), chrom="chr22")
    assert "chrom2" in exc.value.detail and "headerless" in exc.value.detail
