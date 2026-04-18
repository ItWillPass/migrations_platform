# app/services_layer/postgres_workflow.py
from datetime import datetime
from typing import Optional
import secrets
import string
import time

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models import Migration, MigrationStep, Service, Host
from app.services_layer.ssh_executor import SSHExecutor


async def run_postgres_detect_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_detect_step поддерживает только postgres_replication")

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
        raise ValueError("Шаг обнаружения не найден для переноса")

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

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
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
        unit = service.systemd_unit or "postgresql.service"
        meta = service.extra_metadata or {}
        port = meta.get("port", 5432)
        user = meta.get("db_user", "postgres")
        password = meta.get("db_password")

        cmd_status = f"systemctl status {unit}"
        code_s, out_s, err_s = executor.run(cmd_status)
        log_lines.append(f"$ {cmd_status}")
        log_lines.append(out_s or err_s)

        if not password:
            log_lines.append("DB password not set in extra_metadata (db_password)")
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        sql_check = (
            "SELECT version(), current_setting('data_directory'), "
            "current_setting('wal_level'), current_setting('max_wal_senders');"
        )
        cmd_psql = (
            f"PGPASSWORD='{password}' "
            f"psql -U {user} -h 127.0.0.1 -p {port} "
            f"-c \"{sql_check}\""
        )
        code_p, out_p, err_p = executor.run(cmd_psql)
        log_lines.append("$ psql ... (password hidden)")
        log_lines.append(out_p or err_p)

        if code_s != 0 or code_p != 0:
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


async def run_postgres_prepare_primary_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_prepare_primary_step поддерживает только postgres_replication")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "prepare_primary",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("шаг prepare_primary не найден для миграции")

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

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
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
        meta = service.extra_metadata or {}
        db_password = meta.get("db_password", "")
        if not db_password:
            log_lines.append("db_password not set in extra_metadata; cannot run psql")
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        repl_user = meta.get("repl_user", "migrator_repl")
        if "repl_password" in meta:
            repl_password = meta["repl_password"]
        else:
            alphabet = string.ascii_letters + string.digits
            repl_password = "".join(secrets.choice(alphabet) for _ in range(24))

        slot_name = meta.get("repl_slot", f"migrator_slot_{migration.id}")
        port = meta.get("port", 5432)

        sql_check_role = f"SELECT 1 FROM pg_roles WHERE rolname = '{repl_user}';"
        cmd_check_role = (
            f"PGPASSWORD='{db_password}' "
            "psql -t -A -q "
            "-U postgres -h 127.0.0.1 "
            f"-p {port} "
            f"-c \"{sql_check_role}\""
        )
        code_check, out_check, err_check = executor.run(cmd_check_role)
        log_lines.append("$ check repl role")
        log_lines.append(out_check or err_check)

        if code_check != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        role_exists = out_check.strip() == "1"

        if role_exists:
            sql_role_cmd = (
                f"ALTER ROLE {repl_user} "
                f"WITH REPLICATION LOGIN ENCRYPTED PASSWORD '{repl_password}';"
            )
        else:
            sql_role_cmd = (
                f"CREATE ROLE {repl_user} "
                f"WITH REPLICATION LOGIN ENCRYPTED PASSWORD '{repl_password}';"
            )

        cmd_role = (
            f"PGPASSWORD='{db_password}' "
            "psql -U postgres -h 127.0.0.1 "
            f"-p {port} "
            f"-c \"{sql_role_cmd}\""
        )
        code_role, out_role, err_role = executor.run(cmd_role)
        log_lines.append("$ create/alter repl role")
        log_lines.append(out_role or err_role)

        if code_role != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        sql_slot = (
            f"SELECT * FROM pg_create_physical_replication_slot('{slot_name}') "
            f"WHERE NOT EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name = '{slot_name}');"
        )
        cmd_slot = (
            f"PGPASSWORD='{db_password}' "
            "psql -U postgres -h 127.0.0.1 "
            f"-p {port} "
            f"-c \"{sql_slot}\""
        )
        code_slot, out_slot, err_slot = executor.run(cmd_slot)
        log_lines.append("$ create replication slot")
        log_lines.append(out_slot or err_slot)

        if code_slot != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        meta["repl_user"] = repl_user
        meta["repl_password"] = repl_password
        meta["repl_slot"] = slot_name
        service.extra_metadata = meta
        db.add(service)

        step.status = "succeeded"
        if migration.status in ("planned", "running"):
            migration.status = "running"

        step.log = "\n".join(log_lines)
    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()


