import json
import os
import struct
import tempfile
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import asyncpg
import cv2
import numpy as np
import pytest

from worker.avatar.vrm import (
    BlenderVrmBuilder,
    DeterministicStubVrmBuilder,
    PhotoToUvProjector,
    create_vrm_builder,
)
from worker.avatar.vrm.build_base_template import EXPRESSION_SHAPE_KEYS, REQUIRED_HUMANOID_BONES
from worker.core.clients import WorkerClients
from worker.jobs.avatar import AvatarReconstructHandler
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


def test_no_non_commercial_face_or_gpl_dependencies() -> None:
    worker_root = Path(__file__).resolve().parent.parent
    pyproject_text = (worker_root / "pyproject.toml").read_text(encoding="utf-8").lower()
    for forbidden in ("insightface", "buffalo_l", "deca", "emoca", "smirk", "mpfb"):
        assert forbidden not in pyproject_text, f"Forbidden package {forbidden} in pyproject.toml"

    for py_file in (worker_root / "worker").rglob("*.py"):
        content = py_file.read_text(encoding="utf-8").lower()
        for forbidden in ("import insightface", "from insightface", "import deca", "import emoca", "import smirk"):
            assert forbidden not in content, f"Forbidden import {forbidden} in {py_file}"


def test_photo_to_uv_and_stub_vrm_builder_produce_valid_vrm1(tmp_path: Path) -> None:
    # Synthetic 512x512 portrait with warm skin center
    img = np.full((512, 512, 3), 165, dtype=np.uint8)
    cv2.circle(img, (256, 256), 120, (140, 175, 220), -1)

    projector = PhotoToUvProjector(atlas_size=1024)
    uv_res = projector.process(img, tmp_path / "uv")

    assert uv_res.albedo_path.exists()
    albedo = cv2.imread(str(uv_res.albedo_path))
    assert albedo is not None
    assert albedo.shape == (1024, 1024, 3)

    assert uv_res.deltas_path.exists()
    deltas = json.loads(uv_res.deltas_path.read_text(encoding="utf-8"))
    assert set(deltas.keys()) == {"jaw_width", "eye_spacing", "nose_length", "brow_height"}

    out_vrm = tmp_path / "avatar.vrm"
    builder = create_vrm_builder("stub")
    assert isinstance(builder, DeterministicStubVrmBuilder)
    builder.build(uv_res.albedo_path, uv_res.deltas_path, out_vrm)
    assert out_vrm.exists()

    raw = out_vrm.read_bytes()
    magic, version, total_len = struct.unpack("<III", raw[:12])
    assert magic == 0x46546C67  # "glTF"
    assert version == 2
    assert total_len == len(raw)

    json_len, json_type = struct.unpack("<II", raw[12:20])
    assert json_type == 0x4E4F534A  # "JSON"
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))

    assert "VRMC_vrm" in gltf["extensionsUsed"]
    vrm_ext = gltf["extensions"]["VRMC_vrm"]
    assert vrm_ext["specVersion"] == "1.0"

    human_bones = vrm_ext["humanoid"]["humanBones"]
    for bone in REQUIRED_HUMANOID_BONES:
        assert bone in human_bones

    preset = vrm_ext["expressions"]["preset"]
    for expr in EXPRESSION_SHAPE_KEYS:
        assert expr in preset
        assert len(preset[expr]["morphTargetBinds"]) == 1
    assert "neutral" in preset

    assert vrm_ext["lookAt"]["type"] == "bone"
    assert gltf["images"][0]["mimeType"] == "image/png"


def test_blender_builder_raises_clearly_when_binary_missing(tmp_path: Path) -> None:
    builder = BlenderVrmBuilder(
        blender_bin="nonexistent-blender-binary-xyz",
        base_blend_path=tmp_path / "base.blend",
    )
    with pytest.raises(FileNotFoundError):
        builder.build(tmp_path / "albedo.png", tmp_path / "deltas.json", tmp_path / "out.vrm")


@pytest.mark.asyncio
async def test_avatar_reconstruct_vrm_3d_uploads_vrm_and_records_version() -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    user_id, ws_id, agent_id, asset_id, av_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    src_key = f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/portrait.png"

    with tempfile.TemporaryDirectory() as tmpdir:
        src_img = Path(tmpdir) / "src.png"
        cv2.imwrite(str(src_img), np.full((512, 512, 3), 170, dtype=np.uint8))

        uploaded_files: dict[str, bytes] = {}
        s3_mock = MagicMock()

        def fake_download(_bucket: str, _key: str, dest: str) -> None:
            Path(dest).write_bytes(src_img.read_bytes())

        def fake_upload(local_path: str, _bucket: str, key: str) -> None:
            uploaded_files[key] = Path(local_path).read_bytes()

        s3_mock.download_file.side_effect = fake_download
        s3_mock.upload_file.side_effect = fake_upload

        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'VRMUser')",
                    user_id,
                    f"vrm-{user_id.hex[:8]}@example.com",
                )
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                    )
                    await conn.execute(
                        "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'VRM WS', $2)",
                        ws_id,
                        f"vrm-{ws_id.hex[:8]}",
                    )
                    await conn.execute(
                        "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                        ws_id,
                        user_id,
                    )
                    await conn.execute(
                        "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'VRM Agent', $3)",
                        agent_id,
                        ws_id,
                        user_id,
                    )
                    await conn.execute(
                        """
                        INSERT INTO agent_consents (workspace_id, agent_id, granted_by_user_id, consent_type, status)
                        VALUES ($1, $2, $3, 'visual_likeness', 'granted')
                        """,
                        ws_id,
                        agent_id,
                        user_id,
                    )
                    await conn.execute(
                        """
                        INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                        VALUES ($1, $2, $3, $4, 'photo', $5, 'image/png', 1024, 'validated')
                        """,
                        asset_id,
                        ws_id,
                        agent_id,
                        user_id,
                        src_key,
                    )

            handler = AvatarReconstructHandler(
                clients=WorkerClients(db_pool=pool, redis=None, s3=s3_mock),
                s3_bucket="test-bucket",
                vrm_builder=DeterministicStubVrmBuilder(),
            )
            ctx = RedisJobContext(
                job_id=str(uuid4()), correlation_id="vrm-corr", attempt=1, redis=MagicMock()
            )
            res = await handler.handle(
                ctx,
                {
                    "mode": "vrm_3d",
                    "workspace_id": str(ws_id),
                    "agent_id": str(agent_id),
                    "media_asset_id": str(asset_id),
                    "avatar_version_id": str(av_id),
                },
            )
            assert res["status"] == "ready"
            assert res["mode"] == "vrm_3d"
            expected_key = f"workspaces/{ws_id}/agents/{agent_id}/avatar/vrm/{av_id}/avatar.vrm"
            assert res["storage_key"] == expected_key
            assert expected_key in uploaded_files
            assert uploaded_files[expected_key][:4] == b"glTF"

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                    )
                    row = await conn.fetchrow(
                        "SELECT format, status, storage_key FROM avatar_versions WHERE id = $1",
                        av_id,
                    )
                    assert row is not None
                    assert row["format"] == "vrm"
                    assert row["status"] == "ready"
                    assert row["storage_key"] == expected_key
        finally:
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM workspaces WHERE id = $1", ws_id)
                await conn.execute("DELETE FROM users WHERE id = $1", user_id)
            await pool.close()
