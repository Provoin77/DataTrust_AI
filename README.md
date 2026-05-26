# DataTrust AI

DataTrust AI — локальная Web3-платформа для публикации, проверки, модерации и покупки CSV-датасетов. Проект объединяет обычный веб-сервис, AI-анализ качества данных, токен DTAI и смарт-контракты, которые фиксируют ключевые действия в локальной блокчейн-сети Hardhat.

Платформа сделана как полный MVP: пользователь может зарегистрироваться как продавец или покупатель, продавец может отправить датасет на модерацию, модератор проверяет файл и лицензию, а покупатель после одобрения может просмотреть фрагмент датасета и купить полный доступ за DTAI.

## Что реализовано в текущей версии

- Регистрация и вход пользователей.
- Роли `seller`, `buyer` и `platform`.
- Автоматически созданный аккаунт модератора `platform`.
- Отдельный локальный Web3-кошелёк для каждого зарегистрированного seller/buyer.
- Загрузка CSV-датасета продавцом.
- Прикрепление PDF-файла лицензии к датасету.
- AI preview до отправки датасета на модерацию.
- Модерация датасета через роль `platform`.
- Одобрение или отклонение датасета модератором.
- Регистрация датасета в смарт-контракте только после одобрения.
- Предварительный просмотр части датасета через отдельное окно: первые 5 и последние 5 строк.
- Покупка доступа к датасету за DTAI.
- Скачивание полного CSV только после покупки.
- Отзывы и оценка купленного датасета.
- Учёт покупок и доступов отдельно для каждого buyer-аккаунта.
- Отображение только своих датасетов для seller-аккаунта.
- Локальная Hardhat blockchain-сеть внутри Docker.
- PostgreSQL для off-chain данных.
- React frontend и FastAPI backend.
- Готовые обученные AI-модели v10, встроенные в backend.

## Основные роли пользователей

### Seller

Seller — это продавец датасетов. Он может:

- зарегистрироваться и войти в систему;
- загрузить CSV-файл;
- добавить название, описание, категорию, цену и лицензию;
- приложить PDF-файл лицензии;
- запустить AI preview до публикации;
- отправить датасет на модерацию;
- видеть только свои датасеты;
- видеть статус модерации своих датасетов;
- после покупки датасета покупателем получать DTAI на свой кошелёк.

### Buyer

Buyer — это покупатель датасетов. Он может:

- зарегистрироваться и войти в систему;
- получить стартовые demo-токены DTAI;
- просматривать одобренные датасеты в маркетплейсе;
- открыть предварительный просмотр фрагмента датасета;
- купить доступ к датасету;
- скачать полный CSV только после покупки;
- оставить оценку купленного датасета;
- видеть свои балансы ETH и DTAI.

Покупки привязаны к конкретному buyer-аккаунту. Если один buyer купил датасет, другой buyer не получает доступ автоматически и должен покупать датасет отдельно.

### Platform

Platform — это модератор платформы. Аккаунт создаётся автоматически при запуске backend.

```text
email:    platform@datatrust.local
password: platform123
```

Platform может:

- видеть все отправленные на модерацию датасеты;
- открывать PDF-лицензии;
- просматривать CSV для проверки;
- запускать AI preview для датасета;
- одобрять датасет;
- отклонять датасет с причиной;
- видеть общие транзакции платформы.

## Архитектура проекта

```text
React frontend + Nginx :3000
        |
        | HTTP /api
        v
FastAPI backend :8000 ---- PostgreSQL :5432
        |
        | web3.py
        v
Hardhat blockchain :8545
        |
        +-- DataTrustToken.sol
        +-- DatasetMarketplace.sol
```

Проект состоит из четырёх основных частей:

1. `frontend` — интерфейс пользователя на React.
2. `backend` — серверная часть на FastAPI.
3. `contracts` — смарт-контракты и локальная Hardhat-сеть.
4. `postgres` — база данных PostgreSQL для off-chain информации.

