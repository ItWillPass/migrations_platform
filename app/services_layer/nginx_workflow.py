# app/services_layer/nginx_workflow.py
from datetime import datetime
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models import Migration, MigrationStep, Service, Host
from app.services_layer.ssh_executor import SSHExecutor

MIGRATOR_BASE_DIR = "/var/lib/migrator/nginx"
GREEN_PORT = 8080
GREEN_CONTAINER_NAME_TEMPLATE = "nginx-migrator-{migration_id}"


async def run_nginx_detect_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "nginx_blue_green_local":
        raise ValueError("run_nginx_detect_step поддерживает только nginx_blue_green_local")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "detect",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("Detect шаг не найден для миграции")

    if step.status in ("succeeded", "running"):
        return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    result = await db.execute(
        select(Service).where(Service.id == migration.service_id_source)
    )
    service: Optional[Service] = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    result = await db.execute(select(Host).where(Host.id == service.host_id))
    host: Optional[Host] = result.scalar_one_or_none()
    if host is None:
        step.status = "failed"
        step.log = "Host for source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    executor = SSHExecutor(host)
    log_lines: list[str] = []

    try:
        code, out, err = executor.run(
            f"systemctl status {service.systemd_unit or 'nginx.service'}"
        )
        log_lines.append(f"$ systemctl status {service.systemd_unit or 'nginx.service'}")
        log_lines.append(out or err)

        code_ls, out_ls, err_ls = executor.run(
            f"ls -ld {service.config_path or '/etc/nginx'}"
        )
        log_lines.append(f"$ ls -ld {service.config_path or '/etc/nginx'}")
        log_lines.append(out_ls or err_ls)

        if code_ls != 0:
            step.status = "failed"
        else:
            step.status = "succeeded"
            if migration.status == "planned":
                migration.status = "running"

        step.log = "\n".join(log_lines)
    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()