async def run_postgres_prepare_replica_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_prepare_replica_step поддерживает только postgres_replication")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "prepare_replica",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("шаг prepare_replica не найден для проведения миграции")

    if step.status in ("succeeded", "running"):
        return

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "prepare_primary",
        )
        .order_by(MigrationStep.step_order)
    )
    primary_step: Optional[MigrationStep] = result.scalar_one_or_none()
    if not primary_step or primary_step.status != "succeeded":
        step.status = "failed"
        step.log = "prepare_primary must succeed before prepare_replica"
        step.finished_at = datetime.utcnow()
        await db.commit()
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

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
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
        meta = service.extra_metadata or {}
        replica_dir = meta.get("replica_data_dir") or f"/var/lib/migrator/postgres/{migration.id}/data"
        replica_container = f"pg-migrator-{migration.id}-replica"
        replica_port = meta.get("replica_port", 5433)

        cmd_mkdir = f"sudo mkdir -p {replica_dir} && sudo chown -R postgres:postgres {replica_dir}"
        code_mkdir, out_mkdir, err_mkdir = executor.run(cmd_mkdir)
        log_lines.append(f"$ {cmd_mkdir}")
        log_lines.append(out_mkdir or err_mkdir)

        if code_mkdir != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        cmd_rm = f"sudo /usr/bin/docker rm -f {replica_container} 2>/dev/null || true"
        code_rm, out_rm, err_rm = executor.run(cmd_rm)
        log_lines.append(f"$ {cmd_rm}")
        log_lines.append(out_rm or err_rm)

        meta["replica_data_dir"] = replica_dir
        meta["replica_container_name"] = replica_container
        meta["replica_port"] = replica_port
        service.extra_metadata = meta
        db.add(service)

        step.status = "succeeded"
        if migration.status in ("planned", "running"):
            migration.status = "running"

        step.log = "\n".join(log_lines)
    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()


