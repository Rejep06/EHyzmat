# Воспроизведение локальных проверок этапа 9

Требуется Linux x86_64, Python 3.12, `uv`, `bubblewrap`, `curl`, `openssl` и доступ к реестру Docker Hub для получения закреплённых слоёв. Для шифрования нужен `age` 1.2.1 и `age-keygen`. Используется изолированная синтетическая БД. Подготовьте отдельный локальный каталог с правами 0700. Укажите абсолютный путь к исходному архиву этапа 8 в `HYZMAT_STAGE8_ARCHIVE`. Его SHA-256 `2383f27a259ccdf91595c8cdc9f57cf2cac773f4bdce1d8ec0253439d9f20a1b`.

Запустите из корня исходников этапа 9.

```bash
set -euo pipefail
export HYZMAT_STAGE9_HOME="$(mktemp -d)"
mkdir -p "$HYZMAT_STAGE9_HOME"/{baseline,baseline-deps,bin,postgres,redis}
sha256sum "$HYZMAT_STAGE8_ARCHIVE"
unzip -q "$HYZMAT_STAGE8_ARCHIVE" -d "$HYZMAT_STAGE9_HOME/baseline"
cp "$HYZMAT_STAGE9_HOME"/baseline/backend/{.python-version,pyproject.toml,uv.lock} "$HYZMAT_STAGE9_HOME/baseline-deps/"
(cd "$HYZMAT_STAGE9_HOME/baseline-deps" && uv sync --locked)
(cd backend && uv sync --locked)
python3 checks/stage9/fetch_oci.py postgis/postgis \
  sha256:1ac10b2551ba84ae05db8e7da477afcd0a3fede99bcb7705da2ee157390cb095 "$HYZMAT_STAGE9_HOME/postgres"
python3 checks/stage9/fetch_oci.py library/redis \
  sha256:c5d34a98396a4775e223c74e929162c35c5a2182901ba26b50ade939941ce14b "$HYZMAT_STAGE9_HOME/redis"
mkdir -p "$HYZMAT_STAGE9_HOME"/{postgres,redis}/data
cp "$HYZMAT_STAGE9_HOME/postgres/etc/passwd" "$HYZMAT_STAGE9_HOME/pg-passwd"
if ! grep -qE "^[^:]+:[^:]+:$(id -u):" "$HYZMAT_STAGE9_HOME/pg-passwd"; then
  printf 'hyzmat:x:%s:%s:Hyzmat test:/data:/bin/bash\n' "$(id -u)" "$(id -g)" >> "$HYZMAT_STAGE9_HOME/pg-passwd"
fi
ln -s "$(command -v age)" "$HYZMAT_STAGE9_HOME/bin/age"
ln -s "$(command -v age-keygen)" "$HYZMAT_STAGE9_HOME/bin/age-keygen"
```

Проверка HTTPS/WSS, постоянного воркера, перезапуска и фактического отключения Redis.

```bash
(cd backend && PYTHONPATH="$PWD" ../checks/stage9/with-services ../checks/stage9/run-final-smoke)
```

Проверка обновления на активных данных и шифрованного восстановления в новую локальную БД и папки.

```bash
checks/stage9/with-services checks/stage9/run-upgrade-restore
```

Сценарии создают случайные локальные пароли, тестовый сертификат, краткоживущие токены, синтетические коды и закрытые файлы. Каждый запуск создаёт собственные loopback-порты. Успешный запуск очищает свой временный каталог. После сбоя команда печатает путь закрытого каталога диагностики. Не переносите его содержимое в репозиторий. Сценарии проверяют локальные процессы. Для контейнеров и GitHub Actions выполняйте отдельные проверки из эксплуатационного журнала.
