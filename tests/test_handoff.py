import functools
import json
from pathlib import Path

import pytest

from mudrelay import address, handoff

ROOT = Path(__file__).resolve().parent.parent
VECTORS = json.loads((ROOT / "docs" / "handoff-vectors.json").read_text())
LOOP = "127.0.0.1"
res = functools.partial(address.resolve, hops=1, allow_insecure=False)


@pytest.mark.parametrize("v", VECTORS["accepted"], ids=lambda v: v["forwarded"])
def test_accepted_vector(v):
    c = res(LOOP, [v["forwarded"]], ["https"])
    line = handoff.proxy_v1(c.address, VECTORS["game_port"])
    assert line == v["line"].encode("ascii")
    assert len(line) <= 107


@pytest.mark.parametrize("forwarded", VECTORS["refused"])
def test_refused_vector(forwarded):
    with pytest.raises(address.Refused):
        res(LOOP, [forwarded], ["https"])