async def run_postgres_basebackup_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_basebackup_step поддерживает только  postgres_replication")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "basebackup",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("шаг basebackup не найден для текущей миграции")

    if step.status in ("succeeded", "running"):
        return

    needed = ["prepare_primary", "prepare_replica"]
    result = await db.execute(
        select(MigrationStep).where(MigrationStep.migration_id == migration.id)
    )
    all_steps = {s.name: s for s in result.scalars().all()}
    for n in needed:
        st = all_steps.get(n)
        if not st or st.status != "succeeded":
            step.status = "failed"
            step.log = f"{n} must succeed before basebackup"
            step.finished_at = datetime.utcnow()
            await db.commit()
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

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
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
        meta = service.extra_metadata or {}
        db_port = meta.get("port", 5432)
        repl_user = meta.get("repl_user")
        repl_password = meta.get("repl_password")
        repl_slot = meta.get("repl_slot")
        replica_dir = meta.get("replica_data_dir")

        if not (repl_user and repl_password and repl_slot and replica_dir):
            log_lines.append("Missing repl_user/repl_password/repl_slot/replica_data_dir in extra_metadata")
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        cmd_clean = f"sudo find {replica_dir} -mindepth 1 -maxdepth 1 -exec rm -rf {{}} +"
        code_clean, out_clean, err_clean = executor.run(cmd_clean)
        log_lines.append(f"$ {cmd_clean}")
        log_lines.append(out_clean or err_clean)

        if code_clean != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        conninfo = (
            f"host=127.0.0.1 port={db_port} "
            f"user={repl_user} dbname=postgres password={repl_password}"
        )

        cmd_basebackup = (
            "sudo -u postgres "
            "pg_basebackup "
            f"-D {replica_dir} "
            "-R "
            f"-S {repl_slot} "
            "-X stream "
            f"-d \"{conninfo}\""
        )
        code_bb, out_bb, err_bb = executor.run(cmd_basebackup)
        log_lines.append(f"$ {cmd_basebackup}")
        log_lines.append(out_bb or err_bb)

        if code_bb != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        cmd_copy_conf = (
            "sudo cp /etc/postgresql/16/main/postgresql.conf "
            f"{replica_dir}/ && "
            "sudo cp /etc/postgresql/16/main/pg_hba.conf "
            f"{replica_dir}/ && "
            "sudo cp /etc/postgresql/16/main/pg_ident.conf "
            f"{replica_dir}/"
        )
        code_conf, out_conf, err_conf = executor.run(cmd_copy_conf)
        log_lines.append(f"$ {cmd_copy_conf}")
        log_lines.append(out_conf or err_conf)

        if code_conf != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        cmd_fix_hba = (
            "sudo sed -i "
            "'s|^local\\s\\+all\\s\\+postgres\\s\\+peer|local   all             postgres                                trust|' "
            f"{replica_dir}/pg_hba.conf"
        )
        code_hba, out_hba, err_hba = executor.run(cmd_fix_hba)
        log_lines.append(f"$ {cmd_fix_hba}")
        log_lines.append(out_hba or err_hba)

        if code_hba != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        cmd_fix_conf = (
            "sudo sed -i "
            "'s|^data_directory *=.*$|# data_directory overridden by container|' "
            f"{replica_dir}/postgresql.conf && "
            "sudo sed -i "
            "'s|^hba_file *=.*$|# hba_file default in PGDATA|' "
            f"{replica_dir}/postgresql.conf && "
            "sudo sed -i "
            "'s|^ident_file *=.*$|# ident_file default in PGDATA|' "
            f"{replica_dir}/postgresql.conf && "
            "sudo sed -i "
            "'s|^include_dir *=.*conf.d.*$|# include_dir conf.d disabled in container|' "
            f"{replica_dir}/postgresql.conf"
        )
        code_fix, out_fix, err_fix = executor.run(cmd_fix_conf)
        log_lines.append(f"$ {cmd_fix_conf}")
        log_lines.append(out_fix or err_fix)

        if code_fix != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        cmd_fix_perms = (
            f"sudo chown postgres:postgres {replica_dir}/postgresql.conf "
            f"{replica_dir}/pg_hba.conf {replica_dir}/pg_ident.conf && "
            f"sudo chmod 600 {replica_dir}/postgresql.conf "
            f"{replica_dir}/pg_hba.conf {replica_dir}/pg_ident.conf"
        )
        code_perm, out_perm, err_perm = executor.run(cmd_fix_perms)
        log_lines.append(f"$ {cmd_fix_perms}")
        log_lines.append(out_perm or err_perm)

        if code_perm != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        step.status = "succeeded"
        if migration.status in ("planned", "running"):
            migration.status = "running"

        step.log = "\n".join(log_lines)
    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()


