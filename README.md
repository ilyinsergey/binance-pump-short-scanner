# Binance Futures Pump & Short Monitor

Веб-мониторинг Binance USDⓈ-M Futures: обнаружение сильного роста, дальнейший анализ перегрева и аналитические SHORT-сигналы. Автоматической торговли нет.

## Реализовано
- Только активные USDT perpetual Futures-контракты.
- Пороговые изменения цены за 24ч / 4ч / 1ч / 15м / 5м.
- Раннее наблюдение с 80% от порога роста.
- Фильтр минимального суточного объёма.
- RSI(14), EMA9/EMA21 на 5m, Funding Rate и изменение Open Interest за 15m.
- Стадии PUMP ANALYSIS → PUMP DETECTED → SHORT WATCH → SHORT SIGNAL.
- История измерений в SQLite с хранением 90 дней.
- Настройки всех порогов через web-панель.
- Telegram и автоторговля пока не подключены.

## Стартовые параметры
| Параметр | Значение |
|---|---:|
| Рост 24ч | 100% |
| Рост 4ч | 35% |
| Рост 1ч | 20% |
| Рост 15м | 10% |
| Рост 5м | 5% |
| Объём 24ч | 1 000 000 USDT |
| RSI перегрев | 75 |
| Funding Rate | 0,03% |
| Рост OI за 15м | 5% |
| Интервал сканирования | 60 секунд |

Все значения меняются в настройках панели.

## Установка на Ubuntu 24.04

    sudo apt update
    sudo apt install -y git
    git clone https://github.com/ilyinsergey/binance-pump-short-scanner.git
    cd binance-pump-short-scanner
    sudo bash install.sh

Откройте http://IP_СЕРВЕРА:8080

## Обновление установленной версии

    cd /opt/binance-futures-monitor
    sudo git pull --ff-only
    sudo docker compose up -d --build

## Диагностика

    cd /opt/binance-futures-monitor
    sudo docker compose ps
    sudo docker compose logs -f

## Важные замечания
- Панель пока без авторизации. Не выставляйте её напрямую в публичный интернет; используйте VPN или сетевой firewall/ACL.
- Сканирование запрашивает 5m свечи по USDT perpetual-контрактам и дополнительные данные по кандидатам. Если Binance возвращает HTTP 429, увеличьте интервал сканирования.
- Изменения за периоды короче 24ч рассчитываются по 5m свечам и являются свечной оценкой, не точным rolling-window.
- SHORT SIGNAL — аналитическое подтверждение по закрытой 5m свече, не гарантия разворота.
- История измерений автоматически очищается старше 90 дней.
- Telegram-уведомления и управление через Telegram не входят в текущий этап.
