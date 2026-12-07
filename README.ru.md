# Sessoria

**Безопасный MCP-сервер для поиска и редактирования истории сессий opencode с аудитом.**
Пакет: `sessoria`.

stdio-сервер [Model Context Protocol](https://modelcontextprotocol.io), который
даёт ИИ-агенту безопасный и проверяемый способ искать и редактировать историю
сессий opencode: одно read-only ядро поиска, один stdio MCP-сервер и один плагин
opencode, открывающие одни и те же 14 инструментов `opencode_session_*`.

> **Код, созданный ИИ, под контролем человека.** Проект разработан искусственным
> интеллектом под руководством и проверкой человека. Предоставляется «КАК ЕСТЬ»,
> без каких-либо гарантий. Перед использованием прочитайте
> [DISCLAIMER.md](DISCLAIMER.md).

**Языки:** [English](README.md) | [Русский](README.ru.md) |
[Español](docs/i18n/abstracts.md#espanol) |
[Deutsch](docs/i18n/abstracts.md#deutsch) |
[中文](docs/i18n/abstracts.md#chinese)

<!-- Бейджи: добавить CI/release-бейджи, когда появятся публичные workflow. -->
`Лицензия: MIT-0` · `Целевая версия MCP: 2025-11-25` · `Python >= 3.10`

## Возможности

- **Один контракт, три поверхности** - ядро на Python (`src/`), stdio-сервер FastMCP (`mcp/`), плагин opencode (`plugin/`).
- **Поиск только на чтение** - база opencode открывается read-only хэндлом `mode=ro` (WAL-aware), `immutable=1` - лишь запасной вариант для read-only носителей (может прочитать устаревший снимок WAL), за SELECT-only защитой; индекс FTS5 живёт в sidecar-кэше и никогда в рабочей базе.
- **Безопасное редактирование** - любая мутация идёт через loopback HTTP-мост `opencode serve`; прямых SQL-записей нет.
- **Инструменты по уровням** - 5 read-only, 4 с подтверждением (ask), 5 деструктивных с запретом по умолчанию (хеш-подтверждение + экспорт-бэкап).
- **Ограниченный и очищенный вывод** - секреты вырезаются, управляющие символы удаляются, лимит 20 000 символов на ответ и 4 000 на часть.
- **FTS5 с учётом областей** - префиксы `user:`, `assistant:`, `thought:`, `patch:`, `tool:`; режимы `auto`, `fts`, `like`, `title`; непрозрачная курсорная пагинация.
- **Цель MCP 2025-11-25** - stdio-транспорт, аннотации маршрутизации, ограниченные схемы инструментов.

## Архитектура

Три поверхности делят одно ядро:

- `src/` - ядро на Python: read-only доступ к SQLite, ограничения, редактирование секретов, FTS5-sidecar, поиск, гейты куратора.
- `mcp/` - stdio-сервер FastMCP с 14 инструментами; `bridge.py` - единственный путь записи (loopback HTTP к `opencode serve`).
- `plugin/` - TypeScript-плагин opencode с теми же 14 инструментами; `guards.ts` повторяет гейты Python.

Чтение идёт напрямую в базу opencode (только чтение) и её поисковый sidecar; запись - только через мост serve. Поток данных и карта модулей: [docs/architecture.md](docs/architecture.md).

## Инструменты

У всех 14 инструментов общий префикс `opencode_session_`. MCP-сервер и плагин открывают один и тот же набор.

| Инструмент | Уровень | Назначение |
| --- | --- | --- |
| `opencode_session_list` | read | Список сессий от новых к старым; фильтр по заголовку; курсорная пагинация. |
| `opencode_session_search` | read | Поиск FTS5 по истории с префиксами областей. |
| `opencode_session_read` | read | Прочитать одно сообщение с его частями. |
| `opencode_session_info` | read | Метаданные сессии (заголовок, время, родитель, состояние revert). |
| `opencode_session_transcript` | read | Ограниченная стенограмма от новых к старым; compaction только с `force`. |
| `opencode_session_fork` | ask | Форк сессии от сообщения в новую сессию. |
| `opencode_session_rename` | ask | Переименовать сессию (пропуск, если не изменилось). |
| `opencode_session_part_update` | ask | Обновить текстовую часть (PATCH полной части, id сохраняются). |
| `opencode_session_todo_update` | ask | Изменение todo; возвращает одобренный payload для встроенного todo-инструмента. |
| `opencode_session_message_remove` | destructive | Удалить сообщение; нужны `confirmHash` + бэкап. |
| `opencode_session_part_remove` | destructive | Удалить часть; нужны `confirmHash` + бэкап. |
| `opencode_session_revert` | destructive | Откатить сессию к сообщению. |
| `opencode_session_unrevert` | destructive | Восстановить откатанные сообщения. |
| `opencode_session_remove` | destructive | Удалить сессию целиком (никогда текущую). |

## Установка

Требования: Python >= 3.10 и FastMCP >= 3 (`pip install fastmcp`). Node.js и Bun нужны только для разработки и тестов плагина.

### MCP-сервер (stdio)

1. Зарегистрируйте сервер в MCP-хабе по шаблону `mcp/hub_add_server.json` (stdio, `python3 -u mcp/__main__.py`, env `SESSORIA_CORE` и `OPENCODE_SERVE_URL`; `CHATOP_CORE` - устаревшее запасное имя).
2. Новые серверы автоматически попадают в карантин: человек проверяет 14 определений инструментов и одобряет их. Одобрение никогда не выполняет LLM, а последующее изменение схемы снова блокирует инструменты до повторного одобрения. См. `mcp/quarantine-note.md`.
3. При желании добавьте отдельный профиль `sessions` из `mcp/profile_patch.json`.
4. Запуск вручную: `python3 mcp/__main__.py` (с `--dump-tools` печатается манифест).

### Плагин opencode

Добавьте каталог `plugin/` в массив `plugin` в `opencode.json`. Если копируете плагин в другое место, сохраните раскладку `plugin/` + `src/` или укажите `SESSORIA_CORE` на корень репозитория.

## Использование

Поиск по истории с префиксом области (JSON-вызов инструмента):

```json
{"tool": "opencode_session_search", "args": {"query": "user:migration", "mode": "auto", "limit": 10}}
```

Чтение одного сообщения (плагин понимает `sid: "current"`; у MCP-сервера нет tool context - передавайте `sid` или `current_sid` явно):

```json
{"tool": "opencode_session_read", "args": {"current_sid": "<session-id>", "messageID": "<message-id>"}}
```

Предпросмотр деструктивного действия (предпросмотр возвращает `confirmHash`), затем выполнение:

```json
{"tool": "opencode_session_message_remove", "args": {"sid": "<session-id>", "messageID": "<message-id>", "confirmHash": "<hash from the preview>"}}
```

Поиск из CLI ядра:

```bash
python3 -m src.cli_search "assistant:flaky test" --mode auto --limit 5
```

## Конфигурация

| Переменная | Где используется | Значение |
| --- | --- | --- |
| `SESSORIA_CORE` | плагин, MCP | Корень репозитория с `src/` и `mcp/`. MCP-точка входа по умолчанию ставит его на корень репозитория; задайте вручную, если плагин скопирован в другое место. `CHATOP_CORE` принимается как устаревший запасной вариант, когда `SESSORIA_CORE` не задан. |
| `OPENCODE_SERVE_URL` | мост MCP | Loopback-адрес `opencode serve`, например `http://127.0.0.1:4096`. Если не задан, мост сам находит живой порт desktop-sidecar; задайте, чтобы зафиксировать. Допускаются только loopback-хосты. |
| `OPENCODE_SERVER_USERNAME` | мост MCP | Логин Basic-auth для desktop serve. |
| `OPENCODE_SERVER_PASSWORD` | мост MCP | Пароль Basic-auth; отправляется только когда заданы и логин, и пароль. |

### Совместимость с serve

- Инструментам чтения (list, search, read, info, transcript) serve не нужен - они читают базу напрямую.
- Инструментам записи (fork, rename, part update, todo update, remove, revert/unrevert) нужен доступный serve: задайте `OPENCODE_SERVE_URL` (только loopback) и `OPENCODE_SERVER_USERNAME`/`OPENCODE_SERVER_PASSWORD`, если он требует Basic-auth.
- Serve десктопа OpenCode v2 (корень `/api`, Basic-auth) напрямую не совместим: мост рассчитан на legacy API `/session...`, поэтому v2 отклоняется, а инструменты записи закрываются с ошибкой `opencode serve unreachable`.

## Разработка и тестирование

Полная матрица проверок: [docs/testing.md](docs/testing.md). Быстрые гейты:

```bash
pytest -q
ruff check .
npx --yes -p typescript@6.0.3 tsc -p plugin/.check/tsconfig.json --noEmit
bun test plugin/guards.test.ts
python3 skills/mcp-builder/scripts/scaffold_check.py mcp/tools.json
```

## Безопасность

См. [SECURITY.md](SECURITY.md). Кратко: доступ к базе только на чтение, мост записи только loopback, каждый вывод очищается и ограничивается, а деструктивные инструменты запрещены по умолчанию и требуют хеш-подтверждения и экспорт-бэкапа.

## Лицензия

Распространяется по лицензии MIT-0 (MIT No Attribution).

Copyright 2026 AliveDedSec in collaboration with AGI

Указание авторства приветствуется, но не требуется; см. [NOTICE](NOTICE).

Репозиторий: https://github.com/DScoNOIZ/sessoria