async def run_postgres_start_replication_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Migration | None = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_start_replication_step поддерживает только postgres_replication")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "start_replication",
        )
        .order_by(MigrationStep.step_order)
    )
    step: MigrationStep | None = result.scalar_one_or_none()
    if step is None:
        raise ValueError("шаг start_replication не найден для проведения миграции")

    if step.status in ("succeeded", "running"):
        return

    needed = ["prepare_primary", "prepare_replica", "basebackup"]
    result = await db.execute(
        select(MigrationStep).where(MigrationStep.migration_id == migration.id)
    )
    steps_by_name = {s.name: s for s in result.scalars().all()}
    for n in needed:
        st = steps_by_name.get(n)
        if not st or st.status != "succeeded":
            step.status = "failed"
            step.log = f"{n} must succeed before start_replication"
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    result = await db.execute(select(Service).where(Service.id == migration.service_id_source))
    service: Service | None = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    result = await db.execute(select(Host).where(Host.id == service.host_id))
    host: Host | None = result.scalar_one_or_none()
    if host is None:
        step.status = "failed"
        step.log = "Host for source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    executor = SSHExecutor(host)
    log_lines: list[str] = []

    try:
        meta = service.extra_metadata or {}
        replica_dir = meta.get("replica_data_dir")
        if not replica_dir:
            step.status = "failed"
            step.log = "replica_data_dir not found in extra_metadata"
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        container_name = f"pg-migrator-{migration.id}-replica"
        replica_port = 55432

        cmd_rm = f"sudo docker rm -f {container_name} 2>/dev/null || true"
        code_rm, out_rm, err_rm = executor.run(cmd_rm)
        log_lines.append(f"$ {cmd_rm}")
        log_lines.append(out_rm or err_rm)

        cmd_run = (
            "sudo docker run -d "
            f"--name {container_name} "
            "-e POSTGRES_USER=postgres "
            "-e POSTGRES_PASSWORD=postgres "
            "-e PGDATA=/var/lib/postgresql/data "
            f"-p {replica_port}:5432 "
            f"-v {replica_dir}:/var/lib/postgresql/data "
            "postgres:16"
        )
        code_run, out_run, err_run = executor.run(cmd_run)
        log_lines.append(f"$ {cmd_run}")
        log_lines.append(out_run or err_run)

        if code_run != 0:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        success = False
        for _ in range(10):
            cmd_check = (
                f"sudo docker exec {container_name} "
                "psql -U postgres -tAc "
                "\"select pg_is_in_recovery(), pg_last_wal_receive_lsn() is not null\""
            )
            code_chk, out_chk, err_chk = executor.run(cmd_check)
            log_lines.append(f"$ {cmd_check}")
            log_lines.append(out_chk or err_chk)

            if code_chk == 0 and out_chk:
                line = out_chk.strip()
                if line.startswith("t"):
                    success = True
                    break

            time.sleep(3)

        if not success:
            step.status = "failed"
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        step.status = "succeeded"
        if migration.status in ("planned", "running"):
            migration.status = "running"
        step.log = "\n".join(log_lines)

    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()

