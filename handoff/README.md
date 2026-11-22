# Hyzmat Frontend Handoff

Снимок действующего backend этапа 8 для одной админ-панели и двух мобильных приложений. API 0.9.0, префикс HTTP `/api/v1`. Архив исходников `Hyzmat_Backend_Stage_8.zip`, SHA-256 `2383f27a259ccdf91595c8cdc9f57cf2cac773f4bdce1d8ec0253439d9f20a1b`. Контрактные файлы извлечены из этого архива и зафиксированы в [манифесте](MANIFEST.json).

1. Начните с [маршрутов и последовательности подключения](docs/FRONTEND_HANDOFF.md).
2. Настройте [локальный запуск](docs/LOCAL_RUN.md) и [синтетические данные](docs/TEST_DATA.md).
3. Для HTTP используйте [OpenAPI](contracts/openapi.yaml), для inbox и медиа отдельно [события](contracts/events.json) и [сигнализацию](contracts/call-signals.json).
4. Сверьте [состояния функций](docs/FEATURE_STATUS.md), [отчёт свежих проверок](docs/VALIDATION.md) и [известные ограничения](docs/INTEGRATION_GAPS.md).
5. При расхождении потребностей UI с действующим API оформите [запрос изменения](docs/API_CHANGE_REQUESTS.md).

Операции [архивирования и проверки](docs/LOCAL_RUN.md#проверка-и-повторная-упаковка) используют снимок этой ревизии. Изменения исходников или нормативных контрактов требуют новой версии пакета.