## Что хранится в блокчейне, а что хранится off-chain

Файл датасета не хранится в блокчейне. Это сделано специально, потому что хранить большие CSV-файлы on-chain дорого и неэффективно.

В PostgreSQL и Docker volume хранятся:

- аккаунты пользователей;
- роли пользователей;
- пути к загруженным CSV-файлам;
- пути к PDF-лицензиям;
- описания датасетов;
- AI-отчёты;
- статусы модерации;
- история покупок;
- локальные transaction logs.

В блокчейн записываются:

- владелец датасета;
- on-chain ID датасета;
- SHA-256 хэш CSV-файла;
- цена датасета в DTAI;
- AI quality score;
- факт покупки доступа;
- отзывы и оценки покупателей.

Такой подход делает систему более практичной: сами файлы остаются off-chain, а блокчейн используется для фиксации важных действий и проверки неизменности данных через хэш.

## Смарт-контракты

Смарт-контракты находятся в папке:

```text
contracts/contracts/
```

В проекте используются два основных контракта.

### DataTrustToken.sol

`DataTrustToken.sol` — ERC-20 utility-токен DTAI.

Он используется для:

- оплаты доступа к датасетам;
- начисления продавцу оплаты за датасет;
- комиссии платформы;
- сжигания части токенов при покупке;
- демонстрации токеномики Web3-проекта.

Параметры токена:

```text
Name: DataTrust AI Token
Symbol: DTAI
Initial supply: 1 000 000 DTAI
Max supply: 10 000 000 DTAI
```

### DatasetMarketplace.sol

`DatasetMarketplace.sol` отвечает за регистрацию датасетов, покупку доступа и отзывы.

Основные функции контракта:

- `registerDataset` — регистрация датасета после модерации;
- `purchaseDataset` — покупка доступа к датасету;
- `reviewDataset` — добавление оценки датасета;
- `averageRating` — получение средней оценки;
- `setFees` — изменение комиссий платформы;
- `setPlatformWallet` — изменение кошелька платформы.

При покупке используется следующая токеномика:

```text
95% цены получает seller
3% цены получает platform treasury
2% цены сжигается
```

Например, если датасет стоит `1000 DTAI`, то:

```text
seller получает 950 DTAI
platform получает 30 DTAI
20 DTAI сжигаются
```

## Hardhat Network

В проекте используется локальная Hardhat-сеть. Она запускается внутри Docker-контейнера `datatrust_blockchain`.

Адрес RPC:

```text
http://localhost:8545
```

Chain ID:

```text
31337
```

Hardhat используется вместо внешней тестовой сети, потому что:

- проект можно запустить полностью локально;
- не нужны реальные средства;
- транзакции проходят быстро;
- удобно проверять деплой контрактов, покупки и отзывы;
- проект запускается одной командой через Docker Compose.

При запуске blockchain-контейнер автоматически:

1. компилирует смарт-контракты;
2. запускает локальную Hardhat-сеть;
3. деплоит `DataTrustToken` и `DatasetMarketplace`;
4. сохраняет адреса контрактов и ABI в `/shared/deployed.json`.

Посмотреть адреса задеплоенных контрактов можно командой:

```bash
docker compose exec backend cat /shared/deployed.json
```

## AI preview и AI Quality Passport

AI-модуль находится в файле:

```text
backend/app/ai_service.py
```

Готовые обученные модели находятся здесь:

```text
backend/app/ai_models/
```

В проект встроены модели v10:

```text
dataset_type_model.joblib
price_model.joblib
ml_readiness_model.joblib
model_manifest.json
```

AI preview анализирует CSV-файл и формирует AI Quality Passport. В отчёте рассчитываются:

- количество строк;
- количество столбцов;
- доля пропусков;
- доля дубликатов;
- доля выбросов;
- риск персональных данных;
- возможный дисбаланс целевой переменной;
- предполагаемый тип датасета;
- итоговый quality score от 1 до 100;
- рекомендованная цена в DTAI;
- пригодность датасета к ML-задачам;
- рекомендации по улучшению данных.

