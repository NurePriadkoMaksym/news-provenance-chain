# ЛР 2. Блокчейн-частина системи перевірки достовірності новин і реєстру походження

Реалізація контрактів, спроєктованих у ЛР 1: реєстр походження статей, реєстр версій моделей з оцінками оракула і ринок перевірки зі ставками. Модель машинного навчання з'явиться в ЛР 3; поки що її замінює скрипт-заглушка оракула.

## Склад

| Шлях | Призначення |
|---|---|
| `contracts/ProvenanceRegistry.sol` | Видавці, статті (хеш тексту, дайджест CID), скінченний автомат статусів статті, репутація видавців, пауза |
| `contracts/CredibilityOracle.sol` | Версії моделей, оцінки (результат, версія моделі, хеш вхідних даних, дайджест пояснення), заміна адреси оракула, пауза, підписані оцінки EIP-712 |
| `contracts/VerificationMarket.sol` | Раунди перевірки, ставки «згоден / не згоден», фіналізація, виплати за ініціативою учасника, коефіцієнт репутації, пауза |
| `contracts/interfaces/` | `IProvenanceRegistry`, `ICredibilityOracle` |
| `contracts/gas/` | Неоптимізовані копії для вимірювання газу «до і після» |
| `offchain/` | CIDv1 (сумісний з IPFS), нормалізація тексту і хеш, локальне сховище та адаптер Pinata |
| `scripts/` | Розгортання, наповнення даними, заглушка оракула, головний сценарій, перевірка цілісності, газ і вартість |
| `test/` | 55 тестів: модульні, інтеграційні, негативні, з керуванням часом, на події |

Ролі: `DEFAULT_ADMIN_ROLE` (пауза, ролі, заміна оракула), `ORACLE_ROLE` (оцінки), `MODEL_ADMIN_ROLE` (версії моделей), `STATUS_ROLE` (зміна статусу статті: оракул і ринок), `MARKET_ROLE` (репутація видавця: ринок). Видавець, перевіряльник і читач ролей не потребують.

Скінченний автомат статті: `Registered → Scored → UnderReview → ConfirmedCredible | ConfirmedFake | Unverified`, `Unverified → UnderReview`. Інші переходи відхиляються помилкою `InvalidTransition`.

## Встановлення і тести

```bash
npm install
cp .env.example .env
npx hardhat compile        # без доступу до binaries.soliditylang.org: SOLC_LOCAL=1 npx hardhat compile
npm test                   # 55 тестів
npm run coverage           # coverage/index.html
npm run gas                # reports/gas-report.txt
npm run gas:compare        # reports/gas-compare.json
pip install slither-analyzer matplotlib
npm run slither
```

## Локальна мережа: розгортання, дані, заглушка оракула, сценарій

```bash
npm run node               # термінал 1
npm run deploy:local       # термінал 2 -> deployments/localhost.json
npm run seed:local         # версія моделі, видавець, 3 статті в позаланцюговому сховищі
npm run oracle:local       # заглушка оракула оцінює всі статті без оцінки
npm run scenario:local     # головний сценарій від реєстрації статті до виплат
npm run costs              # графік газу, вартість сценарію, порівняння з L2 (reports/)
ARTICLE_ID=1 npm run integrity:local            # справжній файл
ARTICLE_ID=1 TAMPER=1 npm run integrity:local   # підмінений файл
```

Заглушка оракула: `WATCH=1` – постійно стежить за новими статтями, `SIGNED=1` – оракул підписує оцінку EIP-712, а транзакцію надсилає інший акаунт.

## Sepolia

1. Отримайте тестовий ETH у крані для кожного ключа з `.env` (достатньо одного `PRIVATE_KEY`, але для повного сценарію з двома перевіряльниками потрібні 5 ключів).
2. Заповніть `.env` і виконайте:

```bash
npm run deploy:sepolia     # VOTING_PERIOD=600 за замовчуванням
npm run verify:sepolia
npm run seed:sepolia
npm run oracle:sepolia
npm run scenario:sepolia   # чекає реальний дедлайн раунду
```

| Контракт | Адреса в Sepolia | Верифікований код |
|---|---|---|
| ProvenanceRegistry | _після розгортання_ | `https://sepolia.etherscan.io/address/<адреса>#code` |
| CredibilityOracle | _після розгортання_ | |
| VerificationMarket | _після розгортання_ | |

