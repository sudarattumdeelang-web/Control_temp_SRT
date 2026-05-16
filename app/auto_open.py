"""Windows Auto Open App support.

This module keeps the production app visible by running a small watchdog
process. The watchdog starts the packaged EXE and relaunches it if the user
closes it while Auto Open App is enabled.
"""
import configparser
import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


APP_SECTION = "APP"
AUTO_OPEN_KEY = "auto_open"
WATCHDOG_ARG = "--auto-open-watchdog"
PROJECT_ROOT_ARG = "--project-root"
WATCH_TARGET_PID_ARG = "--watch-target-pid"
STARTUP_SCRIPT_NAME = "ControlTempSRT_AutoOpen.vbs"
WATCHDOG_PID_FILE = ".auto_open_watchdog.pid"
TARGET_EXE_NAME = "Thermocouple_Temp.exe"
PYINSTALLER_RESET_ENV = "PYINSTALLER_RESET_ENVIRONMENT"


class AutoOpenError(RuntimeError):
    """Raised when Auto Open App cannot be enabled or disabled."""


def default_project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _project_root(project_root=None) -> Path:
    return Path(project_root).resolve() if project_root else default_project_root()


def config_path(project_root=None) -> Path:
    return _project_root(project_root) / "config.ini"


def target_exe_path(project_root=None) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return _project_root(project_root) / "dist" / TARGET_EXE_NAME


def pid_file_path(project_root=None) -> Path:
    return _project_root(project_root) / WATCHDOG_PID_FILE


def startup_script_path() -> Path:
    if os.name != "nt":
        raise AutoOpenError("Auto Open App is only supported on Windows.")

    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise AutoOpenError("Cannot find the Windows Startup folder (APPDATA is not set).")

    return (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / STARTUP_SCRIPT_NAME
    )


def read_auto_open_enabled(project_root=None) -> bool:
    config = configparser.ConfigParser()
    config.read(config_path(project_root))
    return config.getboolean(APP_SECTION, AUTO_OPEN_KEY, fallback=False)


def _creation_flags() -> int:
    flags = 0
    for name in ("CREATE_NO_WINDOW", "DETACHED_PROCESS"):
        flags |= getattr(subprocess, name, 0)
    return flags


def _independent_process_env() -> dict:
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        env[PYINSTALLER_RESET_ENV] = "1"
    return env


def _vbs_literal(value: str) -> str:
    return value.replace('"', '""')


def _watchdog_command(project_root=None) -> list:
    root = _project_root(project_root)
    if getattr(sys, "frozen", False):
        command = [str(Path(sys.executable).resolve())]
    else:
        python = Path(sys.executable).resolve()
        pythonw = python.with_name("pythonw.exe")
        command = [str(pythonw if pythonw.exists() else python), str(root / "Temperature.py")]

    command.extend([WATCHDOG_ARG, PROJECT_ROOT_ARG, str(root)])
    return command


def install_startup(project_root=None) -> None:
    root = _project_root(project_root)
    target = target_exe_path(root)
    if not target.exists():
        raise AutoOpenError(f"Auto Open App target not found: {target}")

    startup_path = startup_script_path()
    startup_path.parent.mkdir(parents=True, exist_ok=True)

    command_line = subprocess.list2cmdline(_watchdog_command(root))
    script = (
        'Set shell = CreateObject("WScript.Shell")\n'
        f'shell.Environment("PROCESS")("{PYINSTALLER_RESET_ENV}") = "1"\n'
        f'shell.CurrentDirectory = "{_vbs_literal(str(root))}"\n'
        f'shell.Run "{_vbs_literal(command_line)}", 0, False\n'
    )
    startup_path.write_text(script, encoding="utf-8")


def remove_startup() -> None:
    startup_path = startup_script_path()
    if startup_path.exists():
        startup_path.unlink()


def _read_pid(project_root=None):
    pid_path = pid_file_path(project_root)
    try:
        return int(pid_path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _write_pid(pid: int, project_root=None) -> None:
    pid_file_path(project_root).write_text(str(pid), encoding="ascii")


def _remove_pid(project_root=None) -> None:
    try:
        pid_file_path(project_root).unlink()
    except OSError:
        pass


def _process_exists(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if pid == os.getpid():
        return True

    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    kernel32 = ctypes.windll.kernel32
    process_query_limited_information = 0x1000
    synchronize = 0x00100000
    handle = kernel32.OpenProcess(
        process_query_limited_information | synchronize,
        False,
        int(pid),
    )
    if not handle:
        return False

    try:
        exit_code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True
        return exit_code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _terminate_process(pid: int) -> None:
    if not pid or pid == os.getpid() or not _process_exists(pid):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def _wait_for_process_exit(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _process_exists(pid):
            return True
        time.sleep(0.2)
    return not _process_exists(pid)


def launch_app(project_root=None) -> subprocess.Popen:
    root = _project_root(project_root)
    target = target_exe_path(root)
    if not target.exists():
        raise AutoOpenError(f"Auto Open App target not found: {target}")

    return subprocess.Popen(
        [str(target)],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_creation_flags(),
        close_fds=True,
        env=_independent_process_env(),
    )


def start_watchdog(project_root=None, target_pid=None) -> None:
    root = _project_root(project_root)
    target = target_exe_path(root)
    if not target.exists():
        raise AutoOpenError(f"Auto Open App target not found: {target}")

    running_pid = _read_pid(root)
    if running_pid and running_pid != os.getpid() and _process_exists(running_pid):
        return

    command = _watchdog_command(root)
    if target_pid:
        command.extend([WATCH_TARGET_PID_ARG, str(target_pid)])

    subprocess.Popen(
        command,
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_creation_flags(),
        close_fds=True,
        env=_independent_process_env(),
    )


def stop_watchdog(project_root=None) -> None:
    root = _project_root(project_root)
    pid = _read_pid(root)
    if pid and _process_exists(pid):
        if _wait_for_process_exit(pid):
            _remove_pid(root)
            return
        _terminate_process(pid)
        _wait_for_process_exit(pid, timeout=3.0)
    _remove_pid(root)


def set_auto_open_enabled(enabled: bool, project_root=None, target_pid=None) -> None:
    if enabled:
        try:
            install_startup(project_root)
            start_watchdog(project_root, target_pid=target_pid)
        except Exception:
            try:
                remove_startup()
            except Exception:
                pass
            raise
    else:
        startup_error = None
        try:
            remove_startup()
        except Exception as e:
            startup_error = e
        stop_watchdog(project_root)
        if startup_error:
            raise startup_error


def watchdog_main(project_root=None, watch_target_pid=None) -> int:
    root = _project_root(project_root)
    current_pid = os.getpid()
    existing_pid = _read_pid(root)
    if existing_pid and existing_pid != current_pid and _process_exists(existing_pid):
        return 0

    _write_pid(current_pid, root)
    target_pid = watch_target_pid

    try:
        while True:
            if not read_auto_open_enabled(root):
                break
            if not target_exe_path(root).exists():
                break

            if target_pid and _process_exists(target_pid):
                time.sleep(2.0)
                continue

            target_pid = launch_app(root).pid
            time.sleep(2.0)
    finally:
        if _read_pid(root) == current_pid:
            _remove_pid(root)

    return 0
