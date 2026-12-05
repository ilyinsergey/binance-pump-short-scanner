# Binance Futures Monitor — Web Panel

Первый этап проекта: только веб-панель и фоновый мониторинг Binance USDⓈ-M Futures. Telegram-уведомления и управление через Telegram отложены.

## Возможности
- Сканирование USDT perpetual контрактов Binance Futures.
- Настраиваемый порог роста и период (1h, 4h, 12h, 24h).
- Веб-список только монет, прошедших фильтр.
- Цена, процент изменения, объём 24ч, время обнаружения и состояние сканера.
- SQLite для настроек и списка наблюдения.
- Docker Compose с автоматическим перезапуском контейнера.

## Установка на Ubuntu 24.04

    sudo apt update
    sudo apt install -y git
    git clone https://github.com/ilyinsergey/binance-pump-short-scanner.git
    cd binance-pump-short-scanner
    sudo bash install.sh

После установки откройте http://IP_СЕРВЕРА:8080

## Команды

    cd /opt/binance-futures-monitor
    sudo docker compose ps
    sudo docker compose logs -f
    sudo docker compose restart

Обновление:

    cd /opt/binance-futures-monitor
    sudo git pull --ff-only
    sudo docker compose up -d --build

## Примечания
- Binance API используется для публичных рыночных данных; ключ не нужен.
- Интервал по умолчанию 120 секунд; меняется в веб-панели (30–3600 секунд).
- Для периодов 1h/4h/12h выполняются свечные запросы к Futures API по каждой паре. При большом количестве контрактов возможны ограничения API; увеличьте интервал и проверьте логи.
- Периоды меньше 24h рассчитываются приблизительно по открытию свечи соответствующего интервала, а не как точное скользящее окно.
- Веб-панель пока без авторизации. Не выставляйте её напрямую в публичный интернет: ограничьте доступ сетевым firewall/ACL или VPN и добавьте аутентификацию на следующем этапе.
- Это мониторинг, не торговая рекомендация. Автоматической торговли и Telegram на данном этапе нет.
