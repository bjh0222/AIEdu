"""Reader Markdown export tests. All data lives in the isolated pytest database."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import pytest

from app.db import SessionLocal
from app.models import LearningGoal, Tutorial, TutorialVersion
from app.v2.contracts import digest, sha
from app.v2.runtime import dump
from app.v2.storage import BlobStore


GITHUB_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = GITHUB_ROOT / "scripts" / "export_reader_markdown.py"
sys.dont_write_bytecode = True
_SPEC = importlib.util.spec_from_file_location("aiedu_reader_export_script", SCRIPT_PATH)
assert _SPEC and _SPEC.loader
exporter = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = exporter
_SPEC.loader.exec_module(exporter)


PNG_BYTES = b"\x89PNG\r\n\x1a\nreader-export-fixture"


@pytest.fixture()
def db_path(client):
    url = os.environ["DATABASE_URL"]
    assert url.startswith("sqlite:///")
    path = Path(url.removeprefix("sqlite:///"))
    assert path.name.startswith("test_aiedu")
    return path


def _seed_book(
    *,
    title: str,
    versions: list[dict],
    task_id: str | None = None,
    artifact_id: str | None = None,
    delivery_status: str = "draft",
):
    task_id = task_id or uuid4().hex
    artifact_id = artifact_id or uuid4().hex
    quality = {
        "quality_profile": {"id": "correctness_only.v1"},
        "quality_status": "not_run",
        "calibration_status": "not_calibrated",
    }
    stored = []
    for spec in versions:
        units = []
        for order, unit_spec in enumerate(spec["units"], 1):
            body = unit_spec["body"]
            blob_hash = BlobStore().put(body.encode("utf-8"))
            units.append(
                {
                    "unit_id": unit_spec.get("unit_id") or f"unit-{order}",
                    "title": unit_spec.get("title") or f"单元 {order}",
                    "artifact_role": unit_spec.get("artifact_role", "tutorial"),
                    "display_order": order,
                    "blob_hash": blob_hash,
                    "content_hash": sha(body),
                    "assets": unit_spec.get("assets", []),
                }
            )
        content = {
            "schema_version": "aiedu.task-run.v2",
            "artifacts": ["tutorial"],
            "units": units,
        }
        stored.append(
            {
                "id": spec.get("version_id") or uuid4().hex,
                "version": spec["version"],
                "content": content,
                "quality": spec.get("quality", quality),
            }
        )
    with SessionLocal() as db:
        db.add(LearningGoal(id=task_id, title=title, domain_key="general"))
        db.add(
            Tutorial(
                id=artifact_id,
                goal_id=task_id,
                title=title,
                current_version_id=stored[-1]["id"],
                delivery_status=delivery_status,
            )
        )
        for item in stored:
            db.add(
                TutorialVersion(
                    id=item["id"],
                    tutorial_id=artifact_id,
                    version=item["version"],
                    content_json=dump(item["content"]),
                    content_hash=digest(item["content"]),
                    quality_report=dump(item["quality"]),
                    quality_hash=digest(item["quality"]),
                    schema_version="aiedu.task-run.v2",
                    model_provider="demo",
                    operation_id=f"reader-export-{item['id']}",
                )
            )
        db.commit()
    return task_id, artifact_id, stored[-1]["id"], [item["id"] for item in stored]

def test_single_version_export_uses_real_materialize_and_preserves_markdown(
    client, db_path, tmp_path, monkeypatch
):
    body = """## 第一章

正文与公式 $x^2+1$。

### 小节

| 列 | 值 |
| --- | --- |
| A | 1 |

```python
print("代码")
## 代码里不是标题
```

