from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]


def test_run_command_is_actions_compatible_and_generates_all_feeds(tmp_path) -> None:
    config_path = tmp_path / "sources.json"
    config_path.write_text(json.dumps({"sources": [], "settings": {"min_request_interval_seconds": 0}}))
    data_path = tmp_path / "entries.json"
    data_path.write_text('{"version":1,"entries":[],"last_fetched":{}}')
    output_dir = tmp_path / "public" / "feeds"
    environment = {**os.environ, "RSS_BASE_URL": "https://reader.example/my-rss"}
    result = subprocess.run(
        [
            sys.executable,
            "main.py",
            "run",
            "--config",
            str(config_path),
            "--data",
            str(data_path),
            "--output",
            str(output_dir),
        ],
        cwd=PROJECT_DIR,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Total execution time:" in result.stdout
    expected = {"all.xml", "youtube.xml", "reddit.xml", "github.xml", "x.xml", "tiktok.xml", "websites.xml"}
    assert {path.name for path in output_dir.glob("*.xml")} == expected
    for path in output_dir.glob("*.xml"):
        assert ET.parse(path).getroot().attrib["version"] == "2.0"


def test_actions_workflow_has_schedule_permissions_concurrency_and_publish_steps() -> None:
    workflow = (PROJECT_DIR / ".github" / "workflows" / "fetch.yml").read_text()
    assert "cron: '7,37 * * * *'" in workflow
    assert "workflow_dispatch:" in workflow
    assert "concurrency:" in workflow
    assert "contents: write" in workflow
    assert "pages: write" in workflow
    assert "id-token: write" in workflow
    assert "actions/upload-pages-artifact@v5" in workflow
    assert "actions/deploy-pages@v5" in workflow
    assert "data/entries.json" in workflow