## Позаланцюгове сховище

Тексти статей, пояснення оцінок і картки моделей зберігаються поза ланцюгом. За замовчуванням це локальна папка `offchain-data/`, де ім'я файлу – його IPFS CIDv1 (raw, sha2-256): ті самі байти, додані на будь-який вузол IPFS командою `ipfs add --cid-version 1 --raw-leaves`, отримують той самий CID. Якщо задано `PINATA_JWT`, файли додатково закріплюються в IPFS через Pinata (адаптер у `offchain/store.js`, у середовищі розробки не перевірявся через відсутність ключа). У контракт потрапляють лише `keccak256(тексту)` і `keccak256(CID)`, повний CID – у подію.


---

# ЛР 3: машинне навчання, оракул, API та інтерфейс

Структура: `ml/` (дані, моделі, картка моделі), `oracle/` (сервіс-оракул на Python), `backend/` (FastAPI), `frontend/` (React + ethers, гаманець MetaMask), `e2e/` (наскрізний сценарій у браузері), `reports/ml`, `reports/e2e`.

## Запуск однією командою (Docker)
```bash
docker compose up --build     # потім http://localhost:5173 ; OpenAPI: http://localhost:8000/docs
```
Служби: `chain` (Hardhat-вузол) → `setup` (компіляція, розгортання, реєстрація хешу моделі) → `oracle`, `api`, `web`. Ключі в `docker-compose.yml` публічні, лише для розробки.
> Файл `docker-compose.yml` перевірено на синтаксис (`docker compose config`), але збірку образу в середовищі розробки без Docker-демона не запускали. Якщо щось не збирається, використайте ручний запуск нижче.

## Ручний запуск
```bash
pip install -r requirements.txt && npm install && (cd frontend && npm install && npm run build)
./e2e/reset_stack.sh          # вузол → розгортання → реєстрація моделі → оракул → API → інтерфейс на :5173
```
На Windows (PowerShell, з кореня проєкту) замість `reset_stack.sh`:
```powershell
powershell -ExecutionPolicy Bypass -File e2e\start_stack.ps1 -Python python -VotingPeriod 120
```
Скрипт відкриває окремі вікна «hardhat node», «oracle», «api», «frontend» (закрийте їх, щоб зупинити стенд), розгортає контракти з періодом голосування 120 с і мінімальною ставкою 0.001 ETH (явні значення мають пріоритет над `.env`), реєструє модель і додає демо-статті.

У MetaMask додайте мережу `http://127.0.0.1:8545`, chainId 31337, і імпортуйте ключі Hardhat: акаунт #2 (видавець), #1 (оракул), #0 (адміністратор), #3 і #4 (рецензенти для раундів перевірки), #5 (без ролей, для негативного сценарію). Після перезапуску вузла скиньте історію акаунта в MetaMask (Settings → Advanced → Clear activity tab data), інакше nonce не збігатиметься.

## Ролі в інтерфейсі
Ролі читаються з контрактів: **видавець** (вкладка «Публікація»: реєстрація, завантаження тексту, `registerArticle`), **адміністратор моделі** (вкладка «Модель»), **читач** без ролей (рішення моделі та аудит). **Рецензент** (будь-який гаманець) на вкладці «Перевірка рецензентом» відкриває раунд, ставить ETH на «справжня» / «фейк», завершує раунд і забирає виплату. Якщо оцінки в ланцюгу відходять від еталонного розподілу (PSI > 0,25, `GET /api/model/drift`), усі ролі бачать сповіщення про дрейф над вкладками. Екран **«Рішення моделі»**: оцінка, упевненість, 8 головних чинників зі значеннями SHAP, посилання на транзакції. Екран **«Аудит»**: версії моделі та історія рішень, прочитані безпосередньо з подій блокчейну; перевірка цілісності доступна з обох екранів.

## Тести
```bash
python -m pytest -q                         # 50 тестів: ML (14), оракул (13), API (23)
(cd frontend && npm test)                   # розшифровка помилок контракту
SOLC_LOCAL=1 npx hardhat test               # 55 тестів контрактів
python e2e/walkthrough.py                   # потрібен стенд з reset_stack.sh; скриншоти в reports/e2e/
```
Скрипт `e2e/walkthrough.py` використовує **імітований гаманець**, що пересилає запити на локальний вузол: він перевіряє логіку інтерфейсу на справжньому ланцюгу. Скриншоти для звіту з реальним MetaMask треба зробити вручну за тим самим сценарієм.


