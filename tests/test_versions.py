import asyncio

from panel import versions

LS_REMOTE = """\
6660a533ab02dd96b31b0b4f1c228b1aaa1eeba6\trefs/tags/v1.7.0
a336edaff5c4e566435a809a0c6fe8c98cfa2c0d\trefs/tags/v1.7.0^{}
1111111111111111111111111111111111111111\trefs/tags/v1.10.0
2222222222222222222222222222222222222222\trefs/heads/master
"""


def test_resolve_peels_annotated_tags(monkeypatch):
    async def fake_exec(*args, **kwargs):
        class P:
            returncode = 0

            async def communicate(self):
                return LS_REMOTE.encode(), b""
        return P()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    assert asyncio.run(versions.resolve("repo", "v1.7.0")) == "a336edaff5c4e566435a809a0c6fe8c98cfa2c0d"
    assert asyncio.run(versions.resolve("repo", "master")) == "2" * 40
    assert asyncio.run(versions.resolve("repo", "a" * 40)) == "a" * 40
    tags = asyncio.run(versions.available("repo"))["tags"]
    assert [t["name"] for t in tags] == ["v1.10.0", "v1.7.0"]
