import os

import pytest

from atomic_trader.core.single_instance import AlreadyRunningError, SingleInstanceLock


def test_second_lock_is_refused_and_reports_pid(tmp_path):
    path = tmp_path / "bot.lock"
    with SingleInstanceLock(path):
        with pytest.raises(AlreadyRunningError) as exc:
            SingleInstanceLock(path).acquire()
        assert exc.value.pid == str(os.getpid())


def test_lock_can_be_taken_again_after_release(tmp_path):
    path = tmp_path / "bot.lock"
    first = SingleInstanceLock(path)
    first.acquire()
    first.release()
    with SingleInstanceLock(path):
        pass


def test_lock_held_by_another_process_is_refused(tmp_path):
    import subprocess
    import sys
    import time

    path = tmp_path / "bot.lock"
    holder = subprocess.Popen([sys.executable, "-c",
        "import sys,time; from atomic_trader.core.single_instance import SingleInstanceLock as L; "
        f"l=L(r'{path}'); l.acquire(); print('ok', flush=True); time.sleep(30)"],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "ok"
        with pytest.raises(AlreadyRunningError) as exc:
            SingleInstanceLock(path).acquire()
        assert exc.value.pid == str(holder.pid)
    finally:
        holder.kill()
        holder.wait()
    # released by the OS once the holder dies, even on kill
    with SingleInstanceLock(path):
        pass
