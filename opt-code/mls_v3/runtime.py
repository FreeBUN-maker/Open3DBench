"""Owned subprocesses, durable heartbeats and exclusive resumable workers."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

from legacy import save


def process_identity(pid):
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
        fields = text[text.rfind(")")+2:].split()
        return dict(pid=int(pid), start_ticks=int(fields[19]), cpu_ticks=int(fields[11])+int(fields[12]),
                    state=fields[0])
    except (OSError, ValueError):
        return None


def alive(record):
    current = process_identity(record.get("pid", -1))
    return bool(current and current["state"] != "Z" and current["start_ticks"] == record.get("start_ticks"))


@contextmanager
def locked(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def execute(command, log, job, timeout, env=None, container=None):
    log, job = Path(log), Path(job)
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with log.open("w") as output:
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                   env=env, start_new_session=True)
        record = dict(command=command, container=container, started_unix=started,
                      timeout_seconds=timeout, log=str(log), status="running",
                      **(process_identity(process.pid) or dict(pid=process.pid,start_ticks=-1)))
        try:
            while True:
                record.update(heartbeat_unix=time.time(), process=process_identity(process.pid),
                              log_bytes=log.stat().st_size)
                save(job, record)
                try:
                    code = process.wait(timeout=min(30, max(0.1, timeout-(time.time()-started))))
                    if code:
                        raise RuntimeError(f"Process exited {code}; see {log}")
                    record["status"] = "completed"
                    return time.time()-started
                except subprocess.TimeoutExpired:
                    if time.time()-started >= timeout:
                        raise TimeoutError(f"Stage exceeded {timeout:.0f}s; see {log}")
        except BaseException as error:
            record.update(status="failed", error=str(error))
            terminate(record)
            process.wait()
            raise
        finally:
            record.update(finished_unix=time.time(), heartbeat_unix=time.time())
            save(job, record)


def terminate(record):
    """Only signal a PID with the exact recorded /proc start identity."""
    if alive(record):
        try:
            os.killpg(record["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    name = record.get("container")
    if name and name.startswith("mlsv3-"):
        subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30, check=False)
    deadline = time.monotonic()+5
    while alive(record) and time.monotonic() < deadline:
        time.sleep(0.1)
    if alive(record):
        try:
            os.killpg(record["pid"], signal.SIGKILL)
        except ProcessLookupError:
            pass


class Heartbeat:
    def __init__(self, path, **fields):
        self.path, self.fields = Path(path), fields
        self.stop = threading.Event()

    def __enter__(self):
        self.fields.update(**process_identity(os.getpid()), status="running", started_unix=time.time())
        def beat():
            while True:
                save(self.path, dict(self.fields, heartbeat_unix=time.time()))
                if self.stop.wait(60):
                    return
        self.thread = threading.Thread(target=beat, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, kind, value, tb):
        self.stop.set()
        self.thread.join()
        save(self.path, dict(self.fields, status="completed" if kind is None else "failed",
                             error=str(value) if value else None, heartbeat_unix=time.time()))
