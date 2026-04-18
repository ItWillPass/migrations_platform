# app/services_layer/nginx_discover.py
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models import Host, Service
from app.services_layer.ssh_executor import SSHExecutor


NGINX_UNIT = "nginx.service"
NGINX_CONFIG_DIR = "/etc/nginx"


async def discover_nginx_service(db: AsyncSession, host_id: int) -> Service:
    # Получаем хост из БД
    result = await db.execute(select(Host).where(Host.id == host_id))
    host: Optional[Host] = result.scalar_one_or_none()
    if host is None:
        raise ValueError(f"Хост {host_id} не найден")

    executor = SSHExecutor(host)

    # Проверяем, что nginx вообще установлен (unit существует)
    exit_code, out, err = executor.run(f"systemctl is-active {NGINX_UNIT}")
    # systemctl is-active возвращает 0 если active, !=0 если не запущен или не существует[web:59][web:61][web:63][web:66]
    if exit_code != 0:
        # Попробуем хотя бы status, чтобы поймать ситуацию, когда unit есть, но сервис не активен
        status_code, status_out, status_err = executor.run(f"systemctl status {NGINX_UNIT}")
        if "Loaded:" not in status_out and "nginx.service" not in status_out:
            raise RuntimeError(
                f"nginx systemd unit not found or not loaded on host {host.address}: {status_err or status_out}"
            )

    # На этом этапе считаем, что nginx есть (может быть запущен или нет)
    # Проверяем, нет ли уже сервиса nginx для этого хоста
    result = await db.execute(
        select(Service).where(
            Service.host_id == host.id,
            Service.type == "nginx",
        )
    )
    existing = result.scalar_one_or_none()
    if existing:
        return existing

    # Создаём новый Service
    service = Service(
        host_id=host.id,
        type="nginx",
        name=f"nginx@{host.name}",
        systemd_unit=NGINX_UNIT,
        config_path=NGINX_CONFIG_DIR,
        data_path=None,
        extra_metadata={"discovered": True},
    )
    db.add(service)
    await db.commit()
    await db.refresh(service)
    return service
