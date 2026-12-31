"""Run the contract foundation package against the one permitted Ubuntu project."""

import argparse
import re
import socket
import subprocess
from pathlib import PurePosixPath

PROJECT = "arm2-issue101-test"
HOSTNAME = "arm2-ubuntu-uat-001"
ROOT = "/home/arm2admin/arm2-issue101-test"
COMPOSE = ROOT + "/compose.json"
SHA = re.compile(r"[0-9a-f]{40}")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
PROJECT_LABEL = "{{index .Config.Labels \"com.docker.compose.project\"}}"
SERVICE_LABEL = "{{index .Config.Labels \"com.docker.compose.service\"}}"
DIRECTORY_LABEL = "{{index .Config.Labels \"com.docker.compose.project.working_dir\"}}"
CONFIG_LABEL = "{{index .Config.Labels \"com.docker.compose.project.config_files\"}}"
IMAGE_VERSION = "{{index .Config.Labels \"org.opencontainers.image.revision\"}}"
INSPECT = f"{PROJECT_LABEL} | {SERVICE_LABEL} | {DIRECTORY_LABEL} | {CONFIG_LABEL} | {{{{.Image}}}}"


class TargetError(RuntimeError):
    pass


def output(arguments):
    result = subprocess.run(arguments, capture_output=True, check=False, text=True, timeout=15)
    if result.returncode:
        raise TargetError("Нет подтверждения от Docker Compose")
    return result.stdout.strip()


def containers(expected_sha):
    if socket.gethostname() != HOSTNAME:
        raise TargetError("Имя Ubuntu VM не соответствует разрешённому контуру")
    compose = ["docker", "compose", "-p", PROJECT, "-f", COMPOSE]
    for service in ("db", "api", "web"):
        container = output([*compose, "ps", "-q", "--status", "running", service])
        if not CONTAINER_ID.fullmatch(container):
            raise TargetError(f"Не подтверждён единственный запущенный сервис {service}")
        identity = output(["docker", "inspect", "--format", INSPECT, container]).split(" | ")
        if len(identity) != 5 or identity[:4] != [PROJECT, service, ROOT, COMPOSE]:
            raise TargetError(f"Метки Compose сервиса {service} не соответствуют контуру")
        if service in {"api", "web"}:
            actual = output(["docker", "image", "inspect", "--format", IMAGE_VERSION, identity[4]])
            if actual != expected_sha:
                raise TargetError(f"Образ сервиса {service} не соответствует проверенной SHA")
    return compose


def _private(path):
    value = PurePosixPath(path)
    if not value.is_absolute() or ".." in value.parts or not value.is_relative_to("/data"):
        raise TargetError("Файл пакета и отчёт должны находиться в приватном томе /data")
    return str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Первичное наполнение договорного блока только в Ubuntu #101")
    parser.add_argument("--sha", required=True)
    parser.add_argument("--manifest", required=True)
    phase = parser.add_mutually_exclusive_group(required=True)
    phase.add_argument("--dry-run", action="store_true")
    phase.add_argument("--apply", action="store_true")
    phase.add_argument("--reconcile", action="store_true")
    parser.add_argument("--principal", type=int)
    parser.add_argument("--report")
    args = parser.parse_args(argv)
    try:
        if not SHA.fullmatch(args.sha):
            raise TargetError("Требуется полная проверенная SHA")
        manifest = _private(args.manifest)
        compose = containers(args.sha)
        command = [*compose, "exec", "-T", "api", "python", "-m", "app.arm2.contract_import", manifest]
        if args.apply or args.reconcile:
            command.extend(["--project", PROJECT, "--image-sha", args.sha, "--expected-sha", args.sha])
        if args.apply:
            if not args.principal or args.principal < 1:
                raise TargetError("Укажите подтверждённого исполнителя")
            command.extend(["--apply", "--principal", str(args.principal)])
        if args.reconcile:
            if not args.report:
                raise TargetError("Укажите новый приватный путь отчёта")
            command.extend(["--reconcile", "--report", _private(args.report)])
        return subprocess.run(command, check=False).returncode
    except (OSError, subprocess.TimeoutExpired, TargetError) as error:
        parser.exit(2, message=(str(error) if isinstance(error, TargetError) else "Целевой контур недоступен") + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
