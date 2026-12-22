"""Fixed judge runtimes. Learner and model code always use the same isolation."""
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from functools import partial
from pathlib import Path
from uuid import uuid4

from .contracts import DomainError

VERSION = "stdio.v1"
CONTAINER_LIMIT_MS = 8000
LANGUAGES = ("C17", "C++17", "Python 3", "Java 21")
_LANGUAGE = re.compile(
    r"(?<![a-z0-9_])(?:(?P<cpp>c\s*\+\s*\+(?:\s*\d+)?|cpp)|"
    r"(?P<python>python(?:\s*3(?:\.\d+)?)?)|(?P<java>java(?:\s*\d+)?)|"
    r"(?P<c>c(?:\s*(?:17|11|99))?)(?![+#]))(?![a-z0-9_])", re.I)
_NAMES = dict(cpp="C++17", c="C17", python="Python 3", java="Java 21")
_CONTAINER = {
    "Python 3": ("AIEDU_TRAINING_PYTHON_IMAGE", "main.py", 'exec python3 -I -B main.py'),
    "Java 21": ("AIEDU_TRAINING_JAVA_IMAGE", "Main.java",
                'javac -proc:none --release 21 -J-Xmx128m Main.java && '
                'exec java -Xmx128m -XX:ActiveProcessorCount=1 -cp /work Main'),
}
_slots = threading.BoundedSemaphore(2)
_docker_host = "npipe:////./pipe/docker_engine" if sys.platform == "win32" else "unix:///var/run/docker.sock"
_host_env = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME"}


def _docker_env():
    return {key: value for key, value in os.environ.items() if key.upper() in _host_env}


def _docker_command():
    root = os.environ.get("AIEDU_TRAINING_APPLIANCE")
    if not root:
        return ["docker", "--host", _docker_host]
    root = Path(root).resolve()
    tls = root / "client-tls"
    executable = root / "docker-cli" / "bin" / "docker.exe"
    return [
        str(executable), "--config", str(root / "client-config"),
        "--host", "tcp://127.0.0.1:23761", "--tlsverify",
        "--tlscacert", str(tls / "ca.pem"), "--tlscert", str(tls / "cert.pem"),
        "--tlskey", str(tls / "key.pem"),
    ]


def requested_language(text):
    normalized = unicodedata.normalize("NFKC", text)
    languages, explicit = [], []
    for match in _LANGUAGE.finditer(normalized):
        prefix = normalized[:match.start()].rstrip(" \t「『`'\"")
        if re.search(r"(?:不用|不要用|不要|不使用|而非|不是|非)$", prefix):
            continue
        language = _NAMES[match.lastgroup]
        languages.append(language)
        if re.search(r"(?:用|使用|采用|语言\s*[:=]|指定为)$", prefix):
            explicit.append(language)
    languages = explicit or languages
    if len(set(languages)) > 1:
        raise DomainError("TRAINING_LANGUAGE_AMBIGUOUS", 422)
    return languages[0] if languages else None


def is_container(language):
    return language in _CONTAINER


def verify_runtime(language):
    if not is_container(language):
        return
    variable = _CONTAINER[language][0]
    image = os.environ.get(variable, "")
    try:
        docker = _docker_command()
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image) or not shutil.which(docker[0]):
            raise OSError
        subprocess.run([*docker, "image", "inspect", image], check=True, timeout=3,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_docker_env())
    except (OSError, subprocess.SubprocessError):
        raise DomainError("TRAINING_RUNTIME_UNAVAILABLE", 503, language=language) from None


def prepare(language, source):
    if not isinstance(source, str) or not 1 <= len(source.encode()) <= 32768:
        raise DomainError("TRAINING_SYNTAX", 422)
    if language in ("C17", "C++17"):
        from .training_wasm import compile_cpp, run
        return partial(run, compile_cpp(source, language))
    if language not in _CONTAINER:
        raise DomainError("TRAINING_PACKAGE_INVALID", 422)
    variable, filename, launch = _CONTAINER[language]
    image = os.environ.get(variable, "")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise DomainError("TRAINING_RUNTIME_UNAVAILABLE", 503, language=language)
    script = f'head -c "$1" > {filename} && {launch}'
    return partial(_container_case, image, script, source.encode(), language)


def _container_case(image, script, source, language, data, _budget=CONTAINER_LIMIT_MS):
    name = "aiedu-judge-" + uuid4().hex
    docker = _docker_command()
    command = [
        *docker, "run", "--name", name, "--rm", "--interactive", "--pull=never",
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=32", "--ipc=private",
        "--user=65534:65534", "--cpus=1", "--memory=384m", "--memory-swap=384m",
        "--no-healthcheck", "--log-driver=none",
        "--tmpfs=/work:rw,nosuid,nodev,noexec,size=16m,mode=1777",
        "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=16m,mode=1777",
        "--workdir=/work", "--entrypoint=/usr/bin/timeout", image,
        "--kill-after=1s", "6s", "/bin/sh", "-c", script, "judge", str(len(source)),
    ]
    payload = source + (data + "\n").encode()
    stdout, stderr = bytearray(), bytearray()

    def collect(pipe, dest, limit):
        with pipe:
            for chunk in iter(lambda: pipe.read(4096), b""):
                dest.extend(chunk[:max(0, limit + 1 - len(dest))])

    def send(pipe):
        try:
            with pipe:
                pipe.write(payload)
        except OSError:
            pass

    with _slots:
        start = time.perf_counter_ns()
        try:
            child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=_docker_env())
        except OSError:
            raise DomainError("TRAINING_RUNTIME_UNAVAILABLE", 503, language=language) from None
        workers = [
            threading.Thread(target=send, args=(child.stdin,), daemon=True),
            threading.Thread(target=collect, args=(child.stdout, stdout, 16384), daemon=True),
            threading.Thread(target=collect, args=(child.stderr, stderr, 1800), daemon=True),
        ]
        for worker in workers:
            worker.start()
        try:
            code = child.wait(timeout=CONTAINER_LIMIT_MS / 1000)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            try:
                subprocess.run([*docker, "rm", "-f", name], timeout=3,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_docker_env())
            except (OSError, subprocess.TimeoutExpired):
                pass  # The in-container timeout and --rm still apply.
            code = 124
        for worker in workers:
            worker.join()
        elapsed = (time.perf_counter_ns() - start) // 1000
    if code == 125:
        raise DomainError("TRAINING_RUNTIME_UNAVAILABLE", 503, language=language)
    status = "limit" if code in (124, 137) else "error" if code or len(stdout) > 16384 else "ok"
    return dict(status=status, steps=0, us=elapsed, output=stdout[:16384].decode("utf8", "replace").strip(),
                diagnostic=stderr[:1800].decode("utf8", "replace") if status == "error" else "")