AI-модуль работает гибридно: часть признаков считается rule-based правилами, а часть результата предсказывается обученными ML-моделями.

Используемые модели:

- классификатор типа датасета;
- модель рекомендованной цены;
- модель готовности датасета к ML-задачам.

Поддерживаемые категории датасетов:

```text
finance
medical
ecommerce
text
geospatial
iot
ml_classification
tabular_general
```

Если модель по какой-то причине не загрузилась, backend не падает, а использует fallback-логику на правилах.

## Быстрый запуск

Из корня проекта. Параметры PostgreSQL вынесены в `.env`; в архиве уже есть готовый локальный `.env`, а для Git-репозитория оставлен шаблон `.env.example`.

```bash
docker compose up --build
```

После запуска доступны:

```text
Web-интерфейс:     http://localhost:3000
Backend Swagger:   http://localhost:8000/docs
Hardhat RPC:       http://localhost:8545
PostgreSQL:        localhost:5433
```

Для остановки проекта:

```bash
docker compose down
```

Для полностью чистого запуска с удалением старой базы и загруженных файлов:

```bash
docker compose down -v
docker compose up --build
```

## Как проверить работу через интерфейс

1. Открой `http://localhost:3000`.
2. Зарегистрируй пользователя с ролью `seller`.
3. Войди под seller-аккаунтом.
4. Загрузи CSV-файл.
5. Заполни название, описание, категорию, цену и лицензию.
6. При необходимости приложи PDF-файл лицензии.
7. Нажми `AI preview`, чтобы посмотреть AI-анализ до отправки.
8. Отправь датасет на модерацию.
9. Выйди из seller-аккаунта.
10. Войди как platform-модератор:

```text
email:    platform@datatrust.local
password: platform123
```

11. Проверь датасет, PDF-лицензию и AI preview.
12. Одобри датасет.
13. После одобрения backend зарегистрирует датасет в смарт-контракте `DatasetMarketplace.sol`.
14. Выйди из platform-аккаунта.
15. Зарегистрируй пользователя с ролью `buyer`.
16. Войди под buyer-аккаунтом.
17. Открой одобренный датасет в маркетплейсе.
18. Нажми `Просмотреть фрагмент`, чтобы увидеть первые 5 и последние 5 строк.
19. Купи доступ к датасету за DTAI.
20. После покупки станет доступно скачивание полного CSV и отправка оценки.

## Тестовые CSV-файлы

В проекте есть примеры CSV-файлов в папке samples:

```text
samples/credit_card_fraud_hf_sample.csv
samples/smart_city_traffic_stress_dataset.csv
samples/text.csv
samples/medical_dataset.csv
```

Их можно использовать для проверки загрузки, AI preview, модерации и покупки.

## Как подключить MetaMask

MetaMask не обязателен для работы платформы, потому что транзакции подписывает backend локальными кошельками пользователей. Но MetaMask удобно использовать для дополнительной проверки балансов ETH и DTAI.

В MetaMask можно добавить локальную сеть:

```text
Network name: DataTrust Local Hardhat
RPC URL: http://127.0.0.1:8545
Chain ID: 31337
Currency symbol: ETH
Block explorer URL: оставить пустым
```

Адрес токена DTAI можно взять из файла `/shared/deployed.json`:

```bash
docker compose exec backend cat /shared/deployed.json
```

После этого DTAI можно импортировать в MetaMask как custom token.

Приватные ключи зарегистрированных пользователей можно посмотреть только для локальной демонстрации через PostgreSQL:

```bash
docker compose exec postgres psql -U datatrust -d datatrust -c "\x on" -c "select id, email, role, wallet_address, wallet_private_key from users order by id;"
```

Важно: эти приватные ключи используются только в локальной демонстрационной сети. Их нельзя использовать в реальных блокчейн-сетях.

