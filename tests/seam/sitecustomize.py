"""Test seam, loaded by every sandbox Python process through PYTHONPATH (tests/conftest.py).

pin-code, set-pin and set-password refuse when a parent process carries an agent marker (cli._agent_here).
When an agent runs pytest, the processes above pytest (its shell, the agent app) carry those markers, so
here the parent chain ends at the pytest process (AL_TEST_CHAIN_ROOT): processes started by a test are
still checked, the agent that started pytest is not. Product code has no such switch.
"""
import os

_root = os.environ.get("AL_TEST_CHAIN_ROOT", "")
if _root.isdigit():
    try:
        from agentloadout import peerproc as _pp
    except ImportError:  # a Python without agentloadout (uv, helper scripts)
        _pp = None
    if _pp is not None:
        _real_chain, _real_parent = _pp.chain_verdict, _pp.parent

        def _parent(pid, _stop=int(_root)):
            p = _real_parent(pid)
            return 1 if p == _stop else p

        def _chain(pid, env_of=_pp.read_env, parent_of=_parent):
            return _real_chain(pid, env_of, parent_of)

        _pp.chain_verdict = _chain
