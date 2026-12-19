import csv
import io
import json

import pytest

from eslams.agents import MockProviderAgent
from eslams.catalogue import model_catalogue_rows
from eslams.cli import main
from eslams.hashing import canonical_json
from eslams.runner import RunConfig, Runner
from eslams.spreadsheet import spreadsheet_cell, spreadsheet_row


@pytest.mark.parametrize("label", ["=2+2", "+2+2", "-2+2", "@example", "\t=2+2", "\r=2+2", " =2+2"])
def test_row_projection_after_cli_publication(tmp_path, label):
    result = Runner().run(
        RunConfig(
            "tic-tac-toe", agent_1=MockProviderAgent(model=label), output_dir=tmp_path / "runs"
        )
    )
    bundle = tmp_path / "bundle"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifact",
                str(result.artifact_path),
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    file = bundle / "provider_model_rows.jsonl"
    original = file.read_bytes()
    row = json.loads(original)
    assert row["model"] == label
    projected = spreadsheet_row(row)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(projected))
    writer.writeheader()
    writer.writerow(projected)
    output.seek(0)
    assert next(csv.DictReader(output))["model"] == "'" + label
    assert row["model"] == label and file.read_bytes() == original
    assert main(["publish", "validate", str(bundle), "--json"]) == 0


def test_registry_model_leading_marker_preserved_in_canonical_export():
    row = next(r for r in model_catalogue_rows() if r["model"].startswith("@cf/"))
    before = canonical_json(row)
    output = spreadsheet_row(row)
    assert output["model"] == "'" + row["model"]
    assert json.loads(output["capability_flags"]) == row["capability_flags"]
    assert canonical_json(row) == before


def test_native_scalars_and_header_collisions():
    assert spreadsheet_cell(-3.5) == -3.5
    assert spreadsheet_cell(None) is None
    assert spreadsheet_cell("regular") == "regular"
    assert spreadsheet_row({"+label": "normal"}) == {"'+label": "normal"}
    with pytest.raises(ValueError, match="collide"):
        spreadsheet_row({"=label": 1, "'=label": 2})