---

# ЛР 4: експерименти, аналіз результатів, безпека

Звіт: `docs/ЛР4_звіт.docx`, презентація: `docs/ЛР4_презентація.pptx`. Сирі результати: `reports/lr4/raw/*.json`, графіки: `reports/lr4/fig/*.png`.

## Архітектура (коротко)
```
React + MetaMask ──RPC──► ProvenanceRegistry ◄── CredibilityOracle ◄── VerificationMarket   (Solidity, EVM)
      │                         ▲ ArticleRegistered        ▲ submitScore (ORACLE_ROLE)
      └──► FastAPI (backend) ──►│ IPFS-сумісне сховище ◄── oracle.service (Python, LogReg TF-IDF, model_v1)
```
Детальні діаграми: `reports/diagrams/*.png`. Централізований варіант для порівняння: `centralized/app.py` (FastAPI + SQLite, та сама модель).

## Відтворення експериментів
```bash
npm install && pip install -r requirements.txt
bash bench/run_all.sh          # ~1,5 год; усе на локальних вузлах Hardhat, без ключів
```
| Скрипт | Експеримент | Результат |
|---|---|---|
| `bench/latency.js` | E1 затримка підтвердження (automine, блок 12 с, Sepolia з ключами) | `raw/latency_*.json` |
| `bench/public_networks.py` | E1 інтервали блоків і ціни газу Sepolia/L1/L2 з публічних RPC | `raw/public_networks.json` |
| `bench/gas-scaling.js` | E2 газ від розміру входу та кількості записів | `raw/gas_scaling.json` |
| `bench/load.py` | E3 навантаження 10–200 користувачів, ємність компонентів, 100 одночасних раундів (НФВ 5) | `raw/load_*.json` |
| `bench/e2e_timing.py` | E4 повний сценарій по компонентах | `raw/e2e_*.json` |
| `bench/ml_experiments.py` | E5–E7 порівняння моделей зі статистичними тестами, стійкість, крива навчання, змагальні приклади | `raw/ml_*.json`, `ml/models/model_v2.*` |
| `bench/model_versions.py` | дві версії моделі в ланцюгу на однакових даних | `raw/model_versions.json` |
| `centralized/app.py`, `bench/centralized_bench.py` | E8 порівняння з централізованим рішенням | `raw/central_*.json` |
| `bench/attacks.js`, `bench/offchain_attacks.py` | атаки на контракти/оракул/API/сховище, відмови | `raw/attacks_*.json`, `raw/failures.json` |
| `bench/costs_lr4.py` | вартість на операцію і місяць, L1 vs L2 | `raw/costs_lr4.json` |
| `bench/plots.py` | усі графіки | `reports/lr4/fig/` |

Додаткові змінні Hardhat: `HH_ACCOUNTS` (кількість акаунтів вузла), `HH_INTERVAL` (час блоку, мс; 12000 імітує слот Ethereum PoS); мережа `local12` — вузол на :8546.

## Замір у Sepolia (потрібні ключі з тестовим ETH)
Виконано 20.12.2026: контракти розгорнуто в Sepolia (`deployments/sepolia.json`), 80 транзакцій, результат — `reports/lr4/raw/latency_sepolia.json`. Адреси: ProvenanceRegistry `0xD15c4194c2460eA117880B5C006C38ec374D8d46`, CredibilityOracle `0xb2c12318E14cb2Cb0c5EceA32646ffD37926c31E`, VerificationMarket `0xF55C95C1489624EAC47f52a59293277E1b711790`. Порівняння газу з mainnet після хардфорку в Sepolia: `python bench/fork_gas.py`.

```bash
cp .env.example .env      # SEPOLIA_RPC_URL, PRIVATE_KEY (+ ORACLE/PUBLISHER/VERIFIER ключі)
npm run deploy:sepolia
REPS=10 LABEL=sepolia REUSE=1 npx hardhat run bench/latency.js --network sepolia
python bench/plots.py     # латентність Sepolia з'явиться на графіку 01 поруч із модельною
```
