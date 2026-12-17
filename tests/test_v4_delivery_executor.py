import importlib

import pytest


def load_types():
    try:
        models = importlib.import_module("forwarding.models")
        executor = importlib.import_module("forwarding.executor")
        return models, executor.ForwardExecutor
    except ModuleNotFoundError as exc:
        pytest.fail(f"v4 delivery executor is not implemented: {exc}")


class FakeTransport:
    def __init__(self):
        self.native_calls = []
        self.rebuild_calls = []

    async def native_forward(self, plan, messages):
        self.native_calls.append((plan, messages))

    async def rebuild_send(self, plan, messages, media_files):
        self.rebuild_calls.append((plan, messages, media_files))


class FailingMaterializer:
    async def materialize(self, job_id, messages):
        raise AssertionError("native forwarding must not materialize media")


class FakeMaterializer:
    def __init__(self):
        self.calls = []

    async def materialize(self, job_id, messages):
        self.calls.append((job_id, messages))
        return ("/tmp/job/video.mp4",)


@pytest.mark.asyncio
async def test_native_forward_never_downloads_media():
    models, executor_type = load_types()
    transport = FakeTransport()
    executor = executor_type(transport, FailingMaterializer())
    plan = models.DeliveryPlan(
        job_id=11,
        rule_id=3,
        target_peer="-100456",
        transport=models.TransportMode.NATIVE_FORWARD,
        random_ids=(77,),
    )

    result = await executor.execute(plan, (object(),))

    assert result.status == models.DeliveryStatus.SUCCEEDED
    assert len(transport.native_calls) == 1
    assert transport.rebuild_calls == []


@pytest.mark.asyncio
async def test_rebuild_send_materializes_media_once():
    models, executor_type = load_types()
    transport = FakeTransport()
    materializer = FakeMaterializer()
    executor = executor_type(transport, materializer)
    messages = (object(), object())
    plan = models.DeliveryPlan(
        job_id=12,
        rule_id=4,
        target_peer="-100789",
        transport=models.TransportMode.REBUILD,
        random_ids=(88, 89),
    )

    result = await executor.execute(plan, messages)

    assert result.status == models.DeliveryStatus.SUCCEEDED
    assert materializer.calls == [(12, messages)]
    assert len(transport.rebuild_calls) == 1