async def run_nginx_prepare_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "nginx_blue_green_local":
        raise ValueError("run_nginx_prepare_step поддерживает только nginx_blue_green_local")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "prepare",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("Prepare шаг не найден для миграции")

    if step.status in ("succeeded", "running"):
        return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    result = await db.execute(
        select(Service).where(Service.id == migration.service_id_source)
    )
    service: Optional[Service] = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    result = await db.execute(select(Host).where(Host.id == service.host_id))
    host: Optional[Host] = result.scalar_one_or_none()
    if host is None:
        step.status = "failed"
        step.log = "Host for source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    executor = SSHExecutor(host)
    log_lines: list[str] = []

    conf_dir = f"{MIGRATOR_BASE_DIR}/{migration.id}/conf"
    container_name = GREEN_CONTAINER_NAME_TEMPLATE.format(migration_id=migration.id)

    try:
        # Сбор listen-портов из конфигов nginx (игнорируем строки с #)
        config_dir = service.config_path or "/etc/nginx"
        listen_grep_cmd = (
            f"grep -RhoE '^[^#]*listen\\s+[^;]+;' "
            f"{config_dir}/nginx.conf {config_dir}/conf.d/*.conf 2>/dev/null"
        )
        code_listen, out_listen, err_listen = executor.run(listen_grep_cmd)
        log_lines.append(f"$ {listen_grep_cmd}")
        log_lines.append(out_listen or err_listen)

        listen_ports: set[int] = set()
        if code_listen == 0 and out_listen:
            for line in out_listen.splitlines():
                parts = line.strip().split()
                if len(parts) < 2:
                    continue
                target = parts[1]
                if target.startswith("unix:"):
                    continue
                if ":" in target:
                    _, port_str = target.rsplit(":", 1)
                else:
                    port_str = target
                port_str = port_str.rstrip(";")
                try:
                    port = int(port_str)
                    listen_ports.add(port)
                except ValueError:
                    continue

        # --- обновляем extra_metadata сервиса ---
        # гарантируем, что это словарь
        meta = service.extra_metadata
        if not isinstance(meta, dict):
            meta = {}

        listen_ports_list = sorted(list(listen_ports)) if listen_ports else []
        primary_port = listen_ports_list[0] if listen_ports_list else 80

        meta["listen_ports"] = listen_ports_list
        meta["primary_listen_port"] = primary_port

        service.extra_metadata = meta
        await db.commit()

        # лог для проверки
        log_lines.append(f"listen_ports_detected={listen_ports_list}")
        log_lines.append(f"primary_port={primary_port}")
        log_lines.append(f"extra_metadata_after_prepare={service.extra_metadata}")

        code_mkdir, out_mkdir, err_mkdir = executor.run(f"mkdir -p {conf_dir}")
        log_lines.append(f"$ mkdir -p {conf_dir}")
        log_lines.append(out_mkdir or err_mkdir)

        if code_mkdir != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        code_docker, out_docker, err_docker = executor.run("sudo docker ps")
        log_lines.append("$ sudo docker ps")
        log_lines.append(out_docker or err_docker)

        if code_docker != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        code_rm, out_rm, err_rm = executor.run(
            f"sudo docker rm -f {container_name} 2>/dev/null || true"
        )
        log_lines.append(f"$ sudo docker rm -f {container_name} 2>/dev/null || true")
        log_lines.append(out_rm or err_rm)

        root_dir = None
        grep_cmd = (
            f"grep -RhoE 'root\\s+[^;]+;' {config_dir}/conf.d/*.conf "
            "2>/dev/null | head -n 1"
        )
        code_grep, out_grep, err_grep = executor.run(grep_cmd)
        log_lines.append(f"$ {grep_cmd}")
        log_lines.append(out_grep or err_grep)

        if code_grep == 0 and out_grep.strip():
            parts = out_grep.strip().split()
            if len(parts) >= 2:
                candidate = parts[1].rstrip(";")
                root_dir = candidate

        volume_root = ""
        if root_dir:
            volume_root = f" -v {root_dir}:{root_dir}:ro"

        debug_flag = f"-p {GREEN_PORT}:{primary_port}"

        docker_run_cmd = (
            "sudo docker run -d "
            f"--name {container_name} "
            f"{debug_flag} "
            f"-v {config_dir}:/etc/nginx:ro"
            f"{volume_root} "
            "nginx:latest"
        )
        code_run, out_run, err_run = executor.run(docker_run_cmd)
        log_lines.append(f"$ {docker_run_cmd}")
        log_lines.append(out_run or err_run)

        if code_run != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        step.status = "succeeded"
        step.log = "\n".join(log_lines)
        step.finished_at = datetime.utcnow()
        await db.commit()

    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
        step.finished_at = datetime.utcnow()
        await db.commit()


async def run_nginx_validate_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "nginx_blue_green_local":
        raise ValueError("run_nginx_validate_step поддерживает только nginx_blue_green_local")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "validate",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("Validate шаг не найден для миграции")

    if step.status in ("succeeded", "running"):
        return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    result = await db.execute(
        select(Service).where(Service.id == migration.service_id_source)
    )
    service: Optional[Service] = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    result = await db.execute(select(Host).where(Host.id == service.host_id))
    host: Optional[Host] = result.scalar_one_or_none()
    if host is None:
        step.status = "failed"
        step.log = "Host for source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    executor = SSHExecutor(host)
    log_lines: list[str] = []

    try:
        health_path = service.extra_metadata.get("health_path", "/")
        curl_cmd = (
            f"curl -s -o /dev/null -w \"%{{http_code}}\" "
            f"http://127.0.0.1:{GREEN_PORT}{health_path}"
        )
        code, out, err = executor.run(curl_cmd)
        log_lines.append(f"$ {curl_cmd}")
        log_lines.append(f"exit_code={code}")
        log_lines.append(f"http_code={out.strip()}")
        if err:
            log_lines.append(f"stderr={err.strip()}")

        try:
            http_code = int(out.strip())
        except ValueError:
            http_code = 0

        if code == 0 and 200 <= http_code < 400:
            step.status = "succeeded"
        else:
            step.status = "failed"

        step.log = "\n".join(log_lines)
        step.finished_at = datetime.utcnow()
        await db.commit()

    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
        step.finished_at = datetime.utcnow()
        await db.commit()


