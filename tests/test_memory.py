import ctypes
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from screen_guide import memory


@pytest.mark.parametrize("available,resident,trim", [
    (8192, 15000, False), (1600, 14000, False), (300, 256, False), (1400, 13000, True),
])
def test_only_trim_our_large_worker_under_physical_pressure(available, resident, trim):
    kernel = Mock()
    def measure(handle, info, length):
        assert handle.value == ctypes.c_void_p(-1).value
        info._obj.working_set = resident << 20
        return True
    kernel.K32GetProcessMemoryInfo.side_effect = measure
    with patch.object(memory, "windows_memory", return_value={"available_physical_mib": available}):
        assert memory._trim_if_needed(kernel) is trim
    assert kernel.SetProcessWorkingSetSize.called is trim
    if trim:
        handle, low, high = kernel.SetProcessWorkingSetSize.call_args.args
        assert handle.value == low.value == high.value == ctypes.c_void_p(-1).value


def test_temporary_pressure_relief_has_a_cooldown_and_is_stoppable():
    stop = Mock()
    stop.wait.side_effect = [False, False, True]
    stats = {"working_set_trims": 0}
    with patch.object(memory, "_trim_if_needed", side_effect=[True, False]) as trim:
        memory._watch_pressure(stop, object(), stats)
    assert trim.call_count == 2
    assert [args.args[0] for args in stop.wait.call_args_list] == [1, 35, 1]
    assert stats["working_set_trims"] == 1


def test_missing_or_denied_process_api_does_not_break_inference():
    with patch.object(memory, "windows_memory", return_value={"available_physical_mib": 10}):
        assert not memory._trim_if_needed(object())
        api = Mock()
        api.K32GetProcessMemoryInfo.side_effect = OSError("denied")
        assert not memory._trim_if_needed(api)
        api.SetProcessWorkingSetSize.assert_not_called()


def test_monitor_is_joined_even_on_failure():
    with patch.object(memory, "_windows_kernel", return_value=object()), patch.object(
        memory.threading, "Thread"
    ) as thread:
        with memory.inference_priority(False, watch_pages=True):
            pass
        thread.assert_not_called()
        with pytest.raises(RuntimeError, match="test error"):
            with memory.inference_priority(True, watch_pages=True):
                raise RuntimeError("test error")
        thread.return_value.start.assert_called_once()
        thread.return_value.join.assert_called_once()
        assert thread.call_args.kwargs["args"][0].is_set()
