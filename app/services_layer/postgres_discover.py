# app/services_layer/postgres_discover.py
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models import Host, Service
from app.services_layer.ssh_executor import SSHExecutor


# Для MVP жестко кодируем версию, конфиги и datadir
PG_VERSION = "16"
DEFAULT_CONFIG_PATH = f"/etc/postgresql/{PG_VERSION}/main"
DEFAULT_DATA_PATH = f"/var/lib/postgresql/{PG_VERSION}/main"

# Пара типичных systemd-юнитов
CANDIDATE_UNITS = [
    f"postgresql@{PG_VERSION}-main.service",
    "postgresql.service",
]


async def discover_postgres_service(db: AsyncSession, host_id: int) -> Service:
    result = await db.execute(select(Host).where(Host.id == host_id))
    host: Optional[Host] = result.scalar_one_or_none()
    if host is None:
        raise ValueError(f"Хост {host_id} не найден")

    executor = SSHExecutor(host)
    log: list[str] = []

    # 1. Определяем рабочий systemd unit
    chosen_unit: Optional[str] = None
    for unit in CANDIDATE_UNITS:
        cmd = f"systemctl is-active {unit}"
        code, out, err = executor.run(cmd)
        log.append(f"$ {cmd}")
        log.append(out or err)
        if code == 0 and (out.strip() == "active"):
            chosen_unit = unit
            break

    if not chosen_unit:
        raise RuntimeError(
            "PostgreSQL systemd unit not found or not active on host; "
            f"tried: {', '.join(CANDIDATE_UNITS)}"
        )

    # 2. Проверяем config_path / data_path (для MVP берем дефолты)
    config_path = DEFAULT_CONFIG_PATH
    data_path = DEFAULT_DATA_PATH

    for path in (config_path, data_path):
        cmd = f"ls -ld {path}"
        code, out, err = executor.run(cmd)
        log.append(f"$ {cmd}")
        log.append(out or err)
        if code != 0:
            raise RuntimeError(f"Путь {path} не найден или недоступен")

    # 3. Читаем postgresql.conf
    conf_file = f"{config_path}/postgresql.conf"

    # port
    cmd_port = (
        "grep -E '^[[:space:]]*port[[:space:]]*=' "
        f"{conf_file} | tail -n 1"
    )
    code_p, out_p, err_p = executor.run(cmd_port)
    log.append(f"$ {cmd_port}")
    log.append(out_p or err_p)

    port = 5432
    if code_p == 0 and out_p.strip():
        line = out_p.strip()
        # пример: "port = 5433"
        try:
            after_eq = line.split("=", 1)[1]
            token = after_eq.strip().split()[0]
            port = int(token)
        except Exception:
            # оставляем 5432
            pass

    # listen_addresses
    cmd_listen = (
        "grep -E '^[[:space:]]*listen_addresses[[:space:]]*=' "
        f"{conf_file} | tail -n 1"
    )
    code_l, out_l, err_l = executor.run(cmd_listen)
    log.append(f"$ {cmd_listen}")
    log.append(out_l or err_l)

    listen_addresses = "localhost"
    if code_l == 0 and out_l.strip():
        line = out_l.strip()
        try:
            after_eq = line.split("=", 1)[1]
            token = after_eq.strip().split()[0].strip().strip("'\"")
            listen_addresses = token
        except Exception:
            pass

    # 4. Создаем Service
    meta = {
        "version": PG_VERSION,
        "port": port,
        "listen_addresses": listen_addresses,
    }

    service = Service(
        host_id=host.id,
        type="postgres",
        name=f"postgres@{host.name}",
        systemd_unit=chosen_unit,
        config_path=config_path,
        data_path=data_path,
        extra_metadata=meta,
    )
    db.add(service)
    await db.commit()
    await db.refresh(service)
    return service