async def run_nginx_cutover_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "nginx_blue_green_local":
        raise ValueError("run_nginx_cutover_step поддерживает только nginx_blue_green_local")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "cutover",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("Cutover шаг не найден для миграции")

    if step.status in ("succeeded", "running"):
        return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "validate",
        )
    )
    validate_step: Optional[MigrationStep] = result.scalar_one_or_none()
    if not validate_step or validate_step.status != "succeeded":
        step.status = "failed"
        step.log = "Validate step must succeed before cutover"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    result = await db.execute(
        select(Service).where(Service.id == migration.service_id_source)
    )
    service: Optional[Service] = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    result = await db.execute(select(Host).where(Host.id == service.host_id))
    host: Optional[Host] = result.scalar_one_or_none()
    if host is None:
        step.status = "failed"
        step.log = "Host for source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    executor = SSHExecutor(host)
    log_lines: list[str] = []

    try:
        unit = service.systemd_unit or "nginx.service"
        stop_cmd = f"sudo systemctl stop {unit}"
        disable_cmd = f"sudo systemctl disable {unit}"
        code_stop, out_stop, err_stop = executor.run(stop_cmd)
        log_lines.append(f"$ {stop_cmd}")
        log_lines.append(out_stop or err_stop)
        code_disable, out_disable, err_disable = executor.run(disable_cmd)
        log_lines.append(f"$ {disable_cmd}")
        log_lines.append(out_disable or err_disable)

        # --- читаем порты из extra_metadata, с защитой ---
        meta = service.extra_metadata
        if not isinstance(meta, dict):
            meta = {}

        listen_ports = meta.get("listen_ports") or []
        if not listen_ports:
            # если prepare не сохранил порты, считаем, что был один порт 80
            listen_ports = [80]

        port_flags = " ".join(f"-p {p}:{p}" for p in listen_ports)

        config_dir = service.config_path or "/etc/nginx"
        root_dir = None
        grep_cmd = (
            f"grep -RhoE 'root\\s+[^;]+;' {config_dir}/conf.d/*.conf "
            "2>/dev/null | head -n 1"
        )
        code_grep, out_grep, err_grep = executor.run(grep_cmd)
        log_lines.append(f"$ {grep_cmd}")
        log_lines.append(out_grep or err_grep)
        if code_grep == 0 and out_grep.strip():
            parts = out_grep.strip().split()
            if len(parts) >= 2:
                candidate = parts[1].rstrip(";")
                root_dir = candidate

        volume_root = ""
        if root_dir:
            volume_root = f" -v {root_dir}:{root_dir}:ro"


        prod_container_name = f"nginx-migrator-{migration.id}-prod"
        rm_cmd = f"sudo docker rm -f {prod_container_name} 2>/dev/null || true"
        code_rm, out_rm, err_rm = executor.run(rm_cmd)
        log_lines.append(f"$ {rm_cmd}")
        log_lines.append(out_rm or err_rm)

        docker_run_cmd = (
            "sudo docker run -d "
            f"--name {prod_container_name} "
            f"{port_flags} "
            f"-v {config_dir}:/etc/nginx:ro"
            f"{volume_root} "
            "nginx:latest"
        )
        code_run, out_run, err_run = executor.run(docker_run_cmd)
        log_lines.append(f"$ {docker_run_cmd}")
        log_lines.append(out_run or err_run)

        if code_run != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        green_name = GREEN_CONTAINER_NAME_TEMPLATE.format(
            migration_id=migration.id
        )
        rm_green_cmd = f"sudo docker rm -f {green_name} 2>/dev/null || true"
        code_rg, out_rg, err_rg = executor.run(rm_green_cmd)
        log_lines.append(f"$ {rm_green_cmd}")
        log_lines.append(out_rg or err_rg)

        step.status = "succeeded"
        step.log = "\n".join(log_lines)
        step.finished_at = datetime.utcnow()
        migration.status = "succeeded"
        await db.commit()

    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
        step.finished_at = datetime.utcnow()
        await db.commit()