async def run_postgres_validate_replica_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_validate_replica_step поддерживает только postgres_replication")

    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "validate_replica",
        )
        .order_by(MigrationStep.step_order)
    )
    step: Optional[MigrationStep] = result.scalar_one_or_none()
    if step is None:
        raise ValueError("шаг validate_replica не найден для проведения миграции")

    if step.status in ("succeeded", "running"):
        return

    # ensure previous critical steps
    needed = ["prepare_primary", "prepare_replica", "basebackup", "start_replication"]
    result = await db.execute(
        select(MigrationStep).where(MigrationStep.migration_id == migration.id)
    )
    steps_by_name = {s.name: s for s in result.scalars().all()}
    for n in needed:
        st = steps_by_name.get(n)
        if not st or st.status != "succeeded":
            step.status = "failed"
            step.log = f"{n} must succeed before validate_replica"
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    result = await db.execute(select(Service).where(Service.id == migration.service_id_source))
    service: Optional[Service] = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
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
        meta = service.extra_metadata or {}
        db_password = meta.get("db_password")
        repl_slot = meta.get("repl_slot")
        port = meta.get("port", 5432)
        replica_container = meta.get("replica_container_name") or f"pg-migrator-{migration.id}-replica"

        if not db_password or not repl_slot:
            step.status = "failed"
            log_lines.append("db_password or repl_slot missing in extra_metadata")
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        # PRIMARY: check replication slot and streaming state
        sql_slot = (
            "SELECT slot_name, active, restart_lsn "
            "FROM pg_replication_slots "
            f"WHERE slot_name = '{repl_slot}';"
        )
        cmd_slot = (
            f"PGPASSWORD='{db_password}' "
            "psql -t -A -q "
            "-U postgres -h 127.0.0.1 "
            f"-p {port} "
            f"-c \"{sql_slot}\""
        )
        code_slot, out_slot, err_slot = executor.run(cmd_slot)
        log_lines.append("$ primary: replication slot")
        log_lines.append(out_slot or err_slot)

        sql_stat_repl = (
            "SELECT application_name, client_addr, state, sync_state, "
            "pg_wal_lsn_diff(sent_lsn, replay_lsn) AS byte_lag "
            "FROM pg_stat_replication;"
        )
        cmd_stat_repl = (
            f"PGPASSWORD='{db_password}' "
            "psql -t -A -q "
            "-U postgres -h 127.0.0.1 "
            f"-p {port} "
            f"-c \"{sql_stat_repl}\""
        )
        code_repl, out_repl, err_repl = executor.run(cmd_stat_repl)
        log_lines.append("$ primary: pg_stat_replication")
        log_lines.append(out_repl or err_repl)

        primary_ok = False
        if code_slot == 0 and out_slot:
            # слот существует, даже если active=f
            primary_ok = True
        if code_repl == 0 and out_repl:
            lines = [l for l in out_repl.strip().splitlines() if l.strip()]
            if not lines:
                primary_ok = False

        # REPLICA: check recovery mode and lag
        sql_replica = (
            "SELECT "
            "pg_is_in_recovery() AS is_standby, "
            "pg_last_wal_receive_lsn() AS receive_lsn, "
            "pg_last_wal_replay_lsn() AS replay_lsn, "
            "pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()) AS replay_lag_bytes, "
            "(EXTRACT(EPOCH FROM now()) - EXTRACT(EPOCH FROM pg_last_xact_replay_timestamp()))::int AS replay_lag_seconds;"
        )
        cmd_replica = (
            f"sudo docker exec {replica_container} "
            "psql -U postgres -t -A -q "
            f"-c \"{sql_replica}\""
        )
        code_rep, out_rep, err_rep = executor.run(cmd_replica)
        log_lines.append("$ replica: recovery / lag")
        log_lines.append(out_rep or err_rep)

        replica_ok = False
        lag_ok = True

        if code_rep == 0 and out_rep:
            parts = out_rep.strip().split("|")
            if len(parts) >= 5:
                is_standby = parts[0] == "t"
                replica_ok = is_standby
                raw_lag = parts[4]
                replay_lag_seconds = None
                if raw_lag not in ("", None):
                    try:
                        replay_lag_seconds = int(parts[4])
                    except ValueError:
                        replay_lag_seconds = None
                if replay_lag_seconds is not None and replay_lag_seconds > 60:
                    lag_ok = False

        if primary_ok and replica_ok and lag_ok:
            step.status = "succeeded"
            if migration.status in ("planned", "running"):
                migration.status = "running"
        else:
            step.status = "failed"
        step.log = "\n".join(log_lines)
    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()

