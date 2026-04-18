# app/db/models.py
from typing import Optional
from datetime import datetime

from sqlalchemy import (
    String,
    Integer,
    Text,
    ForeignKey,
    JSON,
    CheckConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from sqlalchemy.ext.mutable import MutableDict
from app.db.session import Base


class Host(Base):
    __tablename__ = "hosts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    address: Mapped[str] = mapped_column(String, nullable=False)
    ssh_port: Mapped[int] = mapped_column(Integer, nullable=False, default=22)
    ssh_user: Mapped[str] = mapped_column(String, nullable=False)
    ssh_auth_type: Mapped[str] = mapped_column(String, nullable=False)
    ssh_password: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ssh_key_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    role: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=func.now(), onupdate=func.now(), nullable=False
    )

    services: Mapped[list["Service"]] = relationship(
        "Service", back_populates="host", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "ssh_auth_type IN ('password', 'key')",
            name="hosts_ssh_auth_type_check",
        ),
        CheckConstraint(
            "role IN ('source', 'target', 'both')",
            name="hosts_role_check",
        ),
    )


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    host_id: Mapped[int] = mapped_column(
        ForeignKey("hosts.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    systemd_unit: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    config_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    data_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    extra_metadata: Mapped[dict] = mapped_column(
        "metadata",
        MutableDict.as_mutable(JSON),
        nullable=False,
        default=dict,
    )

    created_at: Mapped[datetime] = mapped_column(
        default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=func.now(), onupdate=func.now(), nullable=False
    )

    host: Mapped["Host"] = relationship("Host", back_populates="services")
    migrations_source: Mapped[list["Migration"]] = relationship(
        "Migration",
        back_populates="service_source",
        foreign_keys="Migration.service_id_source",
    )
    migrations_target: Mapped[list["Migration"]] = relationship(
        "Migration",
        back_populates="service_target",
        foreign_keys="Migration.service_id_target",
    )

    __table_args__ = (
        CheckConstraint(
            "type IN ('nginx', 'postgres')",
            name="services_type_check",
        ),
    )


class Migration(Base):
    __tablename__ = "migrations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    service_id_source: Mapped[int] = mapped_column(
        ForeignKey("services.id", ondelete="RESTRICT"), nullable=False
    )
    service_id_target: Mapped[Optional[int]] = mapped_column(
        ForeignKey("services.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=func.now(), onupdate=func.now(), nullable=False
    )

    service_source: Mapped["Service"] = relationship(
        "Service",
        foreign_keys=[service_id_source],
        back_populates="migrations_source",
    )
    service_target: Mapped[Optional["Service"]] = relationship(
        "Service",
        foreign_keys=[service_id_target],
        back_populates="migrations_target",
    )
    steps: Mapped[list["MigrationStep"]] = relationship(
        "MigrationStep",
        back_populates="migration",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "type IN ('nginx_blue_green_local', 'nginx_blue_green_remote', 'postgres_replication')",
            name="migrations_type_check",
        ),
        CheckConstraint(
            "status IN ('planned', 'running', 'succeeded', 'failed', 'rolled_back')",
            name="migrations_status_check",
        ),
    )


class MigrationStep(Base):
    __tablename__ = "migration_steps"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    migration_id: Mapped[int] = mapped_column(
        ForeignKey("migrations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    log: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)

    migration: Mapped["Migration"] = relationship(
        "Migration", back_populates="steps"
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'skipped')",
            name="migration_steps_status_check",
        ),
    )