```mermaid
graph TD
A-->B
```
"""
    _, artifact_id, version_id, _ = _seed_book(
        title="演示教程",
        versions=[{"version": 1, "units": [{"title": "第一章", "body": body}]}],
    )
    from app.v2 import runtime

    real_materialize = runtime.materialize
    calls = {"count": 0}

    def observed(version):
        calls["count"] += 1
        return real_materialize(version)

    monkeypatch.setattr(runtime, "materialize", observed)
    output = tmp_path / "out"
    summary = exporter.export_reader_markdown(
        db_path=db_path, output=output, artifact_id=artifact_id
    )
    assert calls["count"] == 1
    assert summary["book_count"] == 1
    markdown_path = output / "演示教程.md"
    text = markdown_path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert 'schema: "aiedu.reader.markdown.v1"' in text
    assert f'artifact_id: "{artifact_id}"' in text
    assert f'version_id: "{version_id}"' in text
    assert "version: 1" in text
    assert 'quality_scope: "correctness_only.v1"' in text
    assert 'delivery_status: "draft"' in text
    assert "history: false" in text
    assert "# 演示教程" in text
    assert "## 第一章" in text
    assert "### 小节" in text
    assert "| 列 | 值 |" in text
    assert "$x^2+1$" in text
    assert "```mermaid" in text and "graph TD" in text
    assert "## 代码里不是标题" in text
    assert "source_content_hash:" in text
    front, separator, body = text.partition("\n---\n")
    assert separator
    declared_line = next(line for line in front.splitlines() if line.strip().startswith("content_hash:"))
    declared_hash = json.loads(declared_line.split(":", 1)[1].strip())
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() == declared_hash
    assert not list(output.glob(".*.staging-*"))


def test_local_image_is_copied_and_rewritten(client, db_path, tmp_path):
    image_hash = BlobStore().put(PNG_BYTES)
    body = "## 图示\n\n![示意图](images/diagram.png)\n"
    _, artifact_id, _, _ = _seed_book(
        title="含图教程",
        versions=[
            {
                "version": 1,
                "units": [
                    {
                        "title": "图示",
                        "body": body,
                        "assets": [
                            {
                                "original_ref": "images/diagram.png",
                                "resolved_path": "images/diagram.png",
                                "blob_hash": image_hash,
                                "status": "present",
                            }
                        ],
                    }
                ],
            }
        ],
    )
    output = tmp_path / "with-image"
    summary = exporter.export_reader_markdown(
        db_path=db_path, output=output, artifact_id=artifact_id
    )
    markdown = (output / "含图教程.md").read_text(encoding="utf-8")
    relative_asset = f"含图教程.assets/{image_hash[:16]}.png"
    assert f"![示意图]({relative_asset})" in markdown
    assert summary["asset_count"] == 1
    assert (output / relative_asset).read_bytes() == PNG_BYTES


def test_reference_style_image_is_copied_and_rewritten(client, db_path, tmp_path):
    image_hash = BlobStore().put(PNG_BYTES)
    body = "## 图示\n\n![示意图][diagram]\n\n[diagram]: images/diagram.png\n"
    _, artifact_id, _, _ = _seed_book(
        title="引用图教程",
        versions=[
            {
                "version": 1,
                "units": [
                    {
                        "title": "图示",
                        "body": body,
                        "assets": [
                            {
                                "original_ref": "images/diagram.png",
                                "resolved_path": "images/diagram.png",
                                "blob_hash": image_hash,
                                "status": "present",
                            }
                        ],
                    }
                ],
            }
        ],
    )
    output = tmp_path / "reference-image"
    summary = exporter.export_reader_markdown(
        db_path=db_path, output=output, artifact_id=artifact_id
    )
    markdown = (output / "引用图教程.md").read_text(encoding="utf-8")
    relative_asset = f"引用图教程.assets/{image_hash[:16]}.png"
    assert "![示意图][diagram]" in markdown
    assert f"[diagram]: {relative_asset}" in markdown
    assert summary["asset_count"] == 1
    assert (output / relative_asset).read_bytes() == PNG_BYTES


def test_missing_image_warns_and_keeps_readable_placeholder(client, db_path, tmp_path):
    body = "## 缺图\n\n![缺少的图](images/missing.png)\n"
    _, artifact_id, _, _ = _seed_book(
        title="缺图教程",
        versions=[
            {
                "version": 1,
                "units": [
                    {
                        "title": "缺图",
                        "body": body,
                        "assets": [
                            {
                                "original_ref": "images/missing.png",
                                "resolved_path": "images/missing.png",
                                "blob_hash": None,
                                "status": "missing",
                            }
                        ],
                    }
                ],
            }
        ],
    )
    output = tmp_path / "missing"
    summary = exporter.export_reader_markdown(
        db_path=db_path, output=output, artifact_id=artifact_id
    )
    markdown = (output / "缺图教程.md").read_text(encoding="utf-8")
    assert "> 图片缺失：缺少的图" in markdown
    assert summary["warning_count"] == 1
    assert summary["warnings"][0]["code"] == "MISSING_ASSET"
    assert not (output / "缺图教程.assets").exists()


@pytest.mark.parametrize(
    ("reference", "expected_code"),
    [
        ("https://example.com/image.png", "REMOTE_IMAGE_FORBIDDEN"),
        ("/absolute/image.png", "UNSAFE_IMAGE_REFERENCE"),
        ("../outside.png", "UNSAFE_IMAGE_REFERENCE"),
        (r"C:\outside.png", "UNSAFE_IMAGE_REFERENCE"),
    ],
)
def test_unsafe_image_references_are_rejected(
    client, db_path, tmp_path, reference, expected_code
):
    body = f"## 安全\n\n![拒绝]({reference})\n"
    _, artifact_id, _, _ = _seed_book(
        title="安全教程",
        versions=[{"version": 1, "units": [{"title": "安全", "body": body}]}],
    )
    output = tmp_path / "unsafe"
    with pytest.raises(exporter.ReaderExportError) as exc:
        exporter.export_reader_markdown(
            db_path=db_path, output=output, artifact_id=artifact_id
        )
    assert exc.value.code == expected_code
    assert not output.exists()

def test_historical_version_requires_flag_and_is_explicitly_marked(
    client, db_path, tmp_path
):
    _, artifact_id, _, version_ids = _seed_book(
        title="历史教程",
        versions=[
            {"version": 1, "units": [{"title": "旧章", "body": "## 旧章\n\n旧版正文。"}]},
            {"version": 2, "units": [{"title": "新章", "body": "## 新章\n\n当前正文。"}]},
        ],
    )
    output = tmp_path / "history"
    with pytest.raises(exporter.ReaderExportError) as exc:
        exporter.export_reader_markdown(
            db_path=db_path,
            output=output,
            artifact_id=artifact_id,
            version=version_ids[0],
        )
    assert exc.value.code == "HISTORICAL_VERSION_REQUIRES_INCLUDE_HISTORY"
    assert not output.exists()
    summary = exporter.export_reader_markdown(
        db_path=db_path,
        output=output,
        artifact_id=artifact_id,
        version=version_ids[0],
        include_history=True,
    )
    historical = output / "历史教程-v1（历史版本）.md"
    assert historical.is_file()
    text = historical.read_text(encoding="utf-8")
    assert "history: true" in text
    assert 'version_label: "历史版本"' in text
    assert "# 历史教程" in text
    assert "旧版正文。" in text
    assert summary["books"][0]["history"] is True


def test_failed_install_restores_existing_output(
    client, db_path, tmp_path, monkeypatch
):
    _, artifact_id, _, _ = _seed_book(
        title="回滚教程",
        versions=[{"version": 1, "units": [{"title": "章", "body": "正文。"}]}],
    )
    output = tmp_path / "rollback"
    output.mkdir()
    (output / "keep.txt").write_bytes(b"old-output")
    real_replace = exporter.os.replace

    def fail_new_tree(src, dst):
        source = Path(src)
        destination = Path(dst)
        if source.name.startswith(f".{output.name}.staging-") and destination == output.resolve():
            raise OSError("injected install failure")
        return real_replace(src, dst)

    monkeypatch.setattr(exporter.os, "replace", fail_new_tree)
    with pytest.raises(OSError, match="injected install failure"):
        exporter.export_reader_markdown(
            db_path=db_path, output=output, artifact_id=artifact_id
        )
    assert (output / "keep.txt").read_bytes() == b"old-output"
    assert not (output / "回滚教程.md").exists()
    assert not list(tmp_path.glob(".rollback.staging-*"))
    assert not list(tmp_path.glob(".rollback.backup-*"))


def test_write_failure_leaves_no_output_or_staging_tree(
    client, db_path, tmp_path, monkeypatch
):
    _, artifact_id, _, _ = _seed_book(
        title="半成品教程",
        versions=[{"version": 1, "units": [{"title": "章", "body": "正文。"}]}],
    )
    output = tmp_path / "atomic"

    def fail_write(staging, books):
        raise OSError("injected disk failure")

    monkeypatch.setattr(exporter, "_write_staging", fail_write)
    with pytest.raises(OSError, match="injected disk failure"):
        exporter.export_reader_markdown(
            db_path=db_path, output=output, artifact_id=artifact_id
        )
    assert not output.exists()
    assert not list(tmp_path.glob(".atomic.staging-*"))
    assert not list(tmp_path.glob(".atomic.backup-*"))


def test_asset_hash_mismatch_is_fatal(client, db_path, tmp_path):
    wrong_hash = "b" * 64
    store = BlobStore()
    path = store.path(wrong_hash)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not-the-hashed-bytes")
    body = "## 图\n\n![损坏](images/broken.png)\n"
    _, artifact_id, _, _ = _seed_book(
        title="损坏资源",
        versions=[
            {
                "version": 1,
                "units": [
                    {
                        "title": "图",
                        "body": body,
                        "assets": [
                            {
                                "original_ref": "images/broken.png",
                                "resolved_path": "images/broken.png",
                                "blob_hash": wrong_hash,
                                "status": "present",
                            }
                        ],
                    }
                ],
            }
        ],
    )
    output = tmp_path / "corrupt"
    with pytest.raises(exporter.ReaderExportError) as exc:
        exporter.export_reader_markdown(
            db_path=db_path, output=output, artifact_id=artifact_id
        )
    assert exc.value.code == "BLOB_CORRUPTED"
    assert not output.exists()


def test_library_export_creates_one_first_level_directory_per_book(
    client, db_path, tmp_path
):
    _seed_book(
        title="书甲",
        versions=[{"version": 1, "units": [{"title": "甲章", "body": "甲正文。"}]}],
    )
    _seed_book(
        title="书乙",
        versions=[{"version": 1, "units": [{"title": "乙章", "body": "乙正文。"}]}],
    )
    output = tmp_path / "library"
    summary = exporter.export_reader_markdown(db_path=db_path, output=output)
    assert summary["book_count"] == 2
    first_level = sorted(path.name for path in output.iterdir() if path.is_dir())
    assert first_level == ["书乙", "书甲"]
    assert (output / "书甲" / "书甲.md").is_file()
    assert (output / "书乙" / "书乙.md").is_file()


def test_no_safe_source_fails_explicitly(tmp_path):
    with pytest.raises(exporter.ReaderExportError) as exc:
        exporter.export_reader_markdown(output=tmp_path / "nothing")
    assert exc.value.code == "SOURCE_REQUIRED"
    assert not (tmp_path / "nothing").exists()



def test_cli_dry_run_json_summary(client, db_path, tmp_path, capsys):
    _, artifact_id, _, _ = _seed_book(
        title="预检教程",
        versions=[{"version": 1, "units": [{"title": "章", "body": "正文。"}]}],
    )
    output = tmp_path / "dry-run"
    code = exporter.main(
        [
            "--db",
            str(db_path),
            "--output",
            str(output),
            "--artifact",
            artifact_id,
            "--dry-run",
            "--json",
        ]
    )
    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is True
    assert summary["dry_run"] is True
    assert summary["book_count"] == 1
    assert summary["books"][0]["markdown"] == "预检教程.md"
    assert not output.exists()