async def run_postgres_cutover_step(db: AsyncSession, migration_id: int) -> None:
    result = await db.execute(select(Migration).where(Migration.id == migration_id))
    migration: Optional[Migration] = result.scalar_one_or_none()
    if migration is None:
        raise ValueError(f"Миграция {migration_id} не найдена")

    if migration.type != "postgres_replication":
        raise ValueError("run_postgres_cutover_step поддерживает только postgres_replication")

    # шаг cutover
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
        raise ValueError("шаг cutover не найден для миграции")

    if step.status in ("succeeded", "running"):
        return

    # требуем, чтобы validate_replica уже прошёл
    result = await db.execute(
        select(MigrationStep)
        .where(
            MigrationStep.migration_id == migration.id,
            MigrationStep.name == "validate_replica",
        )
        .order_by(MigrationStep.step_order)
    )
    validate_step: Optional[MigrationStep] = result.scalar_one_or_none()
    if not validate_step or validate_step.status != "succeeded":
        step.status = "failed"
        step.log = "validate_replica must succeed before cutover"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    step.status = "running"
    step.started_at = datetime.utcnow()
    await db.commit()

    # source service / host
    result = await db.execute(select(Service).where(Service.id == migration.service_id_source))
    service: Optional[Service] = result.scalar_one_or_none()
    if service is None:
        step.status = "failed"
        step.log = "Source service not found"
        step.finished_at = datetime.utcnow()
        await db.commit()
        return

    if service.type != "postgres":
        step.status = "failed"
        step.log = "Source service must be postgres"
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
        meta = service.extra_metadata or {}
        db_password = meta.get("db_password")
        port = meta.get("port", 5432)
        replica_container = f"pg-migrator-{migration.id}-replica"

        if not db_password:
            step.status = "failed"
            log_lines.append("db_password missing in extra_metadata")
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        # 1) PRIMARY: показать активные клиентские соединения
        sql_activity = (
            "SELECT pid, usename, application_name, client_addr, state "
            "FROM pg_stat_activity "
            "WHERE datname NOT IN ('template0','template1') "
            "AND application_name NOT LIKE 'walreceiver%';"
        )
        cmd_activity = (
            f"PGPASSWORD='{db_password}' "
            "psql -t -A -q "
            "-U postgres -h 127.0.0.1 "
            f"-p {port} "
            f"-c \"{sql_activity}\""
        )
        code_act, out_act, err_act = executor.run(cmd_activity)
        log_lines.append("$ primary: active client sessions (excluding walreceiver)")
        log_lines.append(out_act or err_act)

        # 2) REPLICA: ещё раз проверить recovery и lag
        sql_replica = (
            "SELECT "
            "pg_is_in_recovery() AS is_standby, "
            "pg_last_wal_receive_lsn() AS receive_lsn, "
            "pg_last_wal_replay_lsn() AS replay_lsn, "
            "pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()) AS replay_lag_bytes, "
            "(EXTRACT(EPOCH FROM now()) - EXTRACT(EPOCH FROM pg_last_xact_replay_timestamp()))::int AS replay_lag_seconds;"
        )
        cmd_replica = (
            f"sudo docker exec {replica_container} "
            "psql -U postgres -t -A -q "
            f"-c \"{sql_replica}\""
        )
        code_rep, out_rep, err_rep = executor.run(cmd_replica)
        log_lines.append("$ replica: recovery / lag before manual cutover")
        log_lines.append(out_rep or err_rep)

        replica_ok = False
        lag_ok = True
        if code_rep == 0 and out_rep:
            parts = out_rep.strip().split("|")
            if len(parts) >= 5:
                is_standby = parts[0] == "t"
                replica_ok = is_standby
                raw_lag = parts[4]
                replay_lag_seconds = None
                if raw_lag not in ("", None):
                    try:
                        replay_lag_seconds = int(raw_lag)
                    except ValueError:
                        replay_lag_seconds = None
                if replay_lag_seconds is not None and replay_lag_seconds > 60:
                    lag_ok = False

        if not replica_ok or not lag_ok:
            step.status = "failed"
            log_lines.append(
                "Реплика не готова к переключению "
                "(pg_is_in_recovery()!=true или слишком долгая задержка). "
                "Запустите validate_replica еще раз после того, как реплика восстановится."
            )
            step.log = "\n".join(log_lines)
            step.finished_at = datetime.utcnow()
            await db.commit()
            return

        # 3) Инструкции по ручному cutover
        instructions = [
            "",
            "-----------------------------",
            "ИНСТРУКЦИИ ПО ПЕРЕКЛЮЧЕНИЮ ВРУЧНУЮ:",
            f"1) Остановите или заблокируйте запись приложения в текущий первичный сервер на хосте  {host.address}, порту {port}.",
            "   Например, обновите pg_hba.conf или остановите службы приложения.",
            f"2) Убедитесь, что реплика все еще находится в процессе восстановления и задержка небольшая (при необходимости повторно запустите validate_replica).",
            f"3) Перезапустите контейнер реплики вручную:",
            f"   sudo docker exec {replica_container} psql -U postgres -c \"SELECT pg_promote(true, 60);\"",
            "   (pg_promote() завершит восстановление и превратит режим ожидания в основной). [docs: pg_promote()][web:152]",
            f"4) Обновите строки подключения приложения, чтобы использовать хост {host.address}, порт 55432.",
            "5) При необходимости остановите или перенастройте старый основной сервер (postgresql@16-main) в качестве резервного.",
            "-----------------------------",
        ]
        log_lines.extend(instructions)

        step.status = "succeeded"
        if migration.status in ("planned", "running"):
            migration.status = "running"
        step.log = "\n".join(log_lines)
    except Exception as e:
        log_lines.append(f"Exception: {e}")
        step.status = "failed"
        step.log = "\n".join(log_lines)
    finally:
        step.finished_at = datetime.utcnow()
        await db.commit()