## Полезные команды

Проверить запущенные контейнеры:

```bash
docker compose ps
```

Посмотреть логи backend:

```bash
docker compose logs -f backend
```

Посмотреть логи blockchain:

```bash
docker compose logs -f blockchain
```

Посмотреть последние транзакции из базы:

```bash
docker compose exec postgres psql -U datatrust -d datatrust -c "select id, kind, tx_hash, actor_address, created_at from transaction_logs order by id desc limit 10;"
```

Посмотреть пользователей и их локальные кошельки:

```bash
docker compose exec postgres psql -U datatrust -d datatrust -c "select id, email, role, wallet_address, created_at from users order by id;"
```

Посмотреть адреса контрактов:

```bash
docker compose exec backend cat /shared/deployed.json
```

Пересобрать только backend:

```bash
docker compose build backend
docker compose up backend
```

Пересобрать весь проект без кэша:

```bash
docker compose build --no-cache
docker compose up
```

## Структура проекта

```text
datatrust-ai/
  docker-compose.yml
  README.md
  Project_idea.md
  samples/
    credit_card_fraud_hf_sample.csv
    smart_city_traffic_stress_dataset.csv
    text.csv
    medical_dataset.csv
  contracts/
    contracts/
      DataTrustToken.sol
      DatasetMarketplace.sol
    scripts/
      deploy.js
      start-node-and-deploy.sh
    hardhat.config.js
    package.json
    Dockerfile
  backend/
    app/
      main.py
      ai_service.py
      blockchain.py
      database.py
      models.py
      schemas.py
      ai_models/
        dataset_type_model.joblib
        price_model.joblib
        ml_readiness_model.joblib
        model_manifest.json
    requirements.txt
    Dockerfile
  frontend/
    src/
      main.jsx
      styles.css
    dist/
    index.html
    nginx.conf
    package.json
    Dockerfile
    Dockerfile.build
```

## Основные технологии

Frontend:

- React;
- Vite;
- Nginx.

Backend:

- Python;
- FastAPI;
- SQLAlchemy;
- Pydantic;
- pandas;
- NumPy;
- scikit-learn;
- joblib;
- web3.py.

Blockchain:

- Solidity 0.8.20;
- Hardhat;
- ethers.js;
- OpenZeppelin ERC-20;
- локальная Hardhat Network.

Infrastructure:

- Docker;
- Docker Compose;
- PostgreSQL.

## Важно про frontend

По умолчанию frontend-контейнер использует уже готовую сборку из папки:

```text
frontend/dist
```

Это сделано для стабильного запуска через Docker. Если менялся интерфейс, нужно пересобрать frontend вручную:

```bash
cd frontend
npm install
npm run build
```

После этого можно снова запускать проект:

```bash
docker compose up --build
```

## Важно про http://localhost:8545

`http://localhost:8545` — это не обычный сайт, а JSON-RPC endpoint локального блокчейна Hardhat. Если открыть его в браузере, может появиться ошибка parse error. Это нормально.

Проверить RPC можно так:

```bash
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  --data '{"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1}'
```

## Если после обновления проекта остались старые данные

Если проект уже запускался ранее, PostgreSQL volume может содержать старые датасеты, покупки или пользователей. Для полностью чистой проверки лучше выполнить:

```bash
docker compose down -v
docker compose up --build
```

Команда `down -v` удаляет локальные Docker volumes проекта: базу, загруженные CSV, лицензии и общие данные контейнеров.

## Что можно добавить дальше (краткий roadmap)

- IPFS/Filecoin вместо локального хранения CSV.
- Шифрование датасетов и выдача ключа после покупки.
- NFT/Data NFT для каждого датасета.
- Репутация продавцов.
- Staking продавцов перед публикацией.
- Расширенная DAO-модерация.
- Более глубокий PII-анализ.
- Compute-to-data, когда покупатель запускает алгоритм на данных без скачивания исходного файла.
