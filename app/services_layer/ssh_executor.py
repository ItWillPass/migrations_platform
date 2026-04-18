# app/services_layer/ssh_executor.py
from typing import Tuple, Optional

import paramiko

from app.db.models import Host


class SSHExecutor:
    def __init__(self, host: Host):
        self.host = host

    def _build_client(self) -> paramiko.SSHClient:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        if self.host.ssh_auth_type == "password":
            client.connect(
                hostname=self.host.address,
                port=self.host.ssh_port,
                username=self.host.ssh_user,
                password=self.host.ssh_password,
                look_for_keys=False,
            )
        elif self.host.ssh_auth_type == "key":
            client.connect(
                hostname=self.host.address,
                port=self.host.ssh_port,
                username=self.host.ssh_user,
                key_filename=self.host.ssh_key_path,
                look_for_keys=False,
            )
        else:
            raise ValueError(f"Не поддерживается ssh_auth_type: {self.host.ssh_auth_type}")
        return client

    def run(self, command: str, timeout: Optional[int] = 10) -> Tuple[int, str, str]:
        """
        Выполнить команду на удалённом хосте.
        Возвращает (exit_code, stdout, stderr).
        """
        client = self._build_client()
        try:
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
            exit_code = stdout.channel.recv_exit_status()
            out = stdout.read().decode()
            err = stderr.read().decode()
            return exit_code, out, err
        finally:
            client.close()
