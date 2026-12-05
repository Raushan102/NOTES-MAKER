from pathlib import Path
import shutil

import pytest

from agent_ecosystem.models import ModelRegistryStore, ModelRequest, ModelRouter
from agent_ecosystem.testing import FakeProvider


@pytest.mark.asyncio
async def test_model_config_changes_are_picked_up_without_recreating_router(tmp_path: Path):
    source = Path(__file__).parents[1] / "config" / "models.example.toml"
    config = tmp_path / "models.toml"
    shutil.copyfile(source, config)

    store = ModelRegistryStore(config)
    provider = FakeProvider()
    router = ModelRouter(store, {"fake": provider, "backup": provider})

    first = router.resolve(ModelRequest(role="general", messages=[]))[0]
    updated = config.read_text(encoding="utf-8").replace(
        'model_id = "replace-with-configured-provider-model-id"',
        'model_id = "changed-at-runtime"',
    )
    config.write_text(updated, encoding="utf-8")

    second = router.resolve(ModelRequest(role="general", messages=[]))[0]
    assert first.model_id != second.model_id
    assert second.model_id == "changed-at-runtime"
