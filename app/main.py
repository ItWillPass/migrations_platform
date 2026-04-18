# app/main.py
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app.db.session import engine, Base
from app.routers import hosts as hosts_router
from app.routers import services as services_router
from app.routers import migrations as migrations_router

app = FastAPI(title="Мигратор монолитного приложения в контейнерную среду")


@app.on_event("startup")
async def on_startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


app.include_router(hosts_router.router)
app.include_router(services_router.router)
app.include_router(migrations_router.router)


@app.get("/ui", response_class=HTMLResponse)
async def ui_page():
    return """
    <!DOCTYPE html>
    <html lang="ru">
    <head>
        <meta charset="UTF-8">
        <title>Мигратор</title>
        <style>
            body { font-family: Arial, sans-serif; margin: 20px; background: #f5f5f7; }
            h1 { margin-bottom: 6px; }
            h2 { margin-bottom: 6px; font-size: 18px; }
            h3 { margin-bottom: 4px; font-size: 15px; }
            .section {
                margin-bottom: 24px;
                padding: 12px 14px;
                background: #ffffff;
                border-radius: 6px;
                border: 1px solid #ddd;
            }
            label { margin-right: 10px; }
            input, select { padding: 3px 5px; font-size: 12px; }
            button { margin: 2px 4px 2px 0; padding: 4px 8px; font-size: 12px; cursor: pointer; }
            button[disabled] { opacity: 0.5; cursor: default; }
            table { border-collapse: collapse; width: 100%; margin-top: 8px; background: #fff; }
            th, td { border: 1px solid #ccc; padding: 4px 6px; font-size: 12px; vertical-align: top; }
            th { background: #f0f0f0; text-align: left; }
            .log {
                white-space: pre-wrap;
                font-family: monospace;
                font-size: 11px;
                background: #fafafa;
                padding: 6px;
                border: 1px solid #eee;
            }
            .status-succeeded { color: #0a7b27; font-weight: bold; }
            .status-failed { color: #c51616; font-weight: bold; }
            .status-running { color: #c77f00; font-weight: bold; }
            .status-planned { color: #555; }
            .inline-note { font-size: 11px; color: #666; margin-top: 4px; }
            .selected-row { background: #e6f4ff; }
            .header-note {
                font-size: 12px;
                color: #444;
                margin-bottom: 14px;
            }
        </style>
    </head>
    <body>
        <h1>Мигратор</h1>
        <div class="header-note">
            Шаги: 1) создать/выбрать хост, 2) выполнить поиск nginx или Postgres на хосте,
            3) создать миграцию и прогнать шаги "Обнаружение" / "Подготовка" / "Проверка" / "Переключение".
        </div>

        <!-- Хосты -->
        <div class="section" id="hosts-section">
            <h2>Хосты</h2>
            <h3>Создание / редактирование хоста</h3>
            <div id="host-form">
                <div style="margin-bottom:6px;">
                    <label>
                        Имя хоста:
                        <input type="text" id="host-name" style="width:140px;" placeholder="vm1">
                    </label>
                    <label>
                        Адрес (IP / DNS):
                        <input type="text" id="host-address" style="width:160px;" placeholder="127.0.0.1">
                    </label>
                    <label>
                        SSH порт:
                        <input type="number" id="host-ssh-port" style="width:70px;" value="22">
                    </label>
                </div>
                <div style="margin-bottom:6px;">
                    <label>
                        SSH пользователь:
                        <input type="text" id="host-ssh-user" style="width:100px;" placeholder="via">
                    </label>
                    <label>
                        SSH аутентификация:
                        <select id="host-ssh-auth-type">
                            <option value="password">Пароль</option>
                            <option value="key">SSH ключ</option>
                        </select>
                    </label>
                    <label>
                        SSH пароль:
                        <input type="password" id="host-ssh-password" style="width:120px;">
                    </label>
                    <label>
                        SSH путь до закрытого ключа:
                        <input type="text" id="host-ssh-key-path" style="width:150px;" placeholder="/home/user/.ssh/id_ed25519">
                    </label>
                </div>
                <div style="margin-bottom:6px;">
                    <label>
                        Роль:
                        <select id="host-role" style="width:110px;">
                            <option value="source">source</option>
                            <option value="target">target</option>
                            <option value="both">both</option>
                        </select>
                    </label>
                    <button id="create-host">Создать хост</button>
                    <button id="update-host" disabled>Сохранить изменения</button>
                    <button id="refresh-hosts">Обновить список хостов</button>
                </div>
                <div class="inline-note">
                    Роль сейчас используется только как атрибут описания (source/target/both). В дальнейшем может влиять на выбор сценариев миграции.
                </div>
            </div>
            <div id="selected-host-info" style="margin-top:8px; font-weight:bold;"></div>
            <div id="hosts-table-container" style="margin-top:8px;"></div>
        </div>

        <!-- Сервисы -->
        <div class="section" id="services-section">
            <h2>Сервисы на выбранном хосте</h2>
            <h3>Поиск и выбор сервиса</h3>
            <div style="margin-bottom:6px;">
                <button id="discover-nginx" disabled>Поиск nginx на выбранном хосте</button>
                <button id="discover-postgres" disabled>Поиск Postgres на выбранном хосте</button>
                <button id="refresh-services">Обновить список сервисов</button>
            </div>
            <div class="inline-note">
                Найденные сервисы фильтруются по выбранному хосту. Поддерживаются типы nginx и postgres.
                Выберите конкретный сервис для создания миграции.
            </div>
            <div id="selected-service-info" style="margin-top:8px; font-weight:bold;"></div>
            <div id="services-table-container" style="margin-top:8px;"></div>

            <h3 style="margin-top:12px;">Настройки контейнера и проверка работоспособности (только для nginx)</h3>
            <div style="margin-bottom:6px;">
                <label>
                    Внутренний порт контейнера:
                    <input type="number" id="svc-container-port" style="width:80px;" value="80">
                </label>
                <label>
                    API проверка работоспособности:
                    <input type="text" id="svc-health-path" style="width:120px;" value="/">
                </label>
                <button id="save-service-meta" disabled>Сохранить настройки сервиса</button>
            </div>
            <div class="inline-note">
                Эти поля попадают в метаданные и используются шагами "Подготовка" / "Проверка" для nginx. Для postgres игнорируются.
            </div>

            <h3 style="margin-top:12px;">Настройки доступа к БД (только для Postgres)</h3>
            <div style="margin-bottom:6px;">
                <label>
                    DB пользователь:
                    <input type="text" id="svc-db-user" style="width:120px;" value="postgres">
                </label>
                <label>
                    DB пароль:
                    <input type="password" id="svc-db-password" style="width:140px;" value="">
                </label>
                <button id="save-postgres-meta" disabled>Сохранить настройки Postgres</button>
            </div>
            <div class="inline-note">
                Эти поля попадают в метаданные (db_user, db_password) и используются шагами Postgres "Обнаружение"/"Подготовка"/"Проверка".
            </div>
        </div>

        <!-- Миграции -->
        <div class="section" id="migrations-section">
            <h2>Миграции</h2>

            <div style="margin-bottom: 8px;">
                <button id="create-migration" disabled>Создать миграцию для выбранного сервиса</button>
                <span class="inline-note">
                    Тип зависит от типа сервиса: nginx → миграция в контейнер, postgres → Репликация в контейнер.
                </span>
            </div>

            <button id="refresh-migrations">Обновить список миграций</button>
            <div id="migrations-container" style="margin-top:8px;">Загрузка...</div>
        </div>

        <script>
        const apiBase = "";

        const statusTextMap = {
            planned: "Запланировано",
            running: "Запущено",
            succeeded: "Успех",
            failed: "Ошибка",
            pending: "В ожидании",
        };
        async function fetchJson(url, options = {}) {
            const resp = await fetch(apiBase + url, {
                headers: { "Content-Type": "application/json" },
                ...options,
            });
            if (!resp.ok) {
                const text = await resp.text();
                throw new Error("HTTP " + resp.status + ": " + text);
            }
            if (resp.status === 204) {
                return null;
            }
            return resp.json();
        }

        let currentHost = null;
        let currentService = null;
        let hostsCache = [];
        let servicesCache = [];
        let migrationsCache = [];

        // ---------- helpers состояния кнопок ----------

        function updateButtonsState() {
            const discoverBtn = document.getElementById("discover-nginx");
            const discoverPgBtn = document.getElementById("discover-postgres");
            const saveMetaBtn = document.getElementById("save-service-meta");
            const savePgMetaBtn = document.getElementById("save-postgres-meta");
            const createMigBtn = document.getElementById("create-migration");
            const updateHostBtn = document.getElementById("update-host");

            discoverBtn.disabled = !currentHost;
            if (discoverPgBtn) discoverPgBtn.disabled = !currentHost;
            saveMetaBtn.disabled = !currentService || currentService.type !== "nginx";
            if (savePgMetaBtn) savePgMetaBtn.disabled = !currentService || currentService.type !== "postgres";
            createMigBtn.disabled = !currentService;
            updateHostBtn.disabled = !currentHost;
        }

        // ---------- ХОСТЫ ----------

        function fillHostFormFromCurrent() {
            if (!currentHost) return;
            document.getElementById("host-name").value = currentHost.name || "";
            document.getElementById("host-address").value = currentHost.address || "";
            document.getElementById("host-ssh-port").value = currentHost.ssh_port || 22;
            document.getElementById("host-ssh-user").value = currentHost.ssh_user || "";
            document.getElementById("host-ssh-auth-type").value = currentHost.ssh_auth_type || "password";
            document.getElementById("host-ssh-password").value = currentHost.ssh_password || "";
            document.getElementById("host-ssh-key-path").value = currentHost.ssh_key_path || "";
            document.getElementById("host-role").value = currentHost.role || "source";
        }

        function renderHostsTable() {
            const container = document.getElementById("hosts-table-container");
            if (!hostsCache.length) {
                container.textContent = "Хосты не найдены.";
                return;
            }
            const table = document.createElement("table");
            const thead = document.createElement("thead");
            thead.innerHTML = `
                <tr>
                    <th>Идентификатор</th>
                    <th>Имя</th>
                    <th>Адрес</th>
                    <th>SSH пользователь</th>
                    <th>Роль</th>
                    <th>Действия</th>
                </tr>
            `;
            table.appendChild(thead);
            const tbody = document.createElement("tbody");

            hostsCache.forEach(host => {
                const tr = document.createElement("tr");
                if (currentHost && currentHost.id === host.id) {
                    tr.classList.add("selected-row");
                }
                tr.innerHTML = `
                    <td>${host.id}</td>
                    <td>${host.name}</td>
                    <td>${host.address}:${host.ssh_port}</td>
                    <td>${host.ssh_user} (${host.ssh_auth_type})</td>
                    <td>${host.role}</td>
                    <td></td>
                `;
                const actionsTd = tr.querySelector("td:last-child");
                const btnSelect = document.createElement("button");
                btnSelect.textContent = "Выбрать";
                btnSelect.onclick = () => {
                    currentHost = host;
                    updateSelectedHostInfo();
                    fillHostFormFromCurrent();
                    renderHostsTable();
                    loadServices();
                    updateButtonsState();
                };

                const btnDelete = document.createElement("button");
                btnDelete.textContent = "Удалить";
                btnDelete.style.color = "red";
                btnDelete.onclick = () => deleteHost(host.id);

                actionsTd.appendChild(btnSelect);
                actionsTd.appendChild(btnDelete);
                tbody.appendChild(tr);
            });

            table.appendChild(tbody);
            container.innerHTML = "";
            container.appendChild(table);
        }

        function updateSelectedHostInfo() {
            const infoDiv = document.getElementById("selected-host-info");
            if (!currentHost) {
                infoDiv.textContent = "Выбранный хост: не выбран.";
                return;
            }
            infoDiv.textContent = `Выбранный хост: #${currentHost.id} ${currentHost.name} (${currentHost.address}), SSH пользователь=${currentHost.ssh_user}`;
        }

        async function loadHosts() {
            const container = document.getElementById("hosts-table-container");
            container.textContent = "Загрузка хостов...";
            try {
                const hosts = await fetchJson("/hosts");
                hostsCache = hosts;
                if (!currentHost && hostsCache.length) {
                    currentHost = hostsCache[0];
                } else if (currentHost) {
                    const updated = hostsCache.find(h => h.id === currentHost.id);
                    if (!updated) currentHost = hostsCache[0] || null;
                    else currentHost = updated;
                }
                updateSelectedHostInfo();
                fillHostFormFromCurrent();
                renderHostsTable();
                updateButtonsState();
            } catch (e) {
                container.textContent = "Ошибка загрузки хостов: " + e.message;
            }
        }

        async function createHost() {
            const name = document.getElementById("host-name").value.trim();
            const address = document.getElementById("host-address").value.trim();
            const sshUser = document.getElementById("host-ssh-user").value.trim();
            const sshAuthType = document.getElementById("host-ssh-auth-type").value;
            const sshPassword = document.getElementById("host-ssh-password").value;
            const sshKeyPath = document.getElementById("host-ssh-key-path").value.trim() || null;
            const sshPort = parseInt(document.getElementById("host-ssh-port").value || "22", 10);
            const role = document.getElementById("host-role").value || "source";

            if (!name || !address || !sshUser || !sshAuthType) {
                alert("Имя, адрес, SSH пользователь и тип аутентификации SSH обязательны.");
                return;
            }

            const body = {
                name,
                address,
                ssh_port: sshPort,
                ssh_user: sshUser,
                ssh_auth_type: sshAuthType,
                ssh_password: sshAuthType === "password" ? (sshPassword || null) : null,
                ssh_key_path: sshAuthType === "key" ? sshKeyPath : null,
                role,
            };

            try {
                await fetchJson("/hosts", {
                    method: "POST",
                    body: JSON.stringify(body),
                });
                await loadHosts();
            } catch (e) {
                alert("Ошибка создания хоста: " + e.message);
            }
        }

        async function updateHost() {
            if (!currentHost) {
                alert("Сначала выберите хост.");
                return;
            }
            const name = document.getElementById("host-name").value.trim();
            const address = document.getElementById("host-address").value.trim();
            const sshUser = document.getElementById("host-ssh-user").value.trim();
            const sshAuthType = document.getElementById("host-ssh-auth-type").value;
            const sshPassword = document.getElementById("host-ssh-password").value;
            const sshKeyPath = document.getElementById("host-ssh-key-path").value.trim() || null;
            const sshPort = parseInt(document.getElementById("host-ssh-port").value || "22", 10);
            const role = document.getElementById("host-role").value || "source";

            const body = {
                name,
                address,
                ssh_port: sshPort,
                ssh_user: sshUser,
                ssh_auth_type: sshAuthType,
                ssh_password: sshAuthType === "password" ? (sshPassword || null) : null,
                ssh_key_path: sshAuthType === "key" ? sshKeyPath : null,
                role,
            };

            try {
                const updated = await fetchJson(`/hosts/${currentHost.id}`, {
                    method: "PATCH",
                    body: JSON.stringify(body),
                });
                currentHost = updated;
                const idx = hostsCache.findIndex(h => h.id === updated.id);
                if (idx >= 0) hostsCache[idx] = updated;
                updateSelectedHostInfo();
                fillHostFormFromCurrent();
                renderHostsTable();
                updateButtonsState();
                alert("Хост обновлён.");
            } catch (e) {
                alert("Ошибка обновления хоста: " + e.message);
            }
        }

        async function deleteHost(hostId) {
            const relatedServices = servicesCache.filter(s => s.host_id === hostId);
            const relatedServiceIds = relatedServices.map(s => s.id);
            const relatedMigrations = migrationsCache.filter(m =>
                relatedServiceIds.includes(m.service_id_source)
            );

            let msg = `Удалить хост #${hostId}?`;
            if (relatedServices.length || relatedMigrations.length) {
                msg += `\\nНа нём ${relatedServices.length} сервис(ов) и ${relatedMigrations.length} миграци(й).`;
            }
            if (!confirm(msg)) return;

            try {
                await fetchJson(`/hosts/${hostId}`, { method: "DELETE" });
                if (currentHost && currentHost.id === hostId) currentHost = null;
                await loadHosts();
                await loadServices();
                await loadMigrations();
            } catch (e) {
                alert("Ошибка удаления хоста: " + e.message);
            }
        }

        // ---------- СЕРВИСЫ ----------

        function renderServicesTable() {
            const container = document.getElementById("services-table-container");
            if (!currentHost) {
                container.textContent = "Сначала выберите хост.";
                return;
            }
            const filtered = servicesCache.filter(s => s.host_id === currentHost.id);
            if (!filtered.length) {
                container.textContent = "Для выбранного хоста сервисы не найдены.";
                return;
            }

            const table = document.createElement("table");
            const thead = document.createElement("thead");
            thead.innerHTML = `
                <tr>
                    <th>Идентификатор</th>
                    <th>Тип</th>
                    <th>Имя</th>
                    <th>Юнит</th>
                    <th>Путь до конфигурации файлов</th>
                    <th>Путь до хранения данных</th>
                    <th>Действия</th>
                </tr>
            `;
            table.appendChild(thead);
            const tbody = document.createElement("tbody");

            filtered.forEach(svc => {
                const tr = document.createElement("tr");
                if (currentService && currentService.id === svc.id) {
                    tr.classList.add("selected-row");
                }
                tr.innerHTML = `
                    <td>${svc.id}</td>
                    <td>${svc.type}</td>
                    <td>${svc.name}</td>
                    <td>${svc.systemd_unit || "-"}</td>
                    <td>${svc.config_path || "-"}</td>
                    <td>${svc.data_path || "-"}</td>
                    <td></td>
                `;
                const actionsTd = tr.querySelector("td:last-child");
                const btnSelect = document.createElement("button");
                btnSelect.textContent = "Выбрать";
                btnSelect.onclick = () => {
                    currentService = svc;
                    updateSelectedServiceInfo();
                    renderServicesTable();
                    fillServiceMetaFromCurrent();
                    updateButtonsState();
                };
                actionsTd.appendChild(btnSelect);
                tbody.appendChild(tr);
            });

            table.appendChild(tbody);
            container.innerHTML = "";
            container.appendChild(table);
        }

        function updateSelectedServiceInfo() {
            const infoDiv = document.getElementById("selected-service-info");
            if (!currentService) {
                infoDiv.textContent = "Выбранный сервис: не выбран.";
                return;
            }
            infoDiv.textContent =
                `Выбранный сервис: #${currentService.id} (${currentService.type}) ` +
                `Наименование=${currentService.name}, host_id=${currentService.host_id}`;
        }

        function fillServiceMetaFromCurrent() {
            if (!currentService) return;
            const meta = currentService.extra_metadata || {};

            // nginx meta
            const portInput = document.getElementById("svc-container-port");
            const healthInput = document.getElementById("svc-health-path");
            if (currentService.type === "nginx") {
                if (meta.container_port) portInput.value = meta.container_port;
                if (meta.health_path) healthInput.value = meta.health_path;
            }

            // postgres meta
            const dbUserInput = document.getElementById("svc-db-user");
            const dbPassInput = document.getElementById("svc-db-password");
            if (currentService.type === "postgres") {
                if (dbUserInput) dbUserInput.value = meta.db_user || "postgres";
                if (dbPassInput) dbPassInput.value = meta.db_password || "";
            }
        }

        async function loadServices() {
            const container = document.getElementById("services-table-container");
            container.textContent = "Загрузка сервисов...";
            try {
                const services = await fetchJson("/services");
                servicesCache = services;
                if (currentHost && !currentService) {
                    const candidate = servicesCache.find(
                        s => s.host_id === currentHost.id && s.type === "nginx"
                    );
                    if (candidate) currentService = candidate;
                } else if (currentService) {
                    const updated = servicesCache.find(s => s.id === currentService.id);
                    if (!updated) currentService = null;
                    else currentService = updated;
                }
                updateSelectedServiceInfo();
                renderServicesTable();
                fillServiceMetaFromCurrent();
                updateButtonsState();
            } catch (e) {
                container.textContent = "Ошибка загрузки сервисов: " + e.message;
            }
        }

        async function discoverNginx() {
            if (!currentHost) {
                alert("Сначала выберите или создайте хост.");
                return;
            }
            try {
                await fetchJson(`/services/nginx/discover/${currentHost.id}`, {
                    method: "POST",
                });
                await loadServices();
            } catch (e) {
                alert("Ошибка поиска nginx: " + e.message);
            }
        }

        async function discoverPostgres() {
            if (!currentHost) {
                alert("Сначала выберите хост.");
                return;
            }
            try {
                await fetchJson(`/services/postgres/discover/${currentHost.id}`, {
                    method: "POST",
                });
                await loadServices();
            } catch (e) {
                alert("Postgres: " + e.message);
            }
        }

        async function saveServiceMeta() {
            if (!currentService || currentService.type !== "nginx") {
                alert("Настройки контейнера применимы только к nginx-сервисам.");
                return;
            }
            const port = parseInt(document.getElementById("svc-container-port").value || "80", 10);
            const healthPath = document.getElementById("svc-health-path").value || "/";

            const body = {
                extra_metadata: {
                    discovered: true,
                    container_port: port,
                    health_path: healthPath
                }
            };

            try {
                const updated = await fetchJson(`/services/${currentService.id}`, {
                    method: "PATCH",
                    body: JSON.stringify(body),
                });
                currentService = updated;
                const idx = servicesCache.findIndex(s => s.id === updated.id);
                if (idx >= 0) servicesCache[idx] = updated;
                fillServiceMetaFromCurrent();
                updateButtonsState();
                alert("Настройки сервиса сохранены.");
            } catch (e) {
                alert("Ошибка сохранения метаданных: " + e.message);
            }
        }

        async function savePostgresMeta() {
            if (!currentService || currentService.type !== "postgres") {
                alert("Настройки Postgres доступны только для postgres-сервисов.");
                return;
            }
            const dbUser = document.getElementById("svc-db-user").value || "postgres";
            const dbPassword = document.getElementById("svc-db-password").value;

            if (!dbPassword) {
                alert("DB пароль для пользователя обязателен для Postgres.");
                return;
            }

            const meta = currentService.extra_metadata || {};
            meta.db_user = dbUser;
            meta.db_password = dbPassword;

            const body = { extra_metadata: meta };

            try {
                const updated = await fetchJson(`/services/${currentService.id}`, {
                    method: "PATCH",
                    body: JSON.stringify(body),
                });
                currentService = updated;
                const idx = servicesCache.findIndex(s => s.id === updated.id);
                if (idx >= 0) servicesCache[idx] = updated;
                fillServiceMetaFromCurrent();
                updateButtonsState();
                alert("Настройки Postgres сохранены.");
            } catch (e) {
                alert("Ошибка сохранения настроек Postgres: " + e.message);
            }
        }

        // ---------- МИГРАЦИИ ----------

        async function loadMigrations() {
            const container = document.getElementById("migrations-container");
            container.textContent = "Загрузка...";
            try {
                const migrations = await fetchJson("/migrations");
                migrationsCache = migrations;
                if (!migrations.length) {
                    container.textContent = "Пока нет миграций.";
                    return;
                }

                const table = document.createElement("table");
                const thead = document.createElement("thead");
                thead.innerHTML = `
                    <tr>
                        <th>Идентификатор</th>
                        <th>Тип</th>
                        <th>Сервис идентификатор</th>
                        <th>Описание</th>
                        <th>Статус</th>
                        <th>Шаги</th>
                        <th>Действия</th>
                    </tr>
                `;
                table.appendChild(thead);

                const tbody = document.createElement("tbody");

                migrations.forEach(mig => {
                    const tr = document.createElement("tr");

                    const stepsSummary = (mig.steps || [])
                        .map(s => s.name + ":" + s.status)
                        .join(", ");

                    const rawStatus = mig.status;

                    const statusClass =
                        rawStatus === "succeeded" ? "status-succeeded" :
                        rawStatus === "failed" ? "status-failed" :
                        rawStatus === "running" ? "status-running" :
                        "status-planned";

                    const statusText = statusTextMap[rawStatus] || rawStatus;

                    tr.innerHTML = `
                        <td>${mig.id}</td>
                        <td>${mig.type}</td>
                        <td>${mig.service_id_source}</td>
                        <td>${mig.description || ""}</td>
                        <td class="${statusClass}">${statusText}</td>
                        <td>${stepsSummary}</td>
                        <td></td>
                    `;

                    const actionsTd = tr.querySelector("td:last-child");

                    const btnDetect = document.createElement("button");
                    btnDetect.textContent = "обнаружить";
                    btnDetect.onclick = () => runStep(mig.id, "detect");

                    const btnPrepare = document.createElement("button");
                    btnPrepare.textContent = "подготовить";
                    btnPrepare.onclick = () => runStep(mig.id, "prepare");

                    const btnPrepareReplica = document.createElement("button");
                    btnPrepareReplica.textContent = "подготовка реплики";
                    btnPrepareReplica.onclick = () => runStep(mig.id, "prepare_replica");

                    const btnBasebackup = document.createElement("button");
                    btnBasebackup.textContent = "создание бэкапа БД";
                    btnBasebackup.onclick = () => runStep(mig.id, "basebackup");

                    const btnStartRepl = document.createElement("button");
                    btnStartRepl.textContent = "запуск репликации";
                    btnStartRepl.onclick = () => runStep(mig.id, "start_replication");

                    const btnValidate = document.createElement("button");
                    btnValidate.textContent = "проверка";
                    btnValidate.onclick = () => runStep(mig.id, "validate");

                    const btnCutover = document.createElement("button");
                    btnCutover.textContent = "переход";
                    btnCutover.onclick = () => runStep(mig.id, "cutover");

                    const btnDelete = document.createElement("button");
                    btnDelete.textContent = "УДАЛИТЬ МИГРАЦИЮ";
                    btnDelete.style.color = "red";
                    btnDelete.onclick = () => deleteMigration(mig.id);

                    actionsTd.appendChild(btnDetect);
                    actionsTd.appendChild(btnPrepare);
                    if (mig.type === "postgres_replication") {
                        actionsTd.appendChild(btnPrepareReplica);
                        actionsTd.appendChild(btnBasebackup);
                        actionsTd.appendChild(btnStartRepl);
                    }
                    actionsTd.appendChild(btnValidate);
                    actionsTd.appendChild(btnCutover);
                    actionsTd.appendChild(btnDelete);

                    tbody.appendChild(tr);

                    if (mig.steps && mig.steps.length) {
                        const logTr = document.createElement("tr");
                        const logTd = document.createElement("td");
                        logTd.colSpan = 7;
                        const logs = mig.steps
                            .map(s => "[" + s.name + " / " + s.status + "]\\n" + (s.log || ""))
                            .join("\\n\\n-----------------------------\\n\\n");
                        logTd.innerHTML = '<div class="log">' + (logs || "Нет логов") + '</div>';
                        logTr.appendChild(logTd);
                        tbody.appendChild(logTr);
                    }
                });

                table.appendChild(tbody);
                container.innerHTML = "";
                container.appendChild(table);

            } catch (e) {
                container.textContent = "Ошибка загрузки миграций: " + e.message;
            }
        }

        async function runStep(migrationId, step) {
            let url;
            if (step === "detect") url = `/migrations/${migrationId}/run_detect`;
            else if (step === "prepare") url = `/migrations/${migrationId}/run_prepare`;
            else if (step === "prepare_replica") url = `/migrations/${migrationId}/run_prepare_replica`;
	    else if (step === "basebackup") url = `/migrations/${migrationId}/run_basebackup`;
            else if (step === "start_replication") url = `/migrations/${migrationId}/run_start_replication`;
            else if (step === "validate") url = `/migrations/${migrationId}/run_validate`;
            else if (step === "cutover") url = `/migrations/${migrationId}/run_cutover`;
            else return;

            try {
                await fetchJson(url, { method: "POST" });
                await loadMigrations();
            } catch (e) {
                alert("Ошибка запуска шага " + step + ": " + e.message);
            }
        }

        async function deleteMigration(migrationId) {
            if (!confirm("Удалить миграцию " + migrationId + " и её контейнер?")) {
                return;
            }
            try {
                await fetchJson(`/migrations/${migrationId}`, { method: "DELETE" });
                await loadMigrations();
            } catch (e) {
                alert("Ошибка удаления миграции: " + e.message);
            }
        }

        async function createMigration() {
            if (!currentService) {
                alert("Сначала выберите сервис.");
                return;
            }

            const hostInfo = currentHost
                ? `${currentHost.name} (${currentHost.address})`
                : `host_id=${currentService.host_id}`;

            let type;
            let description;

            if (currentService.type === "nginx") {
                type = "nginx_blue_green_local";
                description = `nginx на ${hostInfo}, сервис #${currentService.id}`;

                const existing = migrationsCache.filter(
                    m => m.service_id_source === currentService.id &&
                         m.type === "nginx_blue_green_local"
                );
                if (existing.length) {
                    const confirmRewrite = confirm(
                        "Миграции nginx для этого сервиса уже есть. Пересоздать (старые удалить)?"
                    );
                    if (!confirmRewrite) return;
                    for (const mig of existing) {
                        try {
                            await fetchJson(`/migrations/${mig.id}`, { method: "DELETE" });
                        } catch (e) {
                            alert("Ошибка удаления старой миграции #" + mig.id + ": " + e.message);
                            return;
                        }
                    }
                    await loadMigrations();
                }

            } else if (currentService.type === "postgres") {
                type = "postgres_replication";
                description = `postgres репликация на ${hostInfo}, сервис #${currentService.id}`;

                const existing = migrationsCache.filter(
                    m => m.service_id_source === currentService.id &&
                         m.type === "postgres_replication"
                );
                if (existing.length) {
                    const confirmRewrite = confirm(
                        "Миграции postgres для этого сервиса уже есть. Пересоздать (старые удалить)?"
                    );
                    if (!confirmRewrite) return;
                    for (const mig of existing) {
                        try {
                            await fetchJson(`/migrations/${mig.id}`, { method: "DELETE" });
                        } catch (e) {
                            alert("Ошибка удаления старой postgres-миграции #" + mig.id + ": " + e.message);
                            return;
                        }
                    }
                    await loadMigrations();
                }

            } else {
                alert("Для этого типа сервиса миграции не поддерживаются.");
                return;
            }

            const body = {
                type,
                service_id_source: currentService.id,
                service_id_target: null,
                description,
            };

            try {
                await fetchJson("/migrations", {
                    method: "POST",
                    body: JSON.stringify(body),
                });
                await loadMigrations();
            } catch (e) {
                alert("Ошибка создания миграции: " + e.message);
            }
        }

        // ---------- INIT ----------

        document.getElementById("create-host").onclick = createHost;
        document.getElementById("update-host").onclick = updateHost;
        document.getElementById("refresh-hosts").onclick = loadHosts;

        document.getElementById("discover-nginx").onclick = discoverNginx;
        document.getElementById("discover-postgres").onclick = discoverPostgres;
        document.getElementById("refresh-services").onclick = loadServices;
        document.getElementById("save-service-meta").onclick = saveServiceMeta;
        document.getElementById("save-postgres-meta").onclick = savePostgresMeta;

        document.getElementById("create-migration").onclick = createMigration;
        document.getElementById("refresh-migrations").onclick = loadMigrations;

        (async () => {
            await loadHosts();
            await loadServices();
            await loadMigrations();
        })();
        </script>
    </body>
    </html>
    """


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
