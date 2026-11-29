import pytest

from gusset.agent.control import ControlClient, ControlError, ControlServer


def test_roundtrip_and_errors():
    def handler(tool, args):
        if tool == "boom":
            raise ValueError("bad thing")
        return {"tool": tool, "args": args}

    server = ControlServer(handler).start()
    try:
        client = ControlClient(server.address, server.token)
        assert client.call("echo", a=1) == {"tool": "echo", "args": {"a": 1}}
        with pytest.raises(ControlError, match="bad thing"):
            client.call("boom")
        client.close()
        intruder = ControlClient(server.address, "wrong")
        with pytest.raises(ControlError, match="bad token"):
            intruder.call("echo")
        intruder.close()
    finally:
        server.close()
