"""Исполнение шагов: локально и по SSH через PowerShell с игнорированием ключей хоста."""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class ExecResult:
    ok: bool
    rc: int
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    transport: str = "local"
    target_id: str = ""
    command: str = ""
    error: str = ""
    timed_out: bool = False

    def summary(self) -> str:
        if self.timed_out:
            return "таймаут"
        if self.error:
            return self.error
        return f"rc={self.rc}"


# --------------------------------------------------------------------------
# Декодирование вывода консоли Windows (UTF-8 или cp866)
# --------------------------------------------------------------------------
def _decode(data: bytes) -> str:
    if not data:
        return ""
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Убивает процесс и его дерево (важно для powershell -> ssh)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _run_process(
    argv: list[str],
    *,
    timeout: int,
    cwd: str | None = None,
    stdin_text: str | None = None,
) -> tuple[int, str, str, bool, int]:
    """Запускает процесс. Возвращает (rc, stdout, stderr, timed_out, duration_ms)."""
    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        return 127, "", f"Исполняемый файл не найден: {exc}", False, 0

    try:
        out, err = proc.communicate(
            input=stdin_text.encode("utf-8") if stdin_text is not None else None,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except Exception:
            out, err = b"", b""
    duration_ms = int((time.monotonic() - started) * 1000)
    return proc.returncode if proc.returncode is not None else -1, _decode(out), _decode(err), timed_out, duration_ms


# --------------------------------------------------------------------------
# Поиск оболочки для локального исполнения
# --------------------------------------------------------------------------
def find_bash() -> str | None:
    candidates = [
        shutil.which("bash"),
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        r"C:\Program Files (x86)\Git\bin\bash.exe",
        shutil.which("sh"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


def find_powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


# --------------------------------------------------------------------------
# Локальное исполнение
# --------------------------------------------------------------------------
def run_local(cmd: str, *, timeout: int = 300, cwd: str | None = None) -> ExecResult:
    bash = find_bash()
    if bash:
        argv = [bash, "-lc", cmd]
    else:
        ps = find_powershell()
        if not ps:
            return ExecResult(False, 127, error="Не найдены ни bash, ни PowerShell")
        argv = [ps, "-NoProfile", "-Command", cmd]
    rc, out, err, timed_out, dur = _run_process(argv, timeout=timeout, cwd=cwd or str(ROOT))
    return ExecResult(
        ok=(rc == 0 and not timed_out),
        rc=rc,
        stdout=out,
        stderr=err,
        duration_ms=dur,
        transport="local",
        command=cmd,
        timed_out=timed_out,
    )


# --------------------------------------------------------------------------
# SSH через PowerShell (стандарт проекта: игнорирование ключей хоста)
# --------------------------------------------------------------------------
def _build_ssh_args(policy: Any, target: Any) -> list[str]:
    ssh_cfg = policy.ssh
    args: list[str] = []
    for opt in ssh_cfg.get("host_key_options", ["StrictHostKeyChecking=no", "UserKnownHostsFile=NUL"]):
        args += ["-o", str(opt)]
    for opt in ssh_cfg.get("base_options", ["BatchMode=yes", "LogLevel=ERROR"]):
        args += ["-o", str(opt)]
    args += ["-o", f"ConnectTimeout={int(ssh_cfg.get('connect_timeout_sec', 15))}"]
    args += ["-o", f"ServerAliveInterval={int(ssh_cfg.get('server_alive_interval_sec', 10))}"]
    args += ["-o", f"ServerAliveCountMax={int(ssh_cfg.get('server_alive_count_max', 3))}"]
    args += ["-p", str(target.port)]
    key = target.resolve_key()
    if key:
        args += ["-i", key, "-o", "IdentitiesOnly=yes"]
    return args


def _ps_quote(value: str) -> str:
    """Одинарные кавычки в PowerShell: удвоение апострофа."""
    return "'" + value.replace("'", "''") + "'"


def run_ssh(policy: Any, target: Any, cmd: str, *, timeout: int | None = None) -> ExecResult:
    """Выполняет команду на цели по SSH. Запуск — через PowerShell (.ps1 во временной папке)."""
    timeout = timeout or policy.default_timeout
    key = target.resolve_key()
    if key and not Path(key).exists():
        return ExecResult(
            False, 255,
            error=f"Ключ не найден: {key}. Проверьте key_file в inventory.",
            transport="ssh", target_id=target.id, command=cmd,
        )
    if not target.host or not target.user:
        return ExecResult(
            False, 255, error="У цели не заданы host/user", transport="ssh",
            target_id=target.id, command=cmd,
        )

    ps = find_powershell()
    if not ps:
        return ExecResult(False, 127, error="PowerShell не найден", transport="ssh", target_id=target.id)

    ssh_bin = shutil.which("ssh") or "ssh"
    ssh_args = _build_ssh_args(policy, target)
    b64 = base64.b64encode(cmd.encode("utf-8")).decode("ascii")
    remote = f"echo {b64} | base64 -d | bash -s"
    dest = f"{target.user}@{target.host}"

    args_ps = ", ".join(_ps_quote(a) for a in ssh_args)
    script = "\n".join(
        [
            "$ErrorActionPreference = 'Continue'",
            "$ProgressPreference = 'SilentlyContinue'",
            "try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}",
            f"$b64 = {_ps_quote(b64)}",
            f"$sshArgs = @({args_ps})",
            f"$remote = \"echo $b64 | base64 -d | bash -s\"",
            f"& {_ps_quote(ssh_bin)} @sshArgs {_ps_quote(dest)} $remote",
            "exit $LASTEXITCODE",
            "",
        ]
    )

    tmp_dir = Path(tempfile.gettempdir())
    tmp_file = tmp_dir / f"twin-ssh-{os.getpid()}-{int(time.time() * 1000)}.ps1"
    try:
        tmp_file.write_text(script, encoding="utf-8-sig")
        shell_args = policy.ssh.get("shell_args", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"])
        argv = [ps, *shell_args, str(tmp_file)]
        rc, out, err, timed_out, dur = _run_process(argv, timeout=timeout)
    finally:
        try:
            tmp_file.unlink(missing_ok=True)
        except Exception:
            pass

    error = ""
    if timed_out:
        error = f"Таймаут {timeout} с"
    elif rc == 255 and "Permission denied" in (err + out):
        error = "Отказ аутентификации: проверьте ключ и пользователя"
    elif rc == 255:
        error = "Ошибка SSH-соединения (недоступен хост, порт или ключ)"

    return ExecResult(
        ok=(rc == 0 and not timed_out),
        rc=rc,
        stdout=out,
        stderr=err,
        duration_ms=dur,
        transport="ssh",
        target_id=target.id,
        command=cmd,
        error=error,
        timed_out=timed_out,
    )


def execute(policy: Any, target: Any, cmd: str, *, timeout: int | None = None) -> ExecResult:
    """Единая точка исполнения: local или ssh."""
    if target.transport == "local":
        res = run_local(cmd, timeout=timeout or policy.default_timeout)
        res.target_id = target.id
        return res
    return run_ssh(policy, target, cmd, timeout=timeout)